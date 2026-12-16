"""Browser checks for remembered cookings (static/app.js): wherever a last-cooked date shows, a remembered cooking is
shown as its range ("2–5 yrs ago"), never as the approximate day behind it. Skipped when Playwright or Chromium isn't
installed."""
import os
import sys
import tempfile
import threading
from pathlib import Path

import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as A  # noqa: E402
import remembered  # noqa: E402

sync_api = pytest.importorskip("playwright.sync_api")

RANGE = "2–5 yrs ago"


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
    pg.set_default_timeout(8000)
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    yield pg
    assert not pg.errors, pg.errors
    pg.close()


@pytest.fixture()
def book():
    """A cookbook with one recipe made once long ago, remembered rather than logged: 2-5 years ago, rated 7."""
    con = A.connect()
    bid = con.execute("INSERT INTO books(title) VALUES ('Remembered Test Kitchen')").lastrowid
    rid = con.execute("INSERT INTO recipes(book_id, name, page) VALUES (?,?,?)", (bid, "Old Favorite Stew", "42")).lastrowid
    con.execute("INSERT INTO remembered(recipe_id, bucket, day, rating) VALUES (?,?,?,?)",
                (rid, "2_5_years", remembered.approx_day("2_5_years"), 7))
    con.commit()
    con.close()
    yield bid, rid
    con = A.connect()
    con.execute("DELETE FROM remembered WHERE recipe_id=?", (rid,))
    con.execute("DELETE FROM books WHERE id=?", (bid,))
    con.commit()
    con.close()


def test_book_page_shows_the_range_not_a_date(server, page, book):
    bid, rid = book
    day = remembered.approx_day("2_5_years")
    page.goto(f"{server}/admin#/book/{bid}")
    row = page.locator(f'#rl li[data-id="{rid}"]')
    row.wait_for()
    text = " ".join(row.inner_text().split())
    assert f"made 1× · last {RANGE} · 7/10" in text, text
    view = page.inner_text("#view")
    assert f"last {RANGE}" in view and "Dinner Log" not in view, view
    assert "Cooked from 1×" in view
    assert day not in view


def test_favorites_and_highly_rated_show_the_range(server, page, book):
    bid, rid = book
    con = A.connect()
    con.execute("UPDATE recipes SET favorite=1 WHERE id=?", (rid,))
    con.commit()
    con.close()
    page.goto(f"{server}/admin#/favorites")
    page.get_by_role("heading", name="Favorites").wait_for()
    page.locator("#best li", has_text="Old Favorite Stew").wait_for()
    assert f"last {RANGE}" in page.inner_text("#best")

    con = A.connect()
    con.execute("UPDATE remembered SET rating=9 WHERE recipe_id=?", (rid,))   # its average is what counts
    con.commit()
    con.close()
    page.goto(f"{server}/admin#/rated")
    page.get_by_role("heading", name="Highly rated").wait_for()
    page.locator("#best li", has_text="Old Favorite Stew").wait_for()
    assert f"last {RANGE}" in page.inner_text("#best")


def test_cook_page_shows_the_range(server, page, book):
    page.goto(f"{server}/admin#/cook")
    card = page.locator("a.idea.cook", has_text="Old Favorite Stew")
    card.first.wait_for()
    assert f"last {RANGE}" in card.first.inner_text()


def test_stats_show_the_range(server, page, book):
    page.goto(f"{server}/admin#/stats")
    page.get_by_role("heading", name="Most cooked-from books").wait_for()
    bar = page.locator("a.hb", has_text="Remembered Test Kitchen")
    bar.wait_for()
    assert f"last {RANGE}" in bar.get_attribute("data-tip")     # the bar's tooltip carries the date
    lapsed = page.locator(".panel", has=page.get_by_role("heading", name="Not cooked from in 12 months"))
    assert f"last {RANGE}" in lapsed.inner_text()                # cooked only long ago, so it has gone quiet
