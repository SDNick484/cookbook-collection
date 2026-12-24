"""Browser checks for Favorites and Highly rated (static/app.js): the ♥ on a book page's recipe row saves and shows on
More → Favorites, a highly rated dish can be made a favorite from Highly rated, and the recipe editor's Favorite
checkbox saves. Skipped when Playwright or Chromium isn't installed."""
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

sync_api = pytest.importorskip("playwright.sync_api")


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
    """A cookbook with three recipes: one to heart by hand, one rated 9 (highly rated), one rated 5."""
    con = A.connect()
    bid = con.execute("INSERT INTO books(title) VALUES ('Heart Test Kitchen')").lastrowid
    ids = {}
    for name, page, rating in (("Weeknight Dal", "12", None), ("Cassoulet", "200", 9), ("Plain Rice", "3", 5)):
        ids[name] = con.execute("INSERT INTO recipes(book_id, name, page, rating) VALUES (?,?,?,?)",
                                (bid, name, page, rating)).lastrowid
    con.commit()
    con.close()
    yield bid, ids
    con = A.connect()
    con.execute("DELETE FROM books WHERE id=?", (bid,))
    con.commit()
    con.close()


def favorite(rid):
    con = A.connect()
    try:
        return con.execute("SELECT favorite FROM recipes WHERE id=?", (rid,)).fetchone()[0]
    finally:
        con.close()


def test_heart_on_the_book_page_fills_favorites(server, page, book):
    bid, ids = book
    page.goto(f"{server}/admin#/book/{bid}")
    row = page.locator(f'#rl li[data-id="{ids["Weeknight Dal"]}"]')
    heart = row.locator("button.fav")
    assert heart.get_attribute("aria-pressed") == "false" and not heart.is_visible()   # a phone: it is in the row's menu
    row.locator("button.more").click()
    row.locator('.menu [data-flag="fav"]').click()
    row.locator("button.fav.on").wait_for()                          # the page's CSP refuses wait_for_function strings
    assert heart.get_attribute("aria-pressed") == "true" and favorite(ids["Weeknight Dal"]) == 1
    assert row.locator("button.want").get_attribute("aria-pressed") == "false"          # the star is its own flag
    assert row.locator('.menu [data-flag="fav"]').get_attribute("aria-pressed") == "true"   # the menu agrees

    page.goto(f"{server}/admin#/favorites")
    page.get_by_role("heading", name="Favorites").wait_for()           # a hash change renders after goto returns
    page.locator("#best li").first.wait_for()
    assert [t.strip() for t in page.locator("#best li .rn a").all_inner_texts()] == ["Weeknight Dal"]
    assert "Cassoulet" not in page.inner_text("#view")                # rated 9, but nobody hearted it

    page.goto(f"{server}/admin#/rated")
    page.get_by_role("heading", name="Highly rated").wait_for()           # a hash change renders after goto returns
    page.locator("#best li").first.wait_for()
    rated = page.inner_text("#best")
    assert "Cassoulet" in rated and "9/10" in rated and "Plain Rice" not in rated and "Weeknight Dal" not in rated
    page.locator("#best li", has_text="Cassoulet").locator("button.fav").click()
    page.locator("#best li", has_text="Cassoulet").locator("button.fav.on").wait_for()
    assert favorite(ids["Cassoulet"]) == 1

    page.goto(f"{server}/admin#/favorites")
    page.get_by_role("heading", name="Favorites").wait_for()
    page.locator("#best li", has_text="Cassoulet").wait_for()
    names = [t.strip() for t in page.locator("#best li .rn a").all_inner_texts()]
    assert names == ["Cassoulet", "Weeknight Dal"]                    # rated first, the unrated favorite last
    page.locator("#best li", has_text="Cassoulet").locator(".rn a").click()
    page.wait_for_url(f"**#/book/{bid}?recipe={ids['Cassoulet']}")
    page.locator(f'#rl li.hl[data-id="{ids["Cassoulet"]}"]').wait_for()


def test_editor_checkbox_saves_the_heart(server, page, book):
    bid, ids = book
    page.goto(f"{server}/admin#/book/{bid}")
    page.locator(f'#rl li[data-id="{ids["Plain Rice"]}"] button.more').click()
    page.locator(f'#rl li[data-id="{ids["Plain Rice"]}"] button.edit').click()
    box = page.locator('dialog input[name="favorite"]')
    assert not box.is_checked()
    box.check()
    page.locator("dialog button.primary", has_text="Save").click()
    page.locator(f'#rl li[data-id="{ids["Plain Rice"]}"] button.fav.on').wait_for()
    assert favorite(ids["Plain Rice"]) == 1


def test_empty_lists_say_what_to_do(server, page):
    con = A.connect()
    con.execute("UPDATE recipes SET favorite=0")
    con.commit()
    con.close()
    page.goto(f"{server}/admin#/favorites")
    page.locator(".empty", has_text="Tap ♡").wait_for()
    page.goto(f"{server}/admin#/more")
    page.locator("a.btn", has_text="Highly rated").click()
    page.get_by_role("heading", name="Highly rated").wait_for()
