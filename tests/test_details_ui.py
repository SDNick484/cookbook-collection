"""Browser checks for editing the ingredients and steps of a recipe in an ordinary book (static/app.js): reaching the
editor from the book page and from the recipe page, saving without touching the recipe's name, heading or page,
clearing, and the anonymous visitor still going back to the book. Skipped when Playwright or Chromium isn't installed."""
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
def recipe():
    """A recipe with no details in an ordinary book: {id, uid, book}."""
    con = A.connect()
    bid = con.execute("INSERT INTO books(title, status) VALUES ('Browser Edit Cookbook', 'owned')").lastrowid
    rid = con.execute("INSERT INTO recipes(book_id, name, heading, page, page_sort) "
                      "VALUES (?, 'Browser Pot Roast', 'Beef', '88', 88)", (bid,)).lastrowid
    A.reindex_book(con, bid)
    con.commit()
    uid = con.execute("SELECT uid FROM recipes WHERE id=?", (rid,)).fetchone()[0]
    con.close()
    yield {"id": rid, "uid": uid, "book": bid}
    con = A.connect()
    con.execute("DELETE FROM recipes WHERE book_id=?", (bid,))
    con.execute("DELETE FROM books WHERE id=?", (bid,))
    con.commit()
    con.close()


def row(sql, *args):
    con = A.connect()
    try:
        return tuple(con.execute(sql, args).fetchone())
    finally:
        con.close()


def test_the_book_pages_edit_dialog_leads_to_the_recipe_page_and_the_editor(server, page, recipe):
    page.goto(f"{server}/admin#/book/{recipe['book']}")
    row = page.locator("#rl li", has_text="Browser Pot Roast")
    row.locator("button.more").click()
    row.locator(".edit").click()
    page.locator("#rdetails", has_text="Add ingredients and steps").click()
    page.locator("#redit").click()
    page.locator("#rname").wait_for()
    assert "Browser Pot Roast" in page.locator("#rname").inner_text()
    page.locator("#rf-edit .btn", has_text="Cancel").click()
    page.locator("#redit").wait_for()


def test_the_recipe_page_of_an_index_entry_reaches_the_editor(server, page, recipe):
    page.goto(f"{server}/admin#/recipe/{recipe['uid']}")
    assert page.locator("#redit").inner_text() == "Add ingredients and steps"
    assert "Beef · p. 88" in page.locator("#rwhere").inner_text()
    assert "Only the index entry" in page.inner_text("#view")
    page.locator("#redit").click()
    page.locator("#rf-edit").wait_for()
    assert page.locator("#rf-edit input[name=name]").count() == 0 and page.locator("#rdel").count() == 0
    assert "edited from the book" in page.locator("#rname").inner_text()
    page.fill("#ing-rows .erow input[data-k=quantity_text]", "2")
    page.fill("#ing-rows .erow input[data-k=unit]", "lb")
    page.fill("#ing-rows .erow input[data-k=item]", "chuck roast")
    page.fill("#step-rows .erow textarea[data-k=text]", "Brown it, then braise.")
    page.fill("#rf-edit input[name=servings]", "6")
    page.click("#rsave")
    page.locator("#ings", has_text="chuck roast").wait_for()
    assert "Brown it, then braise." in page.inner_text(".rsteps") and "Serves 6" in page.inner_text("#sv")
    assert page.locator("#redit").inner_text() == "Edit"
    assert row("SELECT name, heading, page FROM recipes WHERE id=?", recipe["id"]) == ("Browser Pot Roast", "Beef", "88")
    assert row("SELECT count(*) FROM recipe_ingredient_lines WHERE recipe_id=?", recipe["id"]) == (1,)
    # edit it again from the recipe page
    page.locator("#redit").click()
    page.locator("#rf-edit").wait_for()
    assert page.locator("#ing-rows .erow input[data-k=item]").first.input_value() == "chuck roast"
    page.fill("#ing-rows .erow input[data-k=item]", "beef chuck")
    page.click("#rsave")
    page.locator("#ings", has_text="beef chuck").wait_for()


def test_an_anonymous_visitor_is_sent_back_to_the_book(server, page, recipe):
    page.goto(f"{server}/#/recipe/{recipe['uid']}")
    page.wait_for_url(f"**#/book/{recipe['book']}")


def test_clearing_every_ingredient_and_step_removes_the_details(server, page, recipe):
    c = A.app.test_client()
    assert c.put(f"/admin/api/recipes/{recipe['id']}/details",
                 json={"ingredients": [{"item": "salt"}], "steps": ["Season."], "notes": "Keep it simple."}).status_code == 200
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.accept()))
    page.goto(f"{server}/admin#/recipe/{recipe['uid']}/edit")
    page.locator("#rf-edit").wait_for()
    page.locator("#ing-rows .erow [data-a=del]").click()
    page.locator("#step-rows .erow [data-a=del]").click()
    page.click("#rsave")
    page.locator("#view", has_text="Only the index entry").wait_for()
    assert len(asked) == 1 and "index entry" in asked[0]
    assert row("SELECT count(*) FROM recipe_details WHERE recipe_id=?", recipe["id"]) == (0,)
    assert page.locator("#redit").inner_text() == "Add ingredients and steps"
