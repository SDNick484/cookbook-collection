"""Browser checks for adding a digital copy to a book (static/app.js): choosing a file, the sending and reading
progress, the result counts, the recipe list refreshing without losing what is typed, a recipe opened with its
ingredients, and the refusals and failures in the server's words. The model is never called: digital.call_claude is
patched, and the file is built by tests/digital_files.py. Skipped when Playwright or Chromium isn't installed."""
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as A  # noqa: E402
import digital as D  # noqa: E402
import scan as SC  # noqa: E402
from digital_files import pdf  # noqa: E402

sync_api = pytest.importorskip("playwright.sync_api")

TITLES = ("Plum Jam", "Fig Jam", "Rye Crackers", "Oat Bread")
FILLER = "Stir the pot slowly until it is done, and taste it now and then."


def book_file(tmp_path, name="supper-notes.pdf"):
    """A PDF of four pages, one invented recipe title on each, that reads as four parts."""
    path = tmp_path / name
    path.write_bytes(pdf([[t] + [FILLER] * 3 for t in TITLES], labels="<< /Nums [0 << /S /D /St 10 >>] >>"))
    return path


def transcriber(text):
    """The model: it finds the titles that stand on a line of their own and writes a recipe for each."""
    page, out = None, []
    for ln in text.splitlines():
        m = re.fullmatch(r"\[page (\w+)\]", ln)
        page = m.group(1) if m else page
        if ln in TITLES:
            out.append(f"=== RECIPE | {page} ===\nTITLE: {ln}\nINGREDIENT: 1 | cup | {ln} essence |\nSTEP: Cook it gently.")
    return ("\n".join(out) or "=== NONE ==="), "end_turn"


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server

    srv = make_server("127.0.0.1", 0, A.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"chromium unavailable: {e}")
        yield b
        b.close()


@pytest.fixture()
def page(browser):
    pg = browser.new_page(viewport={"width": 390, "height": 844})
    pg.set_default_timeout(15000)
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    yield pg
    assert not pg.errors, pg.errors
    pg.close()


@pytest.fixture(autouse=True)
def reader(monkeypatch):
    """The reader switched on, small parts, no pause before a retry, and no model unless a test gives one."""
    monkeypatch.setattr(SC, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(D, "RETRY_PAUSE", 0)
    monkeypatch.setattr(D, "CHUNK_CHARS", 260)
    monkeypatch.setattr(D, "OVERLAP_CHARS", 60)
    monkeypatch.setattr(D, "call_claude", lambda text: pytest.fail("the model was called"))
    sql("DELETE FROM photo_jobs")
    yield
    deadline = time.time() + 20   # a job from this test must be over before the next one clears its rows
    while time.time() < deadline and sql("SELECT count(*) FROM photo_jobs WHERE status='digital' AND error IS NULL "
                                         "AND rows NOT LIKE '%\"counts\"%'")[0][0]:
        time.sleep(0.1)


def sql(q, *args):
    con = A.connect()
    try:
        rows = [tuple(r) for r in con.execute(q, args).fetchall()]
        con.commit()
        return rows
    finally:
        con.close()


@pytest.fixture()
def book():
    """An ordinary cookbook whose index lists one of the file's recipes and twelve others (so it has a filter)."""
    con = A.connect()
    bid = con.execute("INSERT INTO books(title, status) VALUES ('Supper Notes', 'owned')").lastrowid
    names = [("Plum Jam", "10")] + [(f"Index Dish {n}", str(40 + n)) for n in range(12)]
    for name, pg in names:
        con.execute("INSERT INTO recipes(book_id, name, page, page_sort, source) VALUES (?,?,?,?, 'index')",
                    (bid, name, pg, A.page_sort(pg)))
    A.reindex_book(con, bid)
    con.commit()
    con.close()
    yield bid
    con = A.connect()
    con.execute("DELETE FROM recipes WHERE book_id=?", (bid,))
    con.execute("DELETE FROM books WHERE id=?", (bid,))
    con.commit()
    con.close()


def open_book(server, page, bid):
    page.goto(f"{server}/admin#/book/{bid}")
    page.locator("#addcap").wait_for(state="attached")   # in the book's "…" menu


def test_a_file_is_sent_read_with_progress_and_the_recipes_appear_without_losing_the_filter(server, page, book, tmp_path, monkeypatch):
    go, reached = threading.Event(), threading.Event()

    def model(text):
        if "Fig Jam" in text.split(D.OVERLAP_MARK)[0]:
            reached.set()
            assert go.wait(30)
        return transcriber(text)
    monkeypatch.setattr(D, "call_claude", model)
    open_book(server, page, book)
    page.locator("#bmore").click()
    assert "Add digital copy" in page.inner_text("#dig-btn")
    assert page.locator("#dig-btn").is_visible()
    assert page.locator("#dig-btn").evaluate("el => el.previousElementSibling.id") == "addcap"   # beside the recipe link
    page.keyboard.press("Escape")
    assert not page.locator("#dig-btn").is_visible()
    page.locator("#rf").fill("index dish 3")
    page.set_input_files("#dig-file", str(book_file(tmp_path)))
    status = page.locator("#dig-status")
    status.get_by_text("of 4 parts done").wait_for()
    assert reached.wait(20)
    assert page.locator("#dig-btn").is_disabled()
    status.get_by_text("1 of 4 parts done").wait_for()   # the next poll
    go.set()
    page.locator("#dig-status strong", has_text="Done.").wait_for()
    text = status.inner_text()
    assert "Read 4 recipes: 1 matched to the index, 3 added as new." in text
    assert "skipped" not in text and "cut off" not in text   # zeros are left out
    assert "12 recipes in this book still have no ingredients or steps." in text
    # the list was drawn again: three new recipes, the count, the badge row and the button, and the filter kept
    assert page.locator("#rcount").inner_text() == "16"
    assert page.locator("#rf").input_value() == "index dish 3"
    assert page.locator("#rl li:not(.hidden)").count() == 1
    assert "PDF" in page.locator("#digrowv").inner_text()
    assert "Read again" in page.text_content("#dig-btn") and not page.locator("#dig-btn").is_disabled()
    page.locator("#rf").fill("")
    page.locator("#rl li", has_text="Fig Jam").get_by_text("Recipe →").click()
    page.locator("#ings", has_text="Fig Jam essence").wait_for()
    assert sql("SELECT digital FROM books WHERE id=?", book) == [("pdf",)]
    # back on the book page in the same visit: what this page watched is shown again, until it is dismissed
    page.go_back()
    page.locator("#dig-status strong", has_text="Done.").wait_for()
    page.locator("#dig-ok").click()
    page.reload()
    page.locator("#addcap").wait_for(state="attached")   # in the book's "…" menu
    page.wait_for_timeout(300)
    assert "Done." not in page.inner_text("#dig-status")   # an old finished job does not nag after a reload


def test_a_reload_finds_a_reading_that_is_running(server, page, book, tmp_path, monkeypatch):
    go, reached = threading.Event(), threading.Event()

    def model(text):
        reached.set()
        assert go.wait(30)
        return transcriber(text)
    monkeypatch.setattr(D, "call_claude", model)
    open_book(server, page, book)
    page.set_input_files("#dig-file", str(book_file(tmp_path)))
    assert reached.wait(20)
    page.reload()
    page.locator("#dig-status", has_text="of 4 parts done").wait_for()
    assert page.locator("#dig-btn").is_disabled()
    go.set()
    page.locator("#dig-status strong", has_text="Done.").wait_for()
    assert page.locator("#rcount").inner_text() == "16"


def test_a_failed_reading_says_so_and_the_same_file_picks_up_where_it_stopped(server, page, book, tmp_path, monkeypatch):
    sent = []

    def model(text):
        sent.append(text)
        if "Rye Crackers" in text.split(D.OVERLAP_MARK)[0]:
            raise RuntimeError("Claude API error 529: overloaded")
        return transcriber(text)
    monkeypatch.setattr(D, "call_claude", model)
    open_book(server, page, book)
    f = book_file(tmp_path)
    page.set_input_files("#dig-file", str(f))
    status = page.locator("#dig-status")
    status.get_by_text("Nothing was added to the book").wait_for()
    assert "Part 3 of 4" in status.inner_text() and "overloaded" in status.inner_text()
    assert "Choose the same file again" in status.inner_text()
    assert not page.locator("#dig-btn").is_disabled()
    assert page.locator("#rcount").inner_text() == "13"
    # a failure found on load shows once, can be dismissed, and then stays away
    page.reload()
    status.get_by_text("Part 3 of 4").wait_for()
    page.locator("#dig-ok").click()
    page.reload()
    page.locator("#addcap").wait_for(state="attached")   # in the book's "…" menu
    page.wait_for_timeout(300)
    assert "Part 3" not in page.inner_text("#dig-status")
    monkeypatch.setattr(D, "call_claude", transcriber)
    page.set_input_files("#dig-file", str(f))
    page.locator("#dig-status strong", has_text="Done.").wait_for()
    assert "Read 4 recipes" in status.inner_text()
    assert page.locator("#rcount").inner_text() == "16"


def test_the_servers_refusals_are_shown_as_worded(server, page, book, tmp_path, monkeypatch):
    monkeypatch.setattr(SC, "PHOTO_DAILY_LIMIT", 2)
    open_book(server, page, book)
    page.set_input_files("#dig-file", str(book_file(tmp_path)))
    page.locator("#dig-status", has_text="Reading this book takes 4 pages of today's limit of 2").wait_for()
    assert not page.locator("#dig-btn").is_disabled()
    junk = tmp_path / "notes.pdf"
    junk.write_bytes(b"not a pdf at all")
    page.set_input_files("#dig-file", str(junk))
    page.locator("#dig-status", has_text="That isn't a PDF or an EPUB.").wait_for()


def test_a_wrong_or_oversized_file_is_refused_before_anything_is_sent(server, page, book, tmp_path):
    sent = []
    page.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    open_book(server, page, book)
    txt = tmp_path / "recipes.txt"
    txt.write_text("hello")
    page.set_input_files("#dig-file", str(txt))
    page.locator("#dig-status", has_text="That isn't a PDF or an EPUB.").wait_for()
    big = tmp_path / "huge.epub"
    with big.open("wb") as f:
        f.truncate(101 * 1024 * 1024)   # sparse: the browser only needs its size
    page.set_input_files("#dig-file", str(big))
    page.locator("#dig-status", has_text="over 100 MB").wait_for()
    assert not page.locator("#dig-btn").is_disabled()
    assert not [u for u in sent if "/digital" in u]


def test_a_proxys_error_page_is_not_shown_as_a_crash(server, page, book, tmp_path):
    open_book(server, page, book)
    page.route("**/admin/api/books/*/digital", lambda route: route.fulfill(
        status=524, content_type="text/html", body="<html><body>A timeout occurred</body></html>")
        if route.request.method == "POST" else route.continue_())
    page.set_input_files("#dig-file", str(book_file(tmp_path)))
    status = page.locator("#dig-status")
    status.get_by_text("HTTP 524").wait_for()
    assert "Choose the same file again" in status.inner_text() and "timeout occurred" not in status.inner_text()
    assert not page.locator("#dig-btn").is_disabled()


def test_the_control_only_shows_where_the_server_would_accept_it(server, page, book, monkeypatch):
    open_book(server, page, book)
    assert page.locator("#dig-btn").count() == 1
    con = A.connect()
    wanted = con.execute("INSERT INTO books(title, status) VALUES ('Wanted Suppers', 'wanted')").lastrowid
    con.commit()
    con.close()
    try:
        page.goto(f"{server}/admin#/book/{wanted}")
        page.get_by_role("heading", name="Wanted Suppers").wait_for()
        assert page.locator("#dig-btn").count() == 0 and page.locator("#dig-status").count() == 0
        page.goto(f"{server}/admin#/house")
        page.get_by_role("heading", level=1).wait_for()
        assert page.locator("#dig-btn").count() == 0
    finally:
        sql("DELETE FROM books WHERE id=?", wanted)
    monkeypatch.setattr(SC, "ANTHROPIC_API_KEY", "")   # the reader is switched off: /admin/api/features says so
    page.goto(f"{server}/admin#/book/{book}")
    page.reload()
    page.locator("#addcap").wait_for(state="attached")   # in the book's "…" menu
    assert page.locator("#dig-btn").count() == 0
