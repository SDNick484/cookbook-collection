"""Browser checks for filling a recipe in an ordinary book from pasted text (static/app.js): from a recipe with no
details, from a recipe that has some (saving replaces them, and the page says so), and from the book itself (a new
recipe). Pasted text with Ingredients and Method headings is read on the server without the model, so no model is
called. Skipped when Playwright or Chromium isn't installed."""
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

TEXT = """Plum Crumble
Serves 4

Ingredients
500 g plums, halved
100 g flour
50 g butter

Method
Put the plums in a dish.
Rub the butter into the flour and scatter it over.
"""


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
    bid = con.execute("INSERT INTO books(title, status) VALUES ('Capture Browser Cookbook', 'owned')").lastrowid
    rid = con.execute("INSERT INTO recipes(book_id, name, heading, page, page_sort) "
                      "VALUES (?, 'Browser Fruit Dish', 'Fruit', '31', 31)", (bid,)).lastrowid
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


def rows(sql, *args):
    con = A.connect()
    try:
        return [tuple(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()


def read_text(page):
    page.click("#cap-text")
    page.fill("#cap-txt", TEXT)
    page.click("#cap-go")
    page.locator("#cap-note").wait_for()


def test_a_recipe_page_with_no_details_offers_the_reader_and_saves_only_the_details(server, page, recipe):
    page.goto(f"{server}/admin#/recipe/{recipe['uid']}")
    page.locator("#rcap").click()
    page.locator("#capture").wait_for()
    assert "Browser Fruit Dish" in page.inner_text("#cap-into") and page.locator("#cap-replace").count() == 0
    read_text(page)
    assert "stays “Browser Fruit Dish”" in page.inner_text("#cap-name") and "Plum Crumble" in page.inner_text("#cap-name")
    assert page.locator("#cap-attach").count() == 0  # nothing of someone else's book is kept
    assert page.locator("#ing-rows .erow input[data-k=item]").first.input_value() == "plums"
    page.click("#rsave")
    page.locator("#ings", has_text="plums").wait_for()
    assert rows("SELECT name, heading, page FROM recipes WHERE id=?", recipe["id"]) == [("Browser Fruit Dish", "Fruit", "31")]
    assert rows("SELECT item FROM recipe_ingredient_lines WHERE recipe_id=? ORDER BY position", recipe["id"]) == \
        [("plums",), ("flour",), ("butter",)]
    assert rows("SELECT count(*) FROM recipes WHERE name='Plum Crumble'") == [(0,)]


def test_a_recipe_that_has_details_says_that_saving_replaces_them(server, page, recipe):
    c = A.app.test_client()
    assert c.put(f"/admin/api/recipes/{recipe['id']}/details", json={"ingredients": [{"item": "old thing"}]}).status_code == 200
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.accept()))
    page.goto(f"{server}/admin#/recipe/{recipe['uid']}/edit")
    page.locator("#capture").wait_for()
    assert "already has ingredients and steps" in page.inner_text("#cap-replace")
    read_text(page)
    assert "replaces them" in page.inner_text("#cap-replace")
    page.click("#rsave")
    page.locator("#ings", has_text="plums").wait_for()
    assert len(asked) == 1 and "already has ingredients" in asked[0]
    assert rows("SELECT item FROM recipe_ingredient_lines WHERE recipe_id=? ORDER BY position", recipe["id"])[0] == ("plums",)


def test_the_book_page_starts_a_new_recipe_from_text(server, page, recipe):
    page.goto(f"{server}/admin#/book/{recipe['book']}")
    page.locator("#bmore").click()
    page.locator("#addcap").click()
    page.locator("#capture").wait_for()
    assert "new recipe in" in page.inner_text("#cap-into")
    read_text(page)
    assert page.locator("#rf-edit input[name=name]").input_value() == "Plum Crumble"
    page.fill("#rf-edit input[name=heading]", "Puddings")
    page.fill("#rf-edit input[name=page]", "140")
    page.click("#rsave")
    page.locator("#ings", has_text="plums").wait_for()
    assert rows("SELECT book_id, name, heading, page FROM recipes WHERE name='Plum Crumble'") == \
        [(recipe["book"], "Plum Crumble", "Puddings", "140")]


def test_a_recipe_deleted_meanwhile_keeps_the_form_and_says_why(server, page, recipe):
    page.goto(f"{server}/admin#/recipe/{recipe['uid']}/edit")
    page.locator("#capture").wait_for()
    read_text(page)
    assert A.app.test_client().delete(f"/admin/api/recipes/{recipe['id']}").status_code == 200
    page.click("#rsave")
    page.locator("#toast.show", has_text="was deleted").wait_for()
    assert page.locator("#ing-rows .erow input[data-k=item]").first.input_value() == "plums"  # still in the form
