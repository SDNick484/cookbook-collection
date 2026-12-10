"""Reading a PDF or EPUB cookbook (digital.py): the text, page numbers, every refusal, and the chunks.

The files are built by digital_files.py. The PDF tests run the real pdftotext (poppler-utils); they fail without it."""
import dataclasses
import mmap
import os
import random
import subprocess
import time
import tracemalloc
import zipfile
import zlib

import pytest

import app as A  # noqa: F401 — first, so that it registers every module
import digital as D
from digital_files import encryption, epub, pdf

TART = ["Walnut Fig Tart", "Serves 6", "2 cups walnuts", "12 figs, halved", "1/2 cup honey",
        "Toast the walnuts until they smell good, then leave them to cool completely.",
        "Press the pastry into a tin, fill it with the figs and honey, and bake for forty minutes."]
SOUP = ["Lemon Barley Soup", "Serves 4", "1 cup pearl barley", "2 lemons", "6 cups stock",
        "Simmer the barley in the stock until it is tender, which takes about half an hour.",
        "Squeeze in the lemons, taste for salt, and serve at once with plenty of black pepper."]


@pytest.fixture()
def read(tmp_path):
    def go(data, name="upload"):
        path = tmp_path / name
        path.write_bytes(data)
        return D.read_book(path)
    return go


@pytest.fixture()
def refused(read):
    """The message a file is refused with."""
    def go(data):
        with pytest.raises(D.DigitalError) as e:
            read(data)
        return str(e.value)
    return go


def lines(book):
    return [[ln.text for ln in s if ln.text] for s in book.sections]


def pages(book):
    return [s[0].page for s in book.sections]


def p(*items):
    return "".join(f"<p>{t}</p>" for t in items)


# ======================================================== EPUB
def test_epub_is_read_in_spine_order_a_line_per_block(read):
    book = read(epub({"b.xhtml": p(*TART), "a.xhtml": f"<h1>{SOUP[0]}</h1><p>{SOUP[1]}</p><ul>"
                      + "".join(f"<li>{t}</li>" for t in SOUP[2:5]) + f"</ul><div>{SOUP[5]}<br/>{SOUP[6]}</div>"}))
    assert book.kind == "epub"
    assert lines(book) == [TART, SOUP]
    assert all(ln.page is None for s in book.sections for ln in s)
    assert [s[0].start for s in book.sections] == [True, True]


def test_epub_text_is_cleaned(read):
    body = ("<style>p { color: red }</style><script>var x = 1;</script>"
            "<p>  Cho\u00adco\u00adlate\n  <b>cake</b> \u202e&amp; cre\u0300me &#8211; \ufb01g </p>"
            "<table><tr><td>2 cups</td><td>flour</td></tr><tr><td>1<sup>1</sup>/<sub>2</sub> tsp</td><td>salt</td></tr></table>"
            "<pre>one\ntwo</pre>")
    book = read(epub({"a.xhtml": body + p(*TART)}))
    assert lines(book)[0][:5] == ["Chocolate cake & crème – fig", "2 cups flour", "1 1/2 tsp salt", "one", "two"]


def test_epub_pages_from_markers_in_the_text(read):
    body = ('<span epub:type="pagebreak" title="41"/>' + p(*TART)
            + '<div role="doc-pagebreak" aria-label=" Page 42. ">42</div>' + p("Lemon")
            + '<p>Barley <span epub:type="pagebreak" id="x">43</span>soup</p>' + p("Stock"))
    book = read(epub({"a.xhtml": body, "b.xhtml": p("Next document")}))
    found = [(ln.text, ln.page) for s in book.sections for ln in s]
    # a paragraph is on the page it starts on, a marker's own number isn't text, and a document starts where the last ended
    assert found == [(t, "41") for t in TART] + [("Lemon", "42"), ("Barley soup", "42"), ("Stock", "43"), ("Next document", "43")]


@pytest.mark.parametrize("how", ["nav", "ncx"])
def test_epub_pages_from_a_page_list(read, how):
    where = [("xii", "a.xhtml"), ("13", "a.xhtml#p13"), ("14", "b.xhtml#p14")]
    nav = '<nav epub:type="toc"><a href="a.xhtml">99</a></nav><nav epub:type="page-list"><ol>' + "".join(
        f'<li><a href="{h}">{n}</a></li>' for n, h in where) + "</ol></nav>"
    ncx = "<navMap><navPoint><navLabel><text>99</text></navLabel><content src='a.xhtml'/></navPoint></navMap><pageList>" + "".join(
        f'<pageTarget><navLabel><text>{n}</text></navLabel><content src="{h}"/></pageTarget>' for n, h in where) + "</pageList>"
    book = read(epub({"a.xhtml": p(*TART) + '<p id="p13">Fig</p>', "b.xhtml": '<p>Date</p><a id="p14"></a><p>Plum</p>'},
                     **{how: nav if how == "nav" else ncx}))
    found = [(ln.text, ln.page) for s in book.sections for ln in s][-4:]
    assert found == [(TART[-1], "xii"), ("Fig", "13"), ("Date", "13"), ("Plum", "14")]
    assert len(book.sections) == 2  # the contents list itself isn't read


# ---- refusals
def test_epub_with_drm_is_refused(refused):
    docs = {"a.xhtml": p(*TART)}
    assert refused(epub(docs, extra={"META-INF/encryption.xml": encryption("OEBPS/a.xhtml")})) == D.PROTECTED
    assert "protected" in D.PROTECTED and "photo reader" in D.PROTECTED
    # a document the package calls content, whatever its name
    strange = {"a.txt": p(*TART)}
    assert refused(epub(strange, extra={"META-INF/encryption.xml": encryption("OEBPS/a.txt")})) == D.PROTECTED


def test_epub_with_scrambled_fonts_is_not_drm(read):
    book = read(epub({"a.xhtml": p(*TART)}, extra={"META-INF/encryption.xml": encryption("OEBPS/fonts/a.otf")}))
    assert lines(book) == [TART]


def test_epub_with_a_zip_password_is_refused(refused):
    data = bytearray(epub({"a.xhtml": p(*TART)}))
    at = -1
    while (at := data.find(b"PK\1\2", at + 1)) >= 0:
        data[at + 8] |= 1
    assert refused(bytes(data)) == D.PROTECTED


@pytest.mark.parametrize("name", ["../evil.xhtml", "/etc/evil", "OEBPS/../../evil", "..\\evil", "C:/evil"])
def test_epub_member_outside_the_archive_is_refused(refused, name):
    assert refused(epub({"a.xhtml": p(*TART)}, extra={name: "x"})) == D.UNSAFE


@pytest.mark.parametrize("href", ["../../evil.xhtml", "/etc/passwd", "%2e%2e/%2e%2e/evil.xhtml"])
def test_epub_link_outside_the_archive_is_refused(refused, href):
    assert refused(epub({"a.xhtml": p(*TART)}, hrefs={"a.xhtml": href})) == D.UNSAFE


def test_epub_with_too_many_files_is_refused(refused, monkeypatch):
    monkeypatch.setattr(D, "MAX_MEMBERS", 3)
    assert refused(epub({"a.xhtml": p(*TART)})) == D.TOO_BIG


def test_epub_with_an_enormous_directory_is_refused_before_it_is_loaded(refused, monkeypatch):
    data = epub({"a.xhtml": p(*TART)})
    monkeypatch.setattr(D, "MAX_DIRECTORY", 100)
    monkeypatch.setattr(D.zipfile, "ZipFile", lambda *a: pytest.fail("loaded"))
    assert refused(data) == D.TOO_BIG


def test_epub_that_says_it_unpacks_to_too_much_is_refused(refused, monkeypatch):
    monkeypatch.setattr(D, "MAX_UNPACKED", 5000)
    assert refused(epub({"a.xhtml": p(*TART)}, extra={"OEBPS/a.jpg": bytes(6000)})) == D.TOO_BIG


def test_epub_unpacked_bytes_are_counted_not_believed(refused, monkeypatch):
    """The check on what the header states is out of the way here: the count while reading has to stop these."""
    monkeypatch.setattr(D, "MAX_UNPACKED", 10 ** 12)
    bomb = epub({"a.xhtml": " " * (D.MAX_MEMBER + 1)})
    assert len(bomb) < 100_000
    assert refused(bomb) == D.TOO_BIG
    monkeypatch.setattr(D, "MAX_READ", 3000)  # several files, each within the limit for one
    assert refused(epub({f"{i}.xhtml": p(*TART) for i in range(10)})) == D.TOO_BIG


def test_epub_that_lies_about_a_size_is_refused(refused):
    data = bytearray(epub({"a.xhtml": p(*TART) * 50}))
    at = data.rfind(b"OEBPS/a.xhtml") - 46  # its entry in the zip's directory
    assert data[at:at + 4] == b"PK\1\2"
    data[at + 24:at + 28] = (100).to_bytes(4, "little")
    assert refused(bytes(data)) == D.BAD_EPUB


def test_epub_entity_expansion_is_refused(refused):
    bomb = ('<!DOCTYPE c [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;">]>'
            '<container><rootfile full-path="&b;"/></container>')
    assert refused(epub({"a.xhtml": p(*TART)}, extra={"META-INF/container.xml": bomb})) == D.BAD_EPUB


@pytest.mark.parametrize("extra", [{"META-INF/container.xml": "<container/>"}, {"META-INF/container.xml": "<broken"},
                                   {"OEBPS/book.opf": "<package/>"}])
def test_epub_that_is_damaged_is_refused(refused, extra):
    assert refused(epub({"a.xhtml": p(*TART)}, extra=extra)) == D.BAD_EPUB


def test_epub_missing_a_document_is_refused_rather_than_read_with_a_hole(refused):
    assert refused(epub({"a.xhtml": p(*TART), "b.xhtml": ""}, hrefs={"b.xhtml": "gone.xhtml"})) == D.BAD_EPUB


def test_epub_cut_short_is_refused(refused):
    data = epub({"a.xhtml": p(*TART)})
    assert refused(data[:len(data) // 2]) == D.BAD_EPUB
    assert refused(data[:-30]) == D.BAD_EPUB


def test_epub_of_pictures_is_refused(refused):
    assert refused(epub({"a.xhtml": '<img src="1.jpg"/>', "b.xhtml": "<p>2</p>"})) == D.NO_TEXT


def test_damaged_epubs_never_fail_any_other_way(tmp_path):
    """Random damage is either read or refused with a message: no other exception reaches the caller."""
    good = epub({"a.xhtml": p(*TART), "b.xhtml": p(*SOUP)}, nav="<nav epub:type='page-list'><a href='a.xhtml'>1</a></nav>")
    rnd, path = random.Random(44), tmp_path / "f"
    for _ in range(300):
        data = bytearray(good)
        for _ in range(rnd.randint(1, 8)):
            data[rnd.randrange(4, len(data))] = rnd.randrange(256)
        path.write_bytes(data)
        try:
            D.read_book(path)
        except D.DigitalError:
            pass


# ======================================================== PDF
def test_pdf_is_read_a_section_per_page(read):
    book = read(pdf([TART, SOUP]))
    assert book.kind == "pdf"
    assert lines(book) == [TART, SOUP]
    assert pages(book) == [None, None]


def test_pdf_columns_are_read_one_after_the_other(read):
    """Ingredients beside the method, drawn across the page line by line: the layout that comes out shuffled
    together unless the reader works out the columns."""
    left = ["2 cups walnuts", "12 figs, halved", "1/2 cup honey", "1 sheet pastry", "2 lemons", "1 pinch salt", "3 eggs"]
    right = ["Toast the walnuts until they smell good.", "Press the pastry into a shallow tin.", "Fill it with the figs and honey.",
             "Bake for forty minutes, until brown.", "Grate over the lemon zest and salt.", "Cool it on a wire rack.", "Serve."]
    page = [(72, 740, "Walnut Fig Tart")]
    for i, (a, b) in enumerate(zip(left, right)):
        page += [(72, 700 - 14 * i, a), (300, 700 - 14 * i, b)]
    assert lines(read(pdf([page]))) == [["Walnut Fig Tart", *left, *right]]


def test_pdf_page_labels(read):
    # two roman pages, then 101 up, then a page with a prefix
    labels = "<< /Nums [0 << /S /r >> 2 << /S /D /St 101 >> 4 << /P (A-) /S /D >>] >>"
    assert pages(read(pdf([TART, SOUP, TART, SOUP, TART], labels))) == ["i", "ii", "101", "102", "A-1"]


def test_pdf_page_label_wins_over_the_printed_number(read):
    data = [[*TART, str(n)] for n in (50, 51, 52, 53)]
    assert pages(read(pdf(data, "<< /Nums [0 << /S /D /St 7 >>] >>"))) == ["7", "8", "9", "10"]
    # a range with no label (just a blank one) leaves the printed number
    assert pages(read(pdf(data, "<< /Nums [0 << >> 2 << /S /D >>] >>"))) == ["50", "51", "1", "2"]


def test_pdf_page_labels_in_a_compressed_object_stream(tmp_path):
    inner = [(1, b"<< /Type /Catalog /PageLabels 7 0 R >>"), (7, b"<< /Kids [8 0 R] >>"),
             (8, b"<< /Limits [0 1] /Nums [0 9 0 R 1 << /S /A /P <FEFF0042002D> >>] >>"), (9, b"<< /S /R /St 4 >>")]
    head, body = b"", b""
    for number, obj in inner:
        head += b"%d %d " % (number, len(body))
        body += obj + b"\n"
    packed = zlib.compress(head + body)
    path = tmp_path / "f.pdf"
    path.write_bytes(b"%%PDF-1.5\n1 0 obj << /Type /Catalog >> endobj\n5 0 obj << /Type /ObjStm /N 4 /First %d /Filter /FlateDecode "
                     b"/Length %d >>\nstream\n%s\nendstream endobj\ntrailer << /Root 1 0 R >>" % (len(head), len(packed), packed))
    assert D._pdf_labels(path, 3) == ["IV", "B-A", "B-B"]


def object_stream(tmp_path, numbers):
    """A PDF whose one object stream lists `numbers`, every one of them the same 300 KB."""
    head = b" ".join(b"%d 0" % n for n in numbers) + b"\n"
    packed = zlib.compress(head + b"<< /S /D >>".ljust(300_000))
    path = tmp_path / "many.pdf"
    path.write_bytes(b"%%PDF-1.5\n5 0 obj << /Type /ObjStm /N %d /First %d /Filter /FlateDecode /Length %d >>\nstream\n"
                     b"%s\nendstream endobj\ntrailer << /Root 1 0 R >>" % (len(numbers), len(head), len(packed), packed))
    return path


def test_a_small_pdf_cannot_fill_the_memory_with_objects(tmp_path, monkeypatch):
    tracemalloc.start()
    try:
        D._pdf_labels(object_stream(tmp_path, range(10, 2010)), 1)  # copied one by one, 500 MB
        assert tracemalloc.get_traced_memory()[1] < 30_000_000
    finally:
        tracemalloc.stop()
    monkeypatch.setattr(D, "MAX_OBJECTS", 100)
    with open(object_stream(tmp_path, range(10, 2010)), "rb") as f, \
            mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm, pytest.raises(OverflowError):
        D._PdfObjects(mm)


@pytest.mark.parametrize("labels", ["<< /Nums [0 << /S /D >> >>", "<< /Kids [1 0 R] >>", "99 0 R", "(x", "[" * 100,
                                    "<< /Nums [0 << /S /D /St (x) >>] >>"])
def test_pdf_page_labels_that_make_no_sense_are_no_labels(tmp_path, labels):
    path = tmp_path / "f.pdf"
    path.write_bytes(pdf([TART, SOUP], labels))
    assert D._pdf_labels(path, 2) == [None, None]


@pytest.mark.parametrize("folio", [lambda n: [str(n)], lambda n: [f"{n} Tarts"], lambda n: [f"Soups and stews {n}"], lambda n: [f"- {n} -"]])
def test_pdf_printed_page_numbers(read, folio):
    book = read(pdf([[*TART, *folio(n)] for n in range(50, 56)]))
    assert pages(book) == ["50", "51", "52", "53", "54", "55"]


def test_pdf_page_without_a_number_between_two_that_agree_gets_one():
    def page(n):
        return ["Fig Tart", "Toast the walnuts", "Serve"] + ([str(n)] if n else [])
    assert D._printed_numbers([page(n) for n in (0, 0, 8, 9, 0, 0, 12, 0)]) == [None, None, "8", "9", "10", "11", "12", None]


def test_pdf_numbers_that_do_not_count_up_are_not_page_numbers(read):
    assert pages(read(pdf([[f"{n} cups flour", *TART, f"Serves {m}"] for n, m in ((2, 4), (3, 6), (1, 4), (2, 6), (7, 4))]))) == [None] * 5


# ---- refusals
@pytest.mark.parametrize("lock", ["open", "password"])
def test_pdf_that_is_encrypted_is_refused(refused, lock):
    assert refused(pdf([TART], lock=lock)) == D.PROTECTED


def test_pdf_title_cannot_hide_that_it_is_encrypted(refused, read):
    # (the other way round, an innocent file isn't refused for its title)
    assert read(pdf([TART], info=r"/Title (x\nEncrypted: yes)")).kind == "pdf"
    assert refused(pdf([TART], info=r"/Title (x\nEncrypted: no)", lock="open")) == D.PROTECTED


@pytest.mark.parametrize("scan", [[[], [], []], [["Property of Sam"]] * 30, [TART] + [[]] * 30])
def test_pdf_with_almost_no_text_is_refused(refused, scan):
    assert refused(pdf(scan)) == D.NO_TEXT
    assert "photo reader" in D.NO_TEXT


def test_pdf_with_many_photo_pages_is_read(read):
    assert lines(read(pdf([TART, [], [], [], SOUP, []]))) == [TART, SOUP]


def test_pdf_with_too_many_pages_is_refused(refused, monkeypatch):
    monkeypatch.setattr(D, "MAX_PAGES", 2)
    assert refused(pdf([TART] * 3)) == D.TOO_BIG


def test_pdf_with_too_much_text_is_refused(refused, monkeypatch):
    monkeypatch.setattr(D, "MAX_PDF_TEXT", 100)
    assert refused(pdf([TART])) == D.TOO_BIG


def test_pdf_that_is_damaged_is_refused(refused):
    assert refused(b"%PDF-1.4\nnothing here\n") == D.BAD_PDF


def test_no_poppler_is_a_message(refused, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    assert refused(pdf([TART])) == D.NO_TOOL


def test_pdf_tools_get_an_argument_list_and_none_of_our_environment(read, monkeypatch):
    real, calls = subprocess.Popen, []

    def popen(argv, **kw):
        calls.append((argv, kw))
        return real(argv, **kw)
    monkeypatch.setattr(D.subprocess, "Popen", popen)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up")
    read(pdf([TART]), "-opw $(touch x); y.pdf")  # a name that would be an option, or a command
    assert [argv[0] for argv, _ in calls] == ["pdfinfo", "pdftotext"]
    for argv, kw in calls:
        assert isinstance(argv, list) and not kw.get("shell") and set(kw["env"]) == {"PATH", "LC_ALL"}
        assert any(os.path.isabs(a) and a.endswith("y.pdf") for a in argv)


@pytest.fixture()
def slow_tool(tmp_path, monkeypatch):
    tool = tmp_path / "pdfinfo"
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")

    def write(script):
        tool.write_text("#!/bin/sh\n" + script)
        tool.chmod(0o755)
    return write


def test_pdf_tool_that_hangs_is_stopped(refused, slow_tool, monkeypatch):
    slow_tool("exec sleep 60")
    monkeypatch.setattr(D, "TOOL_SECONDS", 1)
    t = time.monotonic()
    assert "took too long" in refused(pdf([TART]))
    assert time.monotonic() - t < 20


def test_pdf_tool_that_never_stops_printing_is_stopped(refused, slow_tool):
    slow_tool("exec yes")
    assert refused(pdf([TART])) == D.TOO_BIG


# ======================================================== neither
def test_other_files_are_refused(refused):
    assert refused(b"") == D.NOT_A_BOOK
    assert refused(b"Just some text") == D.NOT_A_BOOK
    assert "Kindle" in refused(bytes(60) + b"BOOKMOBI" + bytes(100))


def test_nothing_is_written_to_disk(read, refused, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    read(pdf([TART]))
    read(epub({"a.xhtml": p(*TART)}))
    refused(epub({"a.xhtml": p(*TART)}, extra={"../evil": "x"}))
    assert [f.name for f in tmp_path.iterdir()] == ["upload"]
    assert not (tmp_path.parent / "evil").exists()


# ======================================================== chunks
def recipe(n, size=2500):
    out = [D.Line(f"Invented Dish {n}", str(n), True)]
    while sum(len(ln.text) + 1 for ln in out) < size:
        out.append(D.Line(f"Step {len(out)} of dish {n}: stir it slowly, then wait.", str(n)))
    return tuple(out)


def book_of(count, size=2500):
    return D.Book("pdf", tuple(recipe(n, size) for n in range(1, count + 1)))


def flat(book):
    return [ln for s in book.sections for ln in s]


def test_every_line_is_in_one_chunk_and_the_overlap_is_the_start_of_the_next():
    book = book_of(60)
    out = D.chunks(book)
    assert len(out) > 5
    assert [ln for c in out for ln in c.own] == flat(book)
    for c, following in zip(out, out[1:]):
        after = following.own + following.overlap
        assert c.overlap and c.overlap == after[:len(c.overlap)]
        assert D.OVERLAP_CHARS * 0.9 < sum(len(ln.text) + 1 for ln in c.overlap) <= D.OVERLAP_CHARS
    assert out[-1].overlap == ()
    assert all(sum(len(ln.text) + 1 for ln in c.own + c.overlap) <= D.CHUNK_CHARS + D.OVERLAP_CHARS for c in out)


def test_a_recipe_split_by_a_cut_is_whole_in_one_chunk():
    """One document with no pages or gaps to cut at, so the cuts fall inside recipes."""
    book = D.Book("epub", (tuple(ln._replace(start=False) for n in range(1, 41) for ln in recipe(n, 4100)),))
    out = D.chunks(book)
    split = 0
    for n in range(1, 41):
        whole = recipe(n, 4100)
        texts = [ln.text for ln in whole]
        holding = [c for c in out if texts[0] in [ln.text for ln in c.own]]
        assert len(holding) == 1
        body = [ln.text for ln in holding[0].own + holding[0].overlap]
        at = body.index(texts[0])
        assert body[at:at + len(texts)] == texts
        split += texts[-1] not in [ln.text for ln in holding[0].own]
    assert split > 3  # it did test recipes that a cut goes through


def test_chunks_are_cut_at_a_page_else_at_a_gap():
    for c in D.chunks(book_of(60)):
        assert c.own[0].start
    one = []
    for n in range(1, 41):
        one += [D.Line(""), *(ln._replace(start=False) for ln in recipe(n, 1700))]
    for c in D.chunks(D.Book("epub", (tuple(one),)))[1:]:
        assert c.own[0].text.startswith("Invented Dish")


def test_a_recipe_that_starts_in_the_overlap_belongs_to_the_next_chunk():
    out = D.chunks(book_of(60))
    owners = {n: [i for i, c in enumerate(out) if f"[page {n}]" in c.text and not c.starts_in_overlap(f"INVENTED dish {n}")]
              for n in range(1, 61)}
    assert all(len(v) == 1 for v in owners.values())
    assert sum(c.starts_in_overlap(f"Invented Dish {n}") for c in out for n in range(1, 61)) >= len(out) - 1


def test_starts_in_overlap_only_when_sure():
    own = (D.Line("Serve with Tomato Jam (page 90)."), D.Line("Plum Cake"), D.Line("Two plums"))
    c = D.Chunk(own, (D.Line("Tomato"), D.Line("Jam"), D.Line("Plum Cake"), D.Line("Crème Figues")))
    assert c.starts_in_overlap("Tomato Jam")       # wraps over two lines; the mention before isn't a heading
    assert c.starts_in_overlap("CREME FIGUES")
    assert not c.starts_in_overlap("Plum Cake")    # a heading in both: it is read here, and its twin dropped later
    assert not c.starts_in_overlap("Pear Cake")
    assert not c.starts_in_overlap("") and not c.starts_in_overlap("!!!")


def test_chunk_text_marks_the_pages_and_the_overlap():
    c = D.Chunk((D.Line("a"), D.Line("b", "12"), D.Line("", "12"), D.Line("c", "13")), (D.Line("d", "13"), D.Line("e", "14")))
    assert c.text == f"a\n[page 12]\nb\n\n[page 13]\nc\n{D.OVERLAP_MARK}\nd\n[page 14]\ne"
    assert c.pages == ("12", "13")
    assert D.Chunk((D.Line("a"),)).text == "a"
    assert D.Chunk((D.Line("a"),)).pages == (None, None)


def test_halves():
    whole = D.chunks(book_of(60))[0]
    a, b = whole.halves()
    assert a.own + b.own == whole.own and b.overlap == whole.overlap
    assert a.overlap and (b.own + b.overlap)[:len(a.overlap)] == a.overlap
    assert abs(len(a.own) - len(b.own)) < len(whole.own) / 3
    short = D.Chunk((D.Line("one line"),))
    assert short.halves() == [short]


def test_short_books_and_short_ends_make_no_tiny_chunk():
    assert D.chunks(D.Book("pdf", ())) == []
    assert len(D.chunks(book_of(1))) == 1
    out = D.chunks(book_of(9))  # 22,500 characters: what is left after one chunk is no longer than the overlap
    assert len(out) == 1 and out[0].overlap == ()


def test_a_line_longer_than_a_chunk_is_split(read):
    book = read(epub({"a.xhtml": "<p>" + "walnut " * 10_000 + "</p>" + "<p>" + "x" * 5000 + "</p>"}))
    assert max(len(ln.text) for ln in flat(book)) <= D.LINE_CHARS
    assert " ".join(ln.text for ln in flat(book)).split()[:10_000] == ["walnut"] * 10_000
    assert "".join(ln.text for ln in flat(book))[-5000:] == "x" * 5000
    assert len(D.chunks(book)) > 2


@pytest.mark.parametrize("make", [lambda: pdf([[f"Dish {n}", *TART * 6] for n in range(60)]),
                                  lambda: epub({f"{n}.xhtml": p(f"Dish {n}", *TART * 6) for n in range(60)})])
def test_the_same_file_always_gives_the_same_chunks(read, make):
    data = make()
    first, second = D.chunks(read(data, "a")), D.chunks(read(data, "b.bin"))
    assert len(first) > 2
    assert [dataclasses.astuple(c) for c in first] == [dataclasses.astuple(c) for c in second]
    assert [c.text for c in first] == [c.text for c in second]


def test_member_reading_stops_at_the_limit_for_the_whole_book(tmp_path):
    """The budget goes down with every file read, so many small files can't add up to more than it."""
    path = tmp_path / "f.epub"
    path.write_bytes(epub({"a.xhtml": p(*TART)}))
    with zipfile.ZipFile(path) as z:
        e = D._Epub(z)
        before = e.left
        assert before - len(e.read("OEBPS/a.xhtml")) == e.left
