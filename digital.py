"""Read the text of a digital cookbook, a PDF or a DRM-free EPUB, and cut it into chunks for the model.

Pure functions: no routes, no database, no model call. read_book(path) gives the book as sections of lines in
book order (one section per PDF page, or per document of an EPUB), each line with the book page it is on where the
file says; chunks(book) cuts that into overlapping pieces, always the same pieces for the same file. Anything that
can't be read raises DigitalError, whose text is meant for the editor.

The file is untrusted. Every size is bounded by the constants below, and bytes are counted as they are unpacked
rather than believed from a header. Nothing is ever extracted or written to disk: an EPUB is read in memory, and
pdftotext (poppler-utils) writes to a pipe. It runs from an argument list, with a timeout, memory and CPU limits, and
none of the app's environment, which holds secrets.

PDF text is pdftotext's reading order, not `-layout`: that keeps the columns of a page side by side, so an
ingredient list comes out mixed line by line with the method next to it.
"""
import mmap, os, posixpath, re, resource, struct, subprocess, threading, time, zipfile, zlib
from bisect import bisect_right
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import NamedTuple
from urllib.parse import unquote
from xml.parsers import expat

import capture
from app import fold

# ---- limits on the file
MAX_MEMBERS = 5000                     # files in an EPUB
MAX_DIRECTORY = 4 * 1024 * 1024        # bytes of a zip's own index, checked before zipfile loads it
MAX_UNPACKED = 500 * 1024 * 1024       # what an EPUB's files say they unpack to, all together
MAX_MEMBER = 8 * 1024 * 1024           # one file of text inside an EPUB, counted while unpacking
MAX_READ = 64 * 1024 * 1024            # all the text files read from one EPUB, counted the same way
MAX_PAGES = 3000                       # pages of a PDF
MAX_PDF_TEXT = 16 * 1024 * 1024        # bytes of text from one PDF
TOOL_SECONDS = 120                     # for pdfinfo and pdftotext, each
TOOL_MEMORY = 1024 * 1024 * 1024
LABEL_BUDGET = 64 * 1024 * 1024        # bytes of a PDF's object streams read to find its page labels
MAX_OBJECTS = 500_000                  # PDF objects indexed for the same reason
# ---- "almost no text"
PAGE_LETTERS = 100                     # a PDF page with fewer letters is a picture, or a watermark
TEXT_PAGES = 0.1                       # the share of a PDF's pages that must have more than that
BOOK_LETTERS = 100                     # the least a whole EPUB may have
# ---- chunks
CHUNK_CHARS = 18_000                   # about 10 pages
OVERLAP_CHARS = 6_000                  # about 3: longer than nearly every recipe, so one split by a cut is whole
LINE_CHARS = 2_000                     # a longer line is split, so any line fits in a chunk
OVERLAP_MARK = "[end of this part: what follows is repeated at the start of the next part]"

PHOTO_HINT = "Use the photo reader to add its recipes one at a time."
PROTECTED = f"This file is protected (DRM or a password), so its text can't be read. {PHOTO_HINT}"
NO_TEXT = f"This file has almost no text: its pages are probably scanned pictures. {PHOTO_HINT}"
TOO_BIG = "This file unpacks to more than this app reads, so it was refused."
UNSAFE = "This EPUB points at files outside itself, so it was refused."
BAD_EPUB = "This file couldn't be read as an EPUB. It may be damaged."
BAD_PDF = "This file couldn't be read as a PDF. It may be damaged."
NOT_A_BOOK = "That isn't a PDF or an EPUB."
NO_TOOL = "PDF files can't be read here: the server is missing poppler-utils."


class DigitalError(ValueError):
    """Why a file was refused, in words for the editor."""


class Line(NamedTuple):
    text: str                  # "" is a gap between paragraphs
    page: str | None = None    # the book page it is on, where the file says ("123", "xii")
    start: bool = False        # first line of a section


@dataclass(frozen=True)
class Book:
    kind: str                  # 'pdf' or 'epub', as books.digital has it
    sections: tuple            # of tuples of Line, in book order


def read_book(path):
    """The Book in the file at `path`, told apart by its contents rather than its name."""
    with open(path, "rb") as f:
        head = f.read(1024)
    if b"%PDF-" in head:
        return Book("pdf", _read_pdf(path))
    if head.startswith(b"PK\x03\x04"):
        return Book("epub", _read_epub(path))
    if head[60:68] == b"BOOKMOBI" or head.startswith((b"CONT\x01\x00\x02\x00", b"\xeaDRMION")):  # Kindle formats
        raise DigitalError(f"Kindle files can't be read here, only a PDF or an EPUB. {PHOTO_HINT}")
    raise DigitalError(NOT_A_BOOK)


def _line(text):
    """One line of the file's text -> stored text ("" when nothing is left). Soft hyphens only mark where a word
    may break, so they go: a search for "chocolate" has to find "choc\u00adolate"."""
    return capture.plain(text.replace("\u00ad", "")) or ""


_PAGE = re.compile(r"(?:page|pg\.?|p\.)?\s*([0-9A-Za-z-]{1,12})\.?", re.I)


def _page_label(s):
    """A page number from the file, cleaned ("Page 12." -> "12"), or None if it isn't one."""
    m = _PAGE.fullmatch(capture.plain(s or "") or "")
    return m.group(1) if m else None


def _section(lines):
    """[(text, page)] -> a section: long lines split, runs of blank lines joined, none at either end."""
    out = []
    for text, page in lines:
        while len(text) > LINE_CHARS:
            cut = text.rfind(" ", LINE_CHARS // 2, LINE_CHARS)
            cut = cut if cut > 0 else LINE_CHARS
            out.append(Line(text[:cut], page))
            text = text[cut:].lstrip()
        if text or (out and out[-1].text):
            out.append(Line(text, page))
    while out and not out[-1].text:
        out.pop()
    if out:
        out[0] = out[0]._replace(start=True)
    return tuple(out)


def _letters(lines):
    return sum(c.isalpha() for ln in lines for c in ln.text)


# ======================================================== EPUB
_CONTENT_TYPES = ("application/xhtml+xml", "text/html")
_CONTENT_NAME = re.compile(r"\.x?html?$", re.I)


def _read_epub(path):
    try:
        with open(path, "rb") as f:
            _check_directory(f)
            with zipfile.ZipFile(f) as z:
                return _Epub(z).sections()
    except DigitalError:
        raise
    # what zipfile, zlib, expat and the HTML parser raise on a file that is damaged or made to look it
    except (zipfile.BadZipFile, zlib.error, expat.ExpatError, struct.error, OSError, EOFError, ValueError, LookupError,
            RuntimeError, AssertionError) as e:
        raise DigitalError(BAD_EPUB) from e


def _check_directory(f):
    """Refuse a zip whose index is enormous: zipfile reads the whole of it, and builds an object per entry, before
    anything can be counted. Finds the end record the way zipfile does. The 64-bit form, which a book never needs,
    is refused: it has a second place to state the size."""
    size = f.seek(0, os.SEEK_END)
    f.seek(max(0, size - 22 - 65535 - 20))
    tail = f.read()
    end = len(tail) - 22
    if tail[end:end + 4] != b"PK\5\6" or tail[-2:] != b"\0\0":
        end = tail.rfind(b"PK\5\6")
    if end < 0 or len(tail) - end < 22:
        raise DigitalError(BAD_EPUB)
    entries, directory = struct.unpack("<HL", tail[end + 10:end + 16])
    if entries > MAX_MEMBERS or directory > MAX_DIRECTORY or tail[max(0, end - 20):end].startswith(b"PK\6\7"):
        raise DigitalError(TOO_BIG)
    f.seek(0)


def _xml(data):
    """An XML file as [(element name, {attribute: value})], names without their namespaces. An entity declaration
    is refused: expanding them is how a small file fills the memory."""
    out = []
    p = expat.ParserCreate(namespace_separator=" ")

    def entity(*_):
        raise DigitalError(BAD_EPUB)

    p.EntityDeclHandler = entity
    p.StartElementHandler = lambda name, attrs: out.append(
        (name.rsplit(" ", 1)[-1], {k.rsplit(" ", 1)[-1]: v for k, v in attrs.items()}))
    p.Parse(data, True)
    return out


def _html(data):
    """The bytes of an XHTML document as text."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    m = re.match(rb"\s*<\?xml[^>]{0,100}encoding=[\"']([\w-]{1,20})", data)
    enc = m.group(1).decode().lower() if m else "utf-8"
    return data.decode(enc if enc in ("iso-8859-1", "windows-1252") else "utf-8-sig", "replace")


class _Epub:
    def __init__(self, z):
        self.z, self.left = z, MAX_READ
        infos = z.infolist()
        if len(infos) > MAX_MEMBERS or sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise DigitalError(TOO_BIG)
        for i in infos:
            name = i.orig_filename
            if name.startswith("/") or "\\" in name or re.match(r"[A-Za-z]:", name) or ".." in name.split("/"):
                raise DigitalError(UNSAFE)
        if any(i.flag_bits & 1 for i in infos):  # a zip password
            raise DigitalError(PROTECTED)
        self.names = set(z.namelist())

    def read(self, name):
        info = self.z.getinfo(name)
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise DigitalError(BAD_EPUB)
        out, limit = bytearray(), min(MAX_MEMBER, self.left)
        with self.z.open(info) as f:
            while block := f.read(65536):
                out += block
                if len(out) > limit:
                    raise DigitalError(TOO_BIG)
        self.left -= len(out)
        return bytes(out)

    @staticmethod
    def resolve(href, base=""):
        """(member name, fragment) for a link found in `base`, or (None, None) for a link to somewhere else."""
        if re.match(r"[A-Za-z][\w+.-]*:", href):
            return None, None
        target, _, fragment = href.partition("#")
        target = unquote(target)
        if "\\" in target:
            raise DigitalError(UNSAFE)
        name = posixpath.normpath(posixpath.join(posixpath.dirname(base), target)) if target else base
        if name.startswith("/") or name.split("/")[0] == "..":
            raise DigitalError(UNSAFE)
        return name, unquote(fragment)

    def encrypted(self):
        """The files encryption.xml covers. Fonts are often listed (scrambled, not protected), which is fine."""
        name = "META-INF/encryption.xml"
        if name not in self.names:
            return set()
        uris = [a.get("URI", "") for el, a in _xml(self.read(name)) if el == "CipherReference"]
        return {unquote(u).lstrip("/") for u in uris}

    def sections(self):
        locked = self.encrypted()
        if any(_CONTENT_NAME.search(n) for n in locked):
            raise DigitalError(PROTECTED)
        opf = next((a["full-path"] for el, a in _xml(self.read("META-INF/container.xml"))
                    if el == "rootfile" and a.get("full-path")), None)
        if opf is None:
            raise DigitalError(BAD_EPUB)
        opf, _ = self.resolve(opf)
        if opf in locked:
            raise DigitalError(PROTECTED)
        package = _xml(self.read(opf))
        items = {a["id"]: a for el, a in package if el == "item" and a.get("id") and a.get("href")}
        docs = {}  # in order, each once
        for a in (a for el, a in package if el == "itemref"):
            item = items.get(a.get("idref"))
            if item is None or "nav" in item.get("properties", "").split():  # the contents list has no recipes
                continue
            name, _ = self.resolve(item["href"], opf)
            kind = item.get("media-type", "")
            if name and (kind in _CONTENT_TYPES or (not kind and _CONTENT_NAME.search(name))):
                docs[name] = True
        if locked & docs.keys():
            raise DigitalError(PROTECTED)
        if not docs or not docs.keys() <= self.names:
            raise DigitalError(BAD_EPUB)

        targets, page, out = self.page_list(items.values(), opf), None, []
        for name in docs:
            p = _DocText(targets.get(name, {}), page)
            p.feed(_html(self.read(name)))
            p.close()
            p.flush()
            page = p.page
            if section := _section(p.lines):
                out.append(section)
        if sum(_letters(s) for s in out) < BOOK_LETTERS:
            raise DigitalError(NO_TEXT)
        return tuple(out)

    def page_list(self, items, opf):
        """{document: {element id: page}} from the EPUB 3 page list, else the EPUB 2 one (the NCX). The id "" is
        the document's own start."""
        for wanted in (lambda a: "nav" in a.get("properties", "").split(),
                       lambda a: a.get("media-type") == "application/x-dtbncx+xml"):
            for a in filter(wanted, items):
                name, _ = self.resolve(a["href"], opf)
                if name not in self.names:
                    continue
                p = _PageList()
                p.feed(_html(self.read(name)))
                p.close()
                out = {}
                for href, label in p.pages:
                    doc, fragment = self.resolve(href, name)
                    label = _page_label(label)
                    if doc and label:
                        out.setdefault(doc, {})[fragment] = label
                if out:
                    return out
        return {}


class _PageList(HTMLParser):
    """[(href, label)] from an EPUB 3 navigation document or an EPUB 2 NCX. The NCX is XML, but it is read with the
    same forgiving parser, which knows no entities to expand."""

    def __init__(self):
        super().__init__()
        self.pages, self.inside, self.href, self.label = [], False, None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "nav":
            self.inside = "page-list" in (a.get("epub:type") or "").split() or a.get("role") == "doc-pagelist"
        elif tag == "pagelist":
            self.inside = True
        elif self.inside and tag == "a":
            self.href, self.label = a.get("href"), ""
        elif self.inside and tag == "pagetarget":
            self.href, self.label = None, ""
        elif self.inside and tag == "content":
            self.href = a.get("src")

    def handle_data(self, data):
        if self.label is not None:
            self.label += data

    def handle_endtag(self, tag):
        if tag in ("nav", "pagelist"):
            self.inside = False
        if tag in ("a", "pagetarget") and self.label is not None:
            if self.href:
                self.pages.append((self.href, self.label))
            self.href = self.label = None


_BLOCKS = frozenset("address article aside blockquote body caption dd details div dl dt figcaption figure footer form "
                    "h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section summary table tbody tfoot thead tr ul "
                    "br".split())
_HEADINGS = frozenset(("h1", "h2", "h3", "h4", "h5", "h6"))
_CELLS = frozenset(("td", "th"))
_SKIPPED = frozenset(("head", "script", "style", "svg", "template"))
_VOID = frozenset(("br", "hr", "img"))


class _DocText(HTMLParser):
    """The lines of one XHTML document, as [(text, page)] in `lines`: a line per block element."""

    def __init__(self, targets, page):
        super().__init__()
        self.targets, self.page = targets, targets.get("", page)
        self.lines, self.buf, self.line_page = [], [], None
        self.skip = self.pre = 0
        self.mark = None       # (tag, text so far) inside a page marker that has no title
        self.sup = False

    def flush(self):
        text = _line("".join(self.buf))
        if text:
            self.lines.append((text, self.line_page))
        self.buf = []
        self.line_page = None

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.skip = 0
        elif tag in _SKIPPED:
            self.skip += 1
        if self.skip:
            return
        if tag in _BLOCKS:
            self.mark = None
            self.flush()
            if tag in _HEADINGS:
                self.lines.append(("", self.page))  # a gap: a good place to cut
            elif tag == "pre":
                self.pre += 1
        elif tag in _CELLS:
            self.buf.append(" ")
        self.sup = tag == "sup"
        a = dict(attrs)
        if a.get("id") in self.targets and a["id"]:
            self.page = self.targets[a["id"]]
        if "pagebreak" in (a.get("epub:type") or "").split() or a.get("role") == "doc-pagebreak":
            label = _page_label(a.get("title")) or _page_label(a.get("aria-label"))
            self.page = label or self.page
            if tag not in _VOID:
                self.mark = (tag, [] if label is None else None)

    def handle_endtag(self, tag):
        if tag in _SKIPPED:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if self.mark and tag == self.mark[0]:
            if self.mark[1] is not None:
                self.page = _page_label("".join(self.mark[1])) or self.page
            self.mark = None
        if tag in _BLOCKS:
            self.flush()
            if tag == "pre":
                self.pre = max(0, self.pre - 1)

    def handle_data(self, data):
        if self.skip:
            return
        if self.mark:  # the marker's own number is not part of the text
            if self.mark[1] is not None:
                self.mark[1].append(data)
            return
        if self.pre:
            first, *rest = data.split("\n")
            self.add(first)
            for ln in rest:
                self.flush()
                self.add(ln)
        else:
            self.add(data)

    def add(self, data):
        if self.line_page is None and data.strip():
            self.line_page = self.page
        # 1<sup>1</sup>/<sub>2</sub> cups is one and a half, not 11/2
        if self.sup and data[:1].isdigit() and self.buf and self.buf[-1][-1:].isdigit():
            self.buf.append(" ")
        self.sup = False
        if data:
            self.buf.append(data)


# ======================================================== PDF
def _read_pdf(path):
    path = os.path.abspath(path)  # never read as an option, or as anything but a file
    code, info = _tool(["pdfinfo", path], 1024 * 1024, stderr=subprocess.STDOUT)
    info = info.decode("utf-8", "replace")
    if code:
        locked = re.search(r"password|encrypt|security handler", info, re.I)
        raise DigitalError(PROTECTED if locked else BAD_PDF)

    def field(name):
        # the last one: the document's own title and author are printed first, and can hold anything
        found = re.findall(rf"^{name}:[ \t]*(.*)$", info, re.M)
        return found[-1] if found else ""

    if field("Encrypted").startswith("yes"):
        raise DigitalError(PROTECTED)
    if not re.fullmatch(r"[0-9]{1,9}", field("Pages")):
        raise DigitalError(BAD_PDF)
    count = int(field("Pages"))
    if count > MAX_PAGES:
        raise DigitalError(TOO_BIG)

    code, out = _tool(["pdftotext", "-q", "-enc", "UTF-8", "-eol", "unix", path, "-"], MAX_PDF_TEXT)
    if code:
        raise DigitalError(BAD_PDF)
    pages = out.decode("utf-8", "replace").split("\f")[:count]
    pages = [[_line(ln) for ln in p.split("\n")] for p in pages]
    if sum(sum(c.isalpha() for ln in p for c in ln) >= PAGE_LETTERS for p in pages) < max(1, count * TEXT_PAGES):
        raise DigitalError(NO_TEXT)
    labels, printed = _pdf_labels(path, len(pages)), _printed_numbers(pages)
    numbered = ((p, label or number) for p, label, number in zip(pages, labels, printed))
    return tuple(s for p, n in numbered if (s := _section([(ln, n) for ln in p])))


def _tool(argv, limit, stderr=subprocess.DEVNULL):
    """Run a poppler command on an untrusted file: (exit status, output). Killed when it runs too long or prints more
    than `limit` bytes."""
    env = {"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C"}
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr, env=env)
    except FileNotFoundError as e:
        raise DigitalError(NO_TOOL) from e
    started = time.monotonic()
    timer = threading.Timer(TOOL_SECONDS, proc.kill)
    timer.daemon = True
    timer.start()
    try:
        # set from here, not in a preexec_fn, which isn't safe in a threaded server
        for what, most in ((resource.RLIMIT_AS, TOOL_MEMORY), (resource.RLIMIT_CPU, TOOL_SECONDS)):
            try:
                resource.prlimit(proc.pid, what, (most, most))
            except (OSError, ValueError, AttributeError):
                pass  # already finished, or a system without prlimit: the timeout still holds
        out = proc.stdout.read(limit + 1)
        if len(out) > limit:
            raise DigitalError(TOO_BIG)
        code = proc.wait()
    finally:
        timer.cancel()
        proc.kill()
        proc.wait()
        proc.stdout.close()
    if code < 0 and time.monotonic() - started >= TOOL_SECONDS:
        raise DigitalError("Reading this PDF took too long, so it was stopped.")
    return code, out


_FOLIO = re.compile(r"(?:page\s+)?\W{0,3}([0-9]{1,4})\W{0,3}", re.I)        # 124
_RUNNING = re.compile(r"([0-9]{1,4})\s.*|.*\s([0-9]{1,4})")                # 124 Soups, Soups 124


def _printed_numbers(pages):
    """The page number printed on each page, where that can be told. A number in the first or last two lines
    ("124", "124 Soups", "Soups 124") is only believed when enough pages agree on how far the printed numbers are
    from the count of pages, which quantities and step numbers don't; more are needed when the number never stands
    alone, since a line can also be "2 eggs" or "Serves 4". A page without one between two that agree (a
    photo, a chapter opener) gets the number it has to have."""
    offsets, alone = {}, {}    # how far off -> the pages that say so; and those where the number is the whole line
    for i, lines in enumerate(pages):
        lines = [ln for ln in lines if ln]
        for ln in lines[:2] + lines[-2:]:
            ln = ln[:200]
            if m := _FOLIO.fullmatch(ln):
                offsets.setdefault(int(m.group(1)) - i, set()).add(i)
                alone.setdefault(int(m.group(1)) - i, set()).add(i)
            elif m := _RUNNING.fullmatch(ln):
                offsets.setdefault(int(m.group(1) or m.group(2)) - i, set()).add(i)
    out = [None] * len(pages)
    share = len(pages) * 0.15
    groups = sorted(((o, found) for o, found in offsets.items()
                     if len(found) >= max(6, share) or len(alone.get(o, ())) >= max(3, share)),
                    key=lambda g: (-len(g[1]), g[0]))
    kept = []
    for offset, found in groups:
        mine = sorted(i for i in found if out[i] is None)
        for i in mine:
            out[i] = str(i + offset)
        kept.append((offset, mine))
    for offset, mine in kept:
        for a, b in zip(mine, mine[1:]):
            if not any(out[a + 1:b]):
                out[a + 1:b] = [str(i + offset) for i in range(a + 1, b)]
    return out


# ---- page labels ("iv", "123"): poppler's commands don't print them, so they are looked up in the file
def _pdf_labels(path, count):
    """Each page's label, None where the file gives none. Best effort: a file this can't follow has no labels."""
    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            ranges = _PdfObjects(mm).label_ranges()
        starts = [s for s, _ in ranges]
        out = []
        for i in range(count):
            k = bisect_right(starts, i) - 1
            out.append(_page_label(_format_label(ranges[k][1], i - starts[k])) if k >= 0 else None)
        return out
    except Exception:  # any malformed file at all: the page numbers are a help, not worth refusing the book for
        return [None] * count


def _format_label(d, n):
    n += d.get("St", 1)
    style, prefix = d.get("S"), d.get("P", b"")
    prefix = prefix[2:].decode("utf-16-be") if prefix.startswith(b"\xfe\xff") else prefix.decode("latin-1")
    if not 0 < n < 5000:
        number = ""
    elif style == "/D":
        number = str(n)
    elif style in ("/R", "/r"):
        number = ""
        for value, digits in zip((1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1),
                                 ("m", "cm", "d", "cd", "c", "xc", "l", "xl", "x", "ix", "v", "iv", "i")):
            number += digits * (n // value)
            n %= value
        number = number.upper() if style == "/R" else number
    elif style in ("/A", "/a"):
        number = chr((n - 1) % 26 + ord(style[1])) * ((n - 1) // 26 + 1)
    else:
        number = ""
    return prefix + number


class _Ref(int):
    """A reference to a numbered object."""


class _PdfObjects:
    """Just enough of the PDF format to follow the catalog to its page labels: objects are found by looking for
    "12 0 obj" rather than through the cross-reference table, and inside compressed object streams. When a number
    appears twice (a file that was edited) the later one is the current one."""
    OBJ = re.compile(rb"(?<![0-9])([0-9]{1,8})\s{1,8}[0-9]{1,5}\s{1,8}obj\b")
    TOKEN = re.compile(rb"\s*(?:(<<|>>|\[|\])|/([^\s<>\[\]()/%{}]*)|<([0-9A-Fa-f\s]*)>|(\()"
                       rb"|([0-9]{1,8})\s+[0-9]{1,5}\s+R\b|([+-]?[0-9]+)(?:\.[0-9]*)?|([A-Za-z]+))")
    SLICE = 256 * 1024

    def __init__(self, mm):
        self.mm = mm
        self.root = [int(m.group(1)) for m in re.finditer(rb"/Root\s{1,8}([0-9]{1,8})\s{1,8}[0-9]{1,5}\s{1,8}R\b", mm)][-1]
        self.objects = {}          # number -> (place in the file, the stream it was unpacked from or None)
        streams = []
        for m in self.OBJ.finditer(mm):
            self.objects[int(m.group(1))] = (m.end(), None)
            if b"/ObjStm" in mm[m.end():m.end() + 512]:
                streams.append(m.end())
            if len(self.objects) > MAX_OBJECTS:
                raise ValueError("too many objects")
        budget = LABEL_BUDGET
        for pos in streams:
            try:
                budget -= self._unpack(pos, budget)
            except (ValueError, KeyError, TypeError, AttributeError, zlib.error):
                continue  # not an object stream after all
            if budget <= 0:
                raise ValueError("too much to unpack")

    def _unpack(self, pos, budget):
        """Index the objects inside the object stream at `pos`; the bytes that took."""
        d, end = self.value(self.mm[pos:pos + 4096], 0)
        if d["Type"] != "/ObjStm" or d["Filter"] not in ("/FlateDecode", ["/FlateDecode"]):
            raise ValueError("not a plain object stream")
        begin = pos + re.compile(rb"\s*stream\r?\n").match(self.mm[pos + end:pos + end + 40]).end() + end
        stop = self.mm.find(b"endstream", begin, begin + budget)
        if stop < 0:
            raise ValueError("no end")
        data = zlib.decompressobj().decompress(self.mm[begin:stop], budget)
        header = [int(n) for n in data[:d["First"]].split()]
        for number, offset in zip(header[::2], header[1::2]):
            if self.objects.get(number, (-1,))[0] < pos:
                # a view, not a copy: one small stream can list the same bytes as any number of objects
                self.objects[number] = (pos, memoryview(data)[d["First"] + offset:][:self.SLICE])
                if len(self.objects) > MAX_OBJECTS:
                    raise OverflowError("too many objects")
        return stop - begin + len(data)

    def get(self, v):
        """`v`, followed while it is a reference."""
        for _ in range(8):
            if not isinstance(v, _Ref):
                return v
            pos, data = self.objects[v]
            v = self.value(self.mm[pos:pos + self.SLICE] if data is None else bytes(data), 0)[0]
        raise ValueError("reference loop")

    def label_ranges(self):
        """[(first page index, label dictionary)], in order."""
        tree = self.get(_Ref(self.root)).get("PageLabels")
        out, queue, seen = {}, [tree] if tree is not None else [], 0
        while queue:
            node = self.get(queue.pop())
            seen += 1
            if seen > 1000:
                raise ValueError("label tree too big")
            nums = self.get(node.get("Nums", []))
            for start, label in zip(nums[::2], nums[1::2]):
                label = self.get(label)
                out[int(self.get(start))] = {k: self.get(v) for k, v in label.items()}
            queue += self.get(node.get("Kids", []))
        return sorted(out.items(), key=lambda r: r[0])

    def value(self, buf, pos, depth=0):
        """(the PDF value at `pos`, where it ends). Names come back as "/Name", strings as bytes."""
        m = self.TOKEN.match(buf, pos)
        if not m or depth > 20:
            raise ValueError("not a PDF value")
        punct, name, hexed, paren, ref, number, word = m.groups()
        pos = m.end()
        if punct in (b"<<", b"["):
            items, close = [], b">>" if punct == b"<<" else b"]"
            while True:
                m = self.TOKEN.match(buf, pos)
                if m and m.group(1) == close:
                    pos = m.end()
                    break
                v, pos = self.value(buf, pos, depth + 1)
                items.append(v)
            if punct == b"[":
                return items, pos
            return {k[1:]: v for k, v in zip(items[::2], items[1::2])}, pos
        if name is not None:
            return "/" + name.decode("latin-1"), pos
        if hexed is not None:
            digits = b"".join(hexed.split())
            return bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode()), pos
        if paren:
            return self.string(buf, pos)
        if ref:
            return _Ref(ref), pos
        if number:
            return int(number), pos
        if word:
            return {b"true": True, b"false": False}.get(word), pos
        raise ValueError("unexpected end")

    ESCAPE = re.compile(rb"\\(?:([0-7]{1,3})|(\r\n|[\r\n])|(.))", re.S)

    def string(self, buf, pos):
        level, start = 1, pos
        while level:
            c = buf[pos:pos + 1]
            if not c:
                raise ValueError("unfinished string")
            pos += 2 if c == b"\\" else 1
            level += (c == b"(") - (c == b")")
        plain = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}

        def unescape(m):
            if m.group(1):
                return bytes([int(m.group(1), 8) & 255])
            return b"" if m.group(2) else plain.get(m.group(3), m.group(3))
        return self.ESCAPE.sub(unescape, buf[start:pos - 1]), pos


# ======================================================== chunks
@dataclass(frozen=True)
class Chunk:
    """A piece of a book. Every line of the book is in the `own` of exactly one chunk; `overlap` is the start of the
    next one, so that a recipe the cut goes through is whole here. A recipe that starts in the overlap belongs to
    the next chunk (starts_in_overlap)."""
    own: tuple
    overlap: tuple = ()

    @property
    def text(self):
        """The text for the model: "[page 12]" where the page changes, and OVERLAP_MARK before the overlap."""
        out, page = [], None
        for i, ln in enumerate(self.own + self.overlap):
            if i == len(self.own):
                out.append(OVERLAP_MARK)
            if ln.page and ln.page != page:
                page = ln.page
                out.append(f"[page {page}]")
            out.append(ln.text)
        return "\n".join(out)

    @property
    def pages(self):
        """(first, last) page of the chunk's own text, (None, None) when the file gives none."""
        known = [ln.page for ln in self.own if ln.page]
        return (known[0], known[-1]) if known else (None, None)

    def starts_in_overlap(self, title):
        """Whether the recipe called `title` starts in the overlap: its title is a heading there (a line, or two or
        three it wraps over) and not in the chunk's own text. False when the title isn't found, since a recipe read
        twice can be told from its twin later and one dropped twice is lost."""
        words = _words(title)
        return bool(words) and _has_heading(self.overlap, words) and not _has_heading(self.own, words)

    def halves(self):
        """The chunk as two, for another try at half the size; itself when it is too short."""
        cut = _cut(self.own, 0, sum(_size(ln) for ln in self.own) // 2)
        if not 0 < cut < len(self.own):
            return [self]
        return [Chunk(self.own[:cut], _overlap(self.own + self.overlap, cut)), Chunk(self.own[cut:], self.overlap)]


def _words(s):
    return re.findall(r"\w+", fold(s))


def _has_heading(lines, words):
    lines = [w for ln in lines if (w := _words(ln.text))]
    return any(sum(lines[i:i + n], []) == words for i in range(len(lines)) for n in (1, 2, 3))


def _size(ln):
    return len(ln.text) + 1


def _cut(lines, lo, size):
    """Where a chunk of at most `size` characters that starts at line `lo` ends: at the last section start in its
    final quarter, else the last gap there, else the last line that fits."""
    used, hi, floor = 0, lo, None
    while hi < len(lines) and (used + _size(lines[hi]) <= size or hi == lo):
        used += _size(lines[hi])
        hi += 1
        if floor is None and used >= size * 3 / 4:
            floor = hi
    if hi < len(lines) and floor is not None:
        for good in (lambda j: lines[j].start, lambda j: not lines[j - 1].text):
            found = next((j for j in range(hi, floor - 1, -1) if good(j)), None)
            if found:
                return found
    return hi


def _overlap(lines, cut):
    used, hi = 0, cut
    while hi < len(lines) and used + _size(lines[hi]) <= OVERLAP_CHARS:
        used += _size(lines[hi])
        hi += 1
    return tuple(lines[cut:hi])


def chunks(book):
    """The book as Chunks, in order. A last piece no longer than the overlap joins the chunk before it, so no chunk's
    text is longer than CHUNK_CHARS + OVERLAP_CHARS (plus its page marks)."""
    lines = [ln for section in book.sections for ln in section]
    out, lo = [], 0
    while lo < len(lines):
        cut = _cut(lines, lo, CHUNK_CHARS)
        overlap = _overlap(lines, cut)
        if cut + len(overlap) == len(lines):
            cut, overlap = len(lines), ()
        out.append(Chunk(tuple(lines[lo:cut]), overlap))
        lo = cut
    return out
