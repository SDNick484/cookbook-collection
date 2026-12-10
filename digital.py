"""Read a digital cookbook, a PDF or a DRM-free EPUB, and import its recipes into a book of the catalog.

Two parts. First the reader, pure functions: no routes, no database, no model call. read_book(path) gives the book as
sections of lines in book order (one section per PDF page, or per document of an EPUB), each line with the book page
it is on where the file says; chunks(book) cuts that into overlapping pieces, always the same pieces for the same
file. Anything that can't be read raises DigitalError, whose text is meant for the editor.

The file is untrusted. Every size is bounded by the constants below, and bytes are counted as they are unpacked
rather than believed from a header. Nothing is ever extracted or written to disk: an EPUB is read in memory, and
pdftotext (poppler-utils) writes to a pipe. It runs from an argument list, with a timeout, memory and CPU limits, and
none of the app's environment, which holds secrets.

PDF text is pdftotext's reading order, not `-layout`: that keeps the columns of a page side by side, so an
ingredient list comes out mixed line by line with the method next to it.

Then the import job ("the import job" below, to the end): the model reads each chunk in the background, the recipes
are matched to the book's index rows, and everything is written in one transaction. Its section says how.
"""
import argparse, contextlib, fcntl, hashlib, json, mmap, os, posixpath, re, resource, secrets, sqlite3, struct, subprocess
import sys, threading, time, zipfile, zlib
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote
from xml.parsers import expat

if __name__ == "__main__":  # the command line (main, at the end of the file)
    _db = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parent / "data") / "cookbooks.db"
    if not _db.exists():  # importing app would create, and seed, a database that isn't there
        print(f"digital: no database at {_db}. Set DATA_DIR to the app's data folder.", file=sys.stderr)
        sys.exit(1)
    import app  # noqa: F401
    import digital  # the module app.py imported; this copy stops here, or its routes would be registered twice
    sys.exit(digital.main())

import app as core  # first: it imports every module in its own order, this one and capture among them
import capture
import changes
import house
import scan
from app import app, clean, db, editor_required, fold, make_err, page_sort

from flask import g, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.formparser import parse_form_data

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


# ======================================================== the import job
# POST a file against a book -> the file is read into chunks and deleted -> a thread sends each chunk to the model ->
# the recipes are merged, matched to the book's index rows and written in one transaction, or not at all.
#
# Rows. The job is a photo_jobs parent with status 'digital' (scan.PARENT_STATUSES): `rows` is JSON about the file and,
# once it is done, the counts; `error` says why it failed; with neither it is still running, if its process is alive
# (`owner`, scan.owner_alive). A child row per chunk (page_no 1..n) is 'queued', 'running', 'done' or 'error' like a
# scan page, plus two that cost no model call today and so aren't counted by pages_today(): 'reused' (its result came
# from an earlier upload of the same file) and 'unsent' (the job ended before its turn). Queued chunks do count while
# the job runs, so two jobs can't both be let in under the same limit. A child's `rows` is its result, never its text.
#
# One thread per import, one chunk at a time: an import takes at most one of the two reading slots, so a photo or an
# index scan started meanwhile doesn't wait behind a whole book. It stops at the first chunk that fails, since nothing
# will be written anyway; the same file again reads only what is missing.
IMPORT_OP = "digital-import"
UPLOAD_MAX = 100 * 1024 * 1024         # Cloudflare refuses a bigger request body; the command line has no limit
FORM_EXTRA = 64 * 1024                 # the multipart wrapping around the file
IMPORT_MAX_TOKENS = 24_000             # a chunk is ~7k tokens of text, and its recipes as labelled lines a bit more
RETRY_PAUSE = 20                       # seconds before a chunk that failed is tried once more
RESULT_VERSION = 1                     # bump when a stored chunk result should no longer be reused

AGAIN = "Choose the same file again to read only the parts that are missing."
STOPPED = f"Reading the book stopped partway (the server may have restarted). Nothing was added to the book. {AGAIN}"
NO_KEY = "Reading a cookbook needs ANTHROPIC_API_KEY in /etc/conf.d/cookbooks"
NO_RECIPES = "No recipes were found in that file, so nothing was changed."
BUSY = "This book is being read already."
TOO_LARGE = ("That file is over 100 MB, which is too large to upload. Copy it to the server and use the command line "
             "instead (README, “Digital cookbooks”).")


class Refused(Exception):
    """An import that can't start: (HTTP status, words for the editor, more JSON for the response)."""
    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


class ImportFailed(Exception):
    """An import that can't finish; the message is for the editor."""


class _CutOff(ImportFailed):
    """The reply hit max_tokens."""


# ---- the model
INTRO = ("Below, between <book_text> tags, is part of the text of a cookbook. Transcribe every recipe in it.")
MANY = """

There can be many recipes, or none, so also:
- Start each recipe with a line of its own, === RECIPE | 123 ===, where 123 is the page it starts on: the number in the last [page 123] line before its title. If there is no such line, write === RECIPE ===. Then its labelled lines.
- Give the recipes in the order they come, each with its whole ingredient list and every step. Transcribe them; don't rewrite, shorten or sum up.
- Skip everything that is not a recipe: introductions, essays, technique chapters, menus, tables of contents and the book's index. Leave out DESCRIPTION.
- If the text starts partway through a recipe, skip that first piece.
- A recipe whose title comes after the line "{mark}" belongs to the next part: skip it. Do read on past that line to finish a recipe that began before it.
- If a recipe is still going when the text ends, transcribe what is there and write === CUT OFF === on a line after it.
- If there is no recipe at all, reply with only === NONE ==="""


def prompt():
    return INTRO + capture.RULES.format(thing="book", continued="") + MANY.format(mark=OVERLAP_MARK)


def call_claude(text):
    """Read one chunk's text. Returns (reply, stop_reason). Tests patch this."""
    body = text.replace("</book_text", "</ book_text")  # the book can't close its own tag
    return scan.model_call([{"type": "text", "text": f"{prompt()}\n\n<book_text>\n{body}\n</book_text>"}],
                           IMPORT_MAX_TOKENS)


_MARK = re.compile(r"[\s*`#]*={2,}\s*(RECIPE|CUT|NONE)\b(.*)", re.I)


def parse_recipes(reply, chunk):
    """The model's reply about a chunk -> [{"name", "page", "cut", "doc"}] in order, doc as house.parse_doc gives it.
    Left out: what has no name, what has neither ingredients nor steps, and what starts in the overlap (it belongs to
    the next chunk). A page the chunk doesn't have is dropped. A reply in some other form is an ImportFailed."""
    blocks, none = [], False
    for ln in (reply or "").splitlines():
        m = _MARK.match(ln)
        kind = m.group(1).upper() if m else None
        if kind == "RECIPE":
            blocks.append({"page": _page_label(m.group(2).strip(" |:=*`#")), "cut": False, "lines": []})
        elif kind == "CUT" and blocks:
            blocks[-1]["cut"] = True
        elif kind == "NONE":
            none = True
        elif blocks and kind is None:
            blocks[-1]["lines"].append(ln)
    if not blocks and not none:
        raise ImportFailed("the reply wasn't in the expected form" if (reply or "").strip() else "the reply was empty")
    pages = {ln.page for ln in chunk.own + chunk.overlap if ln.page}
    out = []
    for b in blocks:
        f = capture.parse_reply("\n".join(b["lines"]))
        f["description"] = None  # headnotes aren't imported
        doc, _warnings, _missing = capture.to_doc(f)
        name = doc["name"]
        if name and (doc["ingredients"] or doc["steps"]) and not chunk.starts_in_overlap(name):
            out.append({"name": name, "page": b["page"] if b["page"] in pages else None, "cut": b["cut"], "doc": doc})
    return out


def _read(chunk, ask):
    reply, stop = ask(chunk.text)
    if stop == "refusal":
        raise ImportFailed("Claude declined to read it")
    if stop == "max_tokens":
        raise _CutOff("the reply was cut off")
    return parse_recipes(reply, chunk)


def read_chunk(chunk, ask):
    """A chunk's recipes. One more try when it fails: as two halves if the reply was cut off, else the same again."""
    try:
        return _read(chunk, ask)
    except _CutOff:
        halves = chunk.halves()
        if len(halves) == 1:
            raise
        return [r for half in halves for r in _read(half, ask)]
    except Exception as e:  # noqa: BLE001 — a timeout, an overloaded API, a reply in the wrong form
        app.logger.info("digital import: a chunk failed, trying it once more: %s", e)
        time.sleep(RETRY_PAUSE)
        return _read(chunk, ask)


# ---- merging and matching
def _page_no(page):
    """The first number in a page text ("342-44" -> 342), None without one."""
    m = re.search(r"\d+", page or "")
    return int(m.group()) if m else None


def _line_key(doc):
    if doc["ingredients"]:
        return [(fold(x["quantity_text"] or ""), fold(x["unit"] or ""), fold(x["item"])) for x in doc["ingredients"]]
    return [fold(x["text"]) for x in doc["steps"]]


def merge_recipes(parts):
    """The recipes of every chunk (lists, in book order) as one list without the ones the overlap read twice: the same
    folded name, and the same page, or the same ingredient lines (steps, with no ingredients), or one of them cut off
    at the end of its chunk and the other from the next. The fuller copy is kept, in the first one's place."""
    out, by_name = [], {}
    for n, part in enumerate(parts):
        for r in part:
            r = {**r, "part": n}
            same = by_name.setdefault(fold(r["name"]), [])
            page = _page_no(r["page"])
            i = next((i for i in same if (page is not None and page == _page_no(out[i]["page"]))
                      or _line_key(out[i]["doc"]) == _line_key(r["doc"])
                      or (abs(out[i]["part"] - n) == 1 and (out[i]["cut"] or r["cut"]))), None)
            if i is None:
                same.append(len(out))
                out.append(r)
                continue
            fuller = max(out[i], r, key=lambda x: (not x["cut"], len(x["doc"]["ingredients"]) + len(x["doc"]["steps"])))
            out[i] = {**fuller, "page": out[i]["page"] or r["page"]}
    return out


STOP_WORDS = frozenset("a an and the of with in on for to or from by at as s d l al alla alle allo ai con di da dal de del "
                       "della delle dei degli e ed il lo i gli la le les du des et au aux en y el los las un una une "
                       "und mit der die das".split())


def _name_words(s):
    words = set(_words(s))
    return frozenset(words - STOP_WORDS or words)


def match(recipes, rows, paged):
    """Which index row each recipe read is: {index in recipes: row id}. `recipes` need "name" and "page"; `rows` are
    the book's recipes (id, name, heading, page); `paged` says whether the file gives page numbers at all.

    A row's words are its heading and name together, since a photographed index splits "Chicken | braised with figs".
    It is a candidate when the words are the same set, or when the page is the same and one set contains the other;
    in a file without pages, when one contains the other and the smaller has two words or more and at least half as
    many as the larger. Best first: the same words, the most words in common, the same page, the lowest id. Each
    recipe gets one row and each row one recipe: the better match keeps it, the other takes its next candidate."""
    known, by_word = {}, {}
    for r in rows:
        words = _name_words(f"{r['heading'] or ''} {r['name']}")
        known[r["id"]] = (words, _page_no(r["page"]))
        for w in words:
            by_word.setdefault(w, set()).add(r["id"])
    pairs = []
    for n, r in enumerate(recipes):
        words, page = _name_words(r["name"]), _page_no(r["page"])
        for rid in set().union(*(by_word.get(w, ()) for w in words)):
            theirs, their_page = known[rid]
            same_page = page is not None and page == their_page
            if words != theirs:
                small, large = sorted((len(words), len(theirs)))
                if not (words < theirs or theirs < words):
                    continue
                if not same_page and (paged or small < 2 or small * 2 < large):
                    continue
            pairs.append((words != theirs, -len(words & theirs), not same_page, rid, n))
    out, taken = {}, set()
    for _, _, _, rid, n in sorted(pairs):
        if n not in out and rid not in taken:
            out[n] = rid
            taken.add(rid)
    return out


# ---- writing
# recipe_details.updated_at of what an import wrote has microseconds; a save by an editor (CURRENT_TIMESTAMP) never
# does. So details with any other stamp are an editor's work, whether changed since the last import or typed in
# before the first, and an import leaves them alone. The stamp travels with the details through undo, and through
# the JSON export and back, so nothing else has to remember it.
_IMPORT_STAMP = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{6}")


def _stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


def book_refusal(book):
    """Why a file can't be imported into this book row (None: there is no such book), or None if it can be. Only
    ordinary cookbooks we have: the house book's recipes are ours, a website's come from the web, and a wanted book
    isn't here yet."""
    if book is None:
        return "That book is no longer in the catalog."
    if book["kind"] == "house":
        return "The house book holds our own recipes, so a file can't be added to it."
    if book["kind"] is not None:
        return "A file can be added to a cookbook, not to a website's recipes."
    if book["status"] == "wanted":
        return "This book is on the wanted list. Use Bought it first, then add the file."
    return None


def _info(job):
    return json.loads(job["rows"])


def _job(con, job_id):
    return con.execute("SELECT * FROM photo_jobs WHERE id=? AND status='digital'", (job_id,)).fetchone()


def _running(job):
    return job is not None and job["error"] is None and "counts" not in _info(job)


def save(job_id, actor):
    """Write what the job read into its book: one transaction, one batch in Recent changes. Returns the counts."""
    con = core.connect()
    try:
        con.execute("BEGIN IMMEDIATE")  # only now: no model call runs under the write lock
        job = _job(con, job_id)
        if not _running(job):
            raise ImportFailed(STOPPED)
        info, bid = _info(job), job["book_id"]
        # by uid too: an id is reused after a delete
        book = con.execute("SELECT * FROM books WHERE id=? AND uid=?", (bid, info["book_uid"])).fetchone()
        why = book_refusal(book)
        if why:
            raise ImportFailed(f"{why} Nothing was added.")
        kids = con.execute("SELECT status, rows FROM photo_jobs WHERE parent_id=? ORDER BY page_no", (job_id,)).fetchall()
        if len(kids) != info["chunks"] or any(k["status"] not in ("done", "reused") for k in kids):
            raise ImportFailed(STOPPED)
        recipes = merge_recipes([json.loads(k["rows"])["recipes"] for k in kids])
        if not recipes:
            raise ImportFailed(NO_RECIPES)
        rows = con.execute("SELECT r.id, r.name, r.heading, r.page, d.updated_at AS stamp FROM recipes r "
                           "LEFT JOIN recipe_details d ON d.recipe_id=r.id WHERE r.book_id=?", (bid,)).fetchall()
        by_id, found = {r["id"]: r for r in rows}, match(recipes, rows, info["paged"])
        rec, stamp = changes.Recorder(con, op=IMPORT_OP, actor=actor, bulk=True), _stamp()
        counts = {"read": len(recipes), "matched": 0, "added": 0, "skipped": 0}
        for n, r in enumerate(recipes):
            if n not in found:
                rid = con.execute("INSERT INTO recipes(book_id, name, page, page_sort, source) VALUES (?,?,?,?,'digital')",
                                  (bid, r["name"], r["page"], page_sort(r["page"]))).lastrowid
                rec.created("recipe", rid)
                counts["added"] += 1
            else:
                rid = found[n]
                if by_id[rid]["stamp"] is not None and not _IMPORT_STAMP.fullmatch(by_id[rid]["stamp"]):
                    counts["skipped"] += 1
                    continue
                rec.recipe(rid)
                if r["page"] and not clean(by_id[rid]["page"]):
                    con.execute("UPDATE recipes SET page=?, page_sort=? WHERE id=?", (r["page"], page_sort(r["page"]), rid))
                counts["matched"] += 1
            house.save_details(con, rid, r["doc"], rec, updated_at=stamp)
        rec.book(bid)
        con.execute("UPDATE books SET digital=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (info["kind"], bid))
        counts["left"] = con.execute("SELECT count(*) FROM recipes WHERE book_id=? AND id NOT IN "
                                     "(SELECT recipe_id FROM recipe_details)", (bid,)).fetchone()[0]
        counts["incomplete"] = sum(r["cut"] for r in recipes)
        rec.finish()
        con.execute("UPDATE photo_jobs SET rows=? WHERE id=?", (json.dumps({**info, "counts": counts}), job_id))
        con.commit()
        return counts
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


# ---- jobs
def fail(con, job_id, message):
    """End a job that is still running, in the caller's transaction: the chunks never sent stop counting."""
    if con.execute("UPDATE photo_jobs SET error=? WHERE id=? AND status='digital' AND error IS NULL "
                   "AND json_extract(rows, '$.counts') IS NULL", (message, job_id)).rowcount:
        con.execute("UPDATE photo_jobs SET status='unsent' WHERE parent_id=? AND status='queued'", (job_id,))
        con.execute("UPDATE photo_jobs SET status='error', error=? WHERE parent_id=? AND status='running'",
                    (message, job_id))


def settle(con):
    """End the jobs whose process is gone (a restart, a worker that crashed, a command line that was stopped)."""
    for j in con.execute("SELECT * FROM photo_jobs WHERE status='digital' AND error IS NULL").fetchall():
        if _running(j) and not scan.owner_alive(j["owner"]):
            fail(con, j["id"], STOPPED)


def _earlier(con, uid, sha256):
    """{key: result} of the chunks read by earlier imports of this file into this book, while their rows last."""
    out = {}
    for (rows,) in con.execute(
            "SELECT k.rows FROM photo_jobs k JOIN photo_jobs p ON p.id=k.parent_id WHERE p.status='digital' "
            "AND json_extract(p.rows, '$.book_uid')=? AND json_extract(p.rows, '$.sha256')=? "
            "AND k.status IN ('done', 'reused') AND k.rows IS NOT NULL", (uid, sha256)):
        out[json.loads(rows)["key"]] = rows
    return out


def _key(chunk):
    """What a chunk's result depends on, hashed: its text and the prompt. Not the model, so that changing it
    doesn't cost a half-read book what it has."""
    return hashlib.sha256(f"{RESULT_VERSION}\n{prompt()}\n{chunk.text}".encode()).hexdigest()


def read_file(path, f):
    """(Book, {"size", "sha256"}) of the file at `path`, open as `f`."""
    f.seek(0)
    digest = hashlib.file_digest(f, "sha256").hexdigest()
    return read_book(path), {"size": os.fstat(f.fileno()).st_size, "sha256": digest}


def start(con, book_id, book, about, job_id=None):
    """Make the job's rows; returns (job id, [(child id, part number, Chunk)] still to read). Refused when the book
    can't take a file, is being read already, or has more parts than are left of today's limit."""
    pieces = chunks(book)
    keys = [_key(c) for c in pieces]
    owner, now, job_id = scan.job_owner(), time.time(), job_id or secrets.token_urlsafe(12)
    con.commit()
    con.execute("BEGIN IMMEDIATE")  # one import per book, and the daily count, agree across processes
    try:
        row = con.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
        why = book_refusal(row)
        if why:
            raise Refused(400, why)
        settle(con)
        check_idle(con, book_id)
        con.execute("DELETE FROM photo_jobs WHERE created < ?", (now - scan.PHOTO_JOB_KEEP,))
        done = _earlier(con, row["uid"], about["sha256"])
        need, used = sum(k not in done for k in keys), scan.pages_today(con)
        if used + need > scan.PHOTO_DAILY_LIMIT:
            left = max(scan.PHOTO_DAILY_LIMIT - used, 0)
            raise Refused(429, f"Reading this book takes {need} page{'' if need == 1 else 's'} of today's limit of "
                          f"{scan.PHOTO_DAILY_LIMIT}, and {left} {'is' if left == 1 else 'are'} left. "
                          + ("It resets at midnight; " if need <= scan.PHOTO_DAILY_LIMIT else "")
                          + "PHOTO_DAILY_LIMIT in /etc/conf.d/cookbooks raises it.",
                          daily_limit=True, needed=need, left=left)
        paged = any(ln.page for s in book.sections for ln in s)
        con.execute("INSERT INTO photo_jobs (id, book_id, status, rows, created, owner) VALUES (?,?,'digital',?,?,?)",
                    (job_id, book_id, json.dumps({**about, "kind": book.kind, "book_uid": row["uid"], "paged": paged,
                                                  "chunks": len(pieces)}), now, owner))
        todo = []
        for n, (c, k) in enumerate(zip(pieces, keys), 1):
            kid = secrets.token_urlsafe(12)
            con.execute("INSERT INTO photo_jobs (id, book_id, status, rows, created, parent_id, page_no, owner) "
                        "VALUES (?,?,?,?,?,?,?,?)", (kid, book_id, "reused" if k in done else "queued", done.get(k), now,
                                                     job_id, n, owner))
            if k not in done:
                todo.append((kid, n, c))
        con.commit()
    except BaseException:
        con.rollback()
        raise
    app.logger.info("digital import %s: book %s, %d parts, %d to read", job_id, book_id, len(pieces), need)
    return job_id, todo


def check_idle(con, book_id):
    for j in con.execute("SELECT * FROM photo_jobs WHERE status='digital' AND book_id=? AND error IS NULL", (book_id,)):
        if _running(j) and scan.owner_alive(j["owner"]):
            raise Refused(409, BUSY, job=j["id"])


def _end(job_id, message, tries=5):
    """fail(), for a thread that is about to end: until it is written, the job looks alive."""
    con = core.connect()
    try:
        fail(con, job_id, message)
        con.commit()
    except sqlite3.OperationalError:  # the database stayed locked for busy_timeout
        if tries <= 1:
            raise
        con.close()
        _end(job_id, message, tries - 1)
    finally:
        con.close()


def run(job_id, todo, actor, progress=lambda *_: None):
    """Read the chunks, then save: the job's thread, or the command line itself. Any failure ends the job."""
    try:
        for i, (kid, n, chunk) in enumerate(todo):
            con = core.connect()
            try:
                job = _job(con, job_id)
                if not _running(job):  # ended from elsewhere, or cleaned up: don't spend another call on it
                    raise ImportFailed(STOPPED)
                total = _info(job)["chunks"]
            finally:
                con.close()
            first, last = chunk.pages
            where = f" (page {first})" if first and first == last else f" (pages {first} to {last})" if first else ""
            progress(f"Reading part {n} of {total}{where}")

            def ask(text, kid=kid):
                with scan.photo_slot(kid):
                    return call_claude(text)
            try:
                recipes = read_chunk(chunk, ask)
            except Exception as e:  # noqa: BLE001
                what = f"Part {n} of {total}{where} couldn't be read: {str(e).rstrip('.') or type(e).__name__}."
                scan.finish_job(kid, error=what)
                raise ImportFailed(f"{what} Nothing was added to the book. {AGAIN}")
            scan.finish_job(kid, rows=json.dumps({"key": _key(chunk), "recipes": recipes}, ensure_ascii=False))
            todo[i] = None  # the text of a part that is read is no longer needed
        progress("Saving")
        counts = save(job_id, actor)
        app.logger.info("digital import %s: %s", job_id, counts)
    except BaseException as e:  # noqa: BLE001 — whatever it was, the job must not look alive
        if isinstance(e, ImportFailed):
            message = str(e)
        elif isinstance(e, Exception):
            app.logger.exception("digital import %s failed", job_id)
            message = (f"The recipes couldn't be saved ({type(e).__name__}). Nothing was added to the book. Choose the "
                       "same file again: what was read is kept for a day.")
        else:
            message = STOPPED  # Ctrl-C on the command line
        app.logger.info("digital import %s ended: %s", job_id, message)
        _end(job_id, message)
        if not isinstance(e, Exception):
            raise


def state(con, job):
    """A job as the two routes send it (README, "Digital cookbooks")."""
    if _running(job) and not scan.owner_alive(job["owner"]):
        fail(con, job["id"], STOPPED)
        con.commit()
        job = _job(con, job["id"])
    info = _info(job)
    kids = [r[0] for r in con.execute("SELECT status FROM photo_jobs WHERE parent_id=?", (job["id"],))]
    read = sum(s in ("done", "reused") for s in kids)
    out = {"job": job["id"], "book_id": job["book_id"], "status": "running", "file": info.get("file"),
           "size": info["size"], "kind": info["kind"],
           "chunks": {"total": info["chunks"], "done": read, "reused": kids.count("reused")}}
    if job["error"] is not None:
        return {**out, "status": "error", "error": job["error"]}
    if "counts" in info:
        return {**out, "status": "done", "counts": info["counts"]}
    return {**out, "stage": "saving" if read == info["chunks"] else "reading", "elapsed": int(time.time() - job["created"])}


# ---- uploaded files
def upload_dir():
    return core.DATA_DIR / "digital"


def migrate(con):
    """No schema: the folder an upload waits in, a sweep of the files a crash left there, and the jobs it ended."""
    upload_dir().mkdir(parents=True, exist_ok=True)
    sweep()
    settle(con)
    con.commit()


def sweep():
    """Delete uploads nobody is reading. A request holds a lock on its file, which goes with its process."""
    for p in upload_dir().iterdir():
        with contextlib.suppress(OSError), open(p, "rb") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            p.unlink()


@contextlib.contextmanager
def _uploaded(job_id):
    """The request's file, (path, open file, its name), gone from disk on the way out. The body is parsed here rather
    than by request.files: for the bigger size limit, and so that the file is written once, straight to where it is
    read from, not to memory or /tmp first."""
    if (request.content_length or 0) > UPLOAD_MAX + FORM_EXTRA:
        raise Refused(413, TOO_LARGE)
    opened = []
    upload_dir().mkdir(parents=True, exist_ok=True)

    def factory(*_a, **_kw):
        path = upload_dir() / f"{job_id}.{len(opened)}"
        f = open(path, "w+b")
        opened.append((path, f))
        fcntl.flock(f, fcntl.LOCK_EX)
        return f
    try:
        try:
            _, _, files = parse_form_data(request.environ, stream_factory=factory, max_form_memory_size=FORM_EXTRA,
                                          max_content_length=UPLOAD_MAX + FORM_EXTRA, max_form_parts=4)
        except RequestEntityTooLarge:
            raise Refused(413, TOO_LARGE)
        f = files.get("file")
        if f is None or not f.filename:
            raise Refused(400, "No file")
        f.stream.flush()
        path = next(p for p, opened_file in opened if opened_file is f.stream)
        yield path, f.stream, (capture.plain(os.path.basename(f.filename)) or "")[:200]
    finally:
        for path, f in opened:
            path.unlink(missing_ok=True)
            f.close()


# ---- routes (editors only)
def _spawn(job_id, todo, actor):
    threading.Thread(target=run, args=(job_id, todo, actor), daemon=True).start()


@app.post("/admin/api/books/<int:book_id>/digital")
@editor_required
def digital_start(book_id):
    """One PDF or EPUB (form field `file`, at most 100 MB) for this book. 202 {job, ...}; poll
    GET /admin/api/digital/<job>."""
    con = db()
    book = con.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    if not book:
        return make_err(404, "No such book")
    job_id = secrets.token_urlsafe(12)
    try:  # what can be refused without reading the file, first
        why = book_refusal(book)
        if why:
            raise Refused(400, why)
        if not scan.ANTHROPIC_API_KEY:
            raise Refused(503, NO_KEY)
        check_idle(con, book_id)
        sweep()
        with _uploaded(job_id) as (path, f, name):
            read, about = read_file(path, f)
        job_id, todo = start(con, book_id, read, {**about, "file": name}, job_id)
    except Refused as e:
        return make_err(e.status, e.message, **e.extra)
    except DigitalError as e:
        return make_err(400, str(e))
    _spawn(job_id, todo, g.editor)
    return jsonify(state(con, _job(con, job_id))), 202


@app.get("/admin/api/digital/<job_id>")
@editor_required
def digital_status(job_id):
    con = db()
    job = _job(con, job_id)
    if not job:
        return make_err(404, "No such import (they are kept for a day)")
    return jsonify(state(con, job))


@app.get("/admin/api/books/<int:book_id>/digital")
@editor_required
def digital_latest(book_id):
    """{"job": the book's latest import as above, or null}: what its page needs to show one that is running."""
    con = db()
    job = con.execute("SELECT * FROM photo_jobs WHERE status='digital' AND book_id=? ORDER BY created DESC, rowid DESC "
                      "LIMIT 1", (book_id,)).fetchone()
    return jsonify(job=state(con, job) if job else None)


# ---- the command line
def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m digital", description="Read the recipes of a PDF or EPUB cookbook "
                                 "into a book of the catalog, as uploading it does, with no limit on the file's size. "
                                 "The service can keep running, and the file is left where it is.")
    ap.add_argument("book", help="the book's uid, or the number in its page's address (#/book/12)")
    ap.add_argument("file", type=Path, help="the PDF or EPUB")
    args = ap.parse_args(argv)
    con = core.connect()
    try:
        by = "uid" if core.UID_RE.fullmatch(args.book) else "id"
        book = con.execute(f"SELECT * FROM books WHERE {by}=?", (args.book,)).fetchone()
        if not book:
            raise Refused(404, f"No book with the {by} {args.book}.")
        why = book_refusal(book)
        if why:
            raise Refused(400, why)
        if not scan.ANTHROPIC_API_KEY:
            raise Refused(503, NO_KEY)
        check_idle(con, book["id"])
        with open(args.file, "rb") as f:
            read, about = read_file(args.file, f)
        job_id, todo = start(con, book["id"], read, {**about, "file": args.file.name[:200]})
        print(f"“{book['title']}”: {len(todo)} parts to read", flush=True)
        run(job_id, todo, "digital", progress=lambda s: print(s, flush=True))
        end = state(con, _job(con, job_id))
    except Refused as e:
        print(f"digital: {e.message}", file=sys.stderr)
        return 1
    except (DigitalError, OSError, sqlite3.OperationalError) as e:
        print(f"digital: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(f"digital: stopped. {AGAIN}", file=sys.stderr)
        return 130
    finally:
        con.close()
    if end["status"] != "done":
        print(f"digital: {end['error']}", file=sys.stderr)
        return 1
    c = end["counts"]
    print(f"{c['read']} recipes read: {c['matched']} matched to the index, {c['added']} added, {c['skipped']} skipped "
          f"(edited by hand). {c['left']} of the book's recipes have no ingredients yet."
          + (f" {c['incomplete']} may be incomplete." if c["incomplete"] else ""))
    return 0
