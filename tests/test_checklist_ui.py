"""Browser checks for the ingredient checklist on the recipe page (static/app.js): ticks survive a reload and a
rescale, Clear forgets them, and ticks that are 12 hours old or that belong to different ingredients are ignored.
Skipped when Playwright or Chromium isn't installed."""
import json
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

DOC = {"name": "Checklist Stew", "servings": "4", "ingredients": [
    {"section": "Base", "quantity": "2", "unit": "tbsp", "item": "olive oil"},
    {"section": "Base", "quantity": "1", "item": "onion", "prep_note": "diced"},
    {"quantity": "500", "unit": "g", "item": "lentils"}],
    "steps": ["Cook everything."]}
HOURS = 3600 * 1000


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
def recipe():
    """A house recipe in a public house book, so an anonymous visitor sees it too."""
    c = A.app.test_client()
    j = c.post("/admin/api/house/recipes", json=DOC).json
    con = A.connect()
    con.execute("UPDATE books SET visibility='public' WHERE kind='house'")
    con.commit()
    con.close()
    return j


@pytest.fixture()
def page(browser):
    pg = browser.new_page(viewport={"width": 390, "height": 844})
    pg.set_default_timeout(8000)
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    yield pg
    assert not pg.errors, pg.errors
    pg.close()


def key(r):
    return "cookbooks.ticks." + r["uid"]


def stored(pg, r):
    raw = pg.evaluate("k => localStorage.getItem(k)", key(r))
    return json.loads(raw) if raw else None


def ticked(pg):
    return pg.evaluate("() => [...document.querySelectorAll('#ings input')].map((x) => x.checked)")


def open_recipe(pg, server, r, root=""):
    pg.goto(f"{server}{root}/#/recipe/{r['uid']}")
    pg.locator("#ings input").first.wait_for()


@pytest.mark.parametrize("root", ["", "/admin"])
def test_tick_reload_clear(page, server, recipe, root):
    open_recipe(page, server, recipe, root)
    assert ticked(page) == [False, False, False] and page.locator("#tickclear").is_hidden()
    page.locator("#ings label", has_text="onion").click()
    page.locator("#ings label", has_text="lentils").click()
    assert ticked(page) == [False, True, True]
    assert page.locator("#ings li.done").count() == 2 and page.locator("#tickclear").is_visible()
    s = stored(page, recipe)
    assert s["i"] == [1, 2] and 0 <= page.evaluate("Date.now()") - s["t"] < 60000
    page.reload()
    page.locator("#ings input").first.wait_for()
    assert ticked(page) == [False, True, True] and page.locator("#tickclear").is_visible()
    # a real checkbox: Space on the focused control unticks it
    page.locator("#ings input").nth(1).focus()
    page.keyboard.press("Space")
    assert ticked(page) == [False, False, True] and stored(page, recipe)["i"] == [2]
    page.locator("#tickclear").click()
    assert ticked(page) == [False, False, False] and page.locator("#tickclear").is_hidden()
    assert stored(page, recipe) is None
    page.reload()
    page.locator("#ings input").first.wait_for()
    assert ticked(page) == [False, False, False]


def test_ticks_survive_a_rescale(page, server, recipe):
    open_recipe(page, server, recipe)
    page.locator("#ings label", has_text="olive oil").click()
    before = stored(page, recipe)
    page.locator('.scale button[data-d="1"]').click()
    page.locator('.scale button[data-d="1"]').click()
    assert "Serves 6" in page.inner_text("#sv")
    assert "3" in page.locator("#ings li").nth(1).inner_text()      # 2 tbsp became 3: the lines were redrawn
    assert ticked(page) == [True, False, False] and page.locator("#ings li.done").count() == 1
    assert stored(page, recipe)["h"] == before["h"] and stored(page, recipe)["i"] == [0]
    page.reload()
    page.locator("#ings input").first.wait_for()
    assert ticked(page) == [True, False, False]


def test_old_ticks_are_ignored_and_removed(page, server, recipe):
    open_recipe(page, server, recipe)
    page.locator("#ings label", has_text="lentils").click()
    s = stored(page, recipe)
    old = dict(s, t=s["t"] - 13 * HOURS)
    page.evaluate("([k, v]) => localStorage.setItem(k, v)", [key(recipe), json.dumps(old)])
    page.reload()
    page.locator("#ings input").first.wait_for()
    assert ticked(page) == [False, False, False] and stored(page, recipe) is None
    # just inside the window still counts
    page.evaluate("([k, v]) => localStorage.setItem(k, v)", [key(recipe), json.dumps(dict(s, t=s["t"] - 11 * HOURS))])
    page.reload()
    page.locator("#ings input").first.wait_for()
    assert ticked(page) == [False, False, True]


def test_ticks_are_dropped_when_the_ingredients_change(page, server, recipe):
    open_recipe(page, server, recipe)
    page.locator("#ings label", has_text="onion").click()
    assert stored(page, recipe)["i"] == [1]
    doc = dict(DOC, ingredients=[*DOC["ingredients"][:2], {"quantity": "500", "unit": "g", "item": "red lentils"}])
    assert A.app.test_client().put(f"/admin/api/house/recipes/{recipe['id']}", json=doc).status_code == 200
    page.reload()
    page.locator("#ings input").first.wait_for()
    assert ticked(page) == [False, False, False] and stored(page, recipe) is None


def test_garbage_in_storage_is_ignored(page, server, recipe):
    open_recipe(page, server, recipe)
    for bad in ("not json", "null", '{"t": 1}', json.dumps({"t": None, "h": "x", "i": [0]})):
        page.evaluate("([k, v]) => localStorage.setItem(k, v)", [key(recipe), bad])
        page.reload()
        page.locator("#ings input").first.wait_for()
        assert ticked(page) == [False, False, False] and stored(page, recipe) is None
    page.evaluate("([k, v]) => localStorage.setItem(k, v)", [key(recipe), json.dumps(
        {"t": page.evaluate("Date.now()"), "h": "3:" + "0", "i": [0, 99, "x"]})])
    page.reload()
    page.locator("#ings input").first.wait_for()
    assert ticked(page) == [False, False, False]


def test_without_storage_ticks_last_until_the_page_is_left(page, server, recipe):
    page.add_init_script("""const boom = () => { throw new DOMException("blocked", "SecurityError"); };
        Object.defineProperty(window, "localStorage", { get: boom });""")
    open_recipe(page, server, recipe)
    page.locator("#ings label", has_text="olive oil").click()
    page.locator('.scale button[data-d="-1"]').click()
    assert ticked(page) == [True, False, False] and page.locator("#tickclear").is_visible()
    page.locator("#tickclear").click()
    assert ticked(page) == [False, False, False]
