"""Browser checks for error handling in static/app.js mutation handlers.

Each test serves the real app on localhost, makes one API call fail (HTTP 500 or a
slow response), and checks that the user sees a toast with the server's message and
that the control is usable again afterwards. Skipped when Playwright or Chromium
isn't installed.
"""
import io
import json
import os
import re
import tempfile
import threading
from pathlib import Path

import pytest
from PIL import Image

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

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


@pytest.fixture(scope="module")
def book():
    """A fresh book with one recipe, created through the test client."""
    c = A.app.test_client()
    bid = c.post("/admin/api/books", json={"title": "Frontend Error Test Book", "authors": "Tester"}).json["id"]
    c.post(f"/admin/api/books/{bid}/recipes", json={"name": "Test Stew", "page": "3"})
    return bid


def fail(status, message):
    return {"status": status, "body": {"error": message}}


def open_admin(browser, base, hash_, rules):
    """Open /admin/<hash_> with the given {(method, url_glob): response} rules; returns (page, calls)."""
    page = browser.new_page()
    calls = {}
    for key, spec in rules.items():
        method, glob = key

        def handle(route, request, key=key, spec=spec, method=method):
            if request.method != method:
                return route.fallback()  # hand other methods to the next matching handler
            calls[key] = calls.get(key, 0) + 1
            route.fulfill(status=spec["status"], content_type="application/json", body=json.dumps(spec["body"]))

        page.route(glob, handle)
    page.on("dialog", lambda d: d.accept())  # confirm() prompts
    page.goto(f"{base}/admin/{hash_}")
    return page, calls


def toast_text(page):
    return page.locator("#toast.show").inner_text(timeout=5000)


def test_index_commit_error_shows_toast_and_reenables(browser, server, book):
    page, calls = open_admin(browser, server, f"#/book/{book}/index", {
        ("POST", "**/admin/api/books/*/index/parse"): {"status": 200, "body": {"rows": [
            {"heading": "Chicken", "name": "Roast Chicken", "page": "12"}]}},
        ("POST", "**/admin/api/books/*/index/commit"): fail(500, "Index commit exploded"),
    })
    page.locator("#txt").fill("Chicken\nRoast Chicken, 12")
    page.click("#parse")
    page.wait_for_selector("#commit")
    page.click("#commit")
    assert "Index commit exploded" in toast_text(page)
    assert page.locator("#commit").is_enabled()


def test_index_commit_double_click_sends_one_request(browser, server, book):
    page, calls = open_admin(browser, server, f"#/book/{book}/index", {
        ("POST", "**/admin/api/books/*/index/parse"): {"status": 200, "body": {"rows": [
            {"heading": "Beef", "name": "Beef Stew", "page": "7"}]}},
        ("POST", "**/admin/api/books/*/index/commit"): {"status": 200, "body": {"added": 1, "skipped": 0}},
    })
    page.locator("#txt").fill("Beef\nBeef Stew, 7")
    page.click("#parse")
    page.wait_for_selector("#commit")
    page.dblclick("#commit")
    page.wait_for_timeout(800)
    assert calls.get(("POST", "**/admin/api/books/*/index/commit"), 0) == 1


def test_eyb_recipe_import_error_shows_toast_and_reenables(browser, server, book):
    preview = {"status": 200, "body": {"kind": "recipes", "total": 2, "books": [], "groups": [
        {"eyb_title": "Test Book", "author": "A", "count": 2, "with_pages": 2, "new": 2, "match": None, "method": ""}]}}
    page, _ = open_admin(browser, server, "#/eyb", {
        ("POST", "**/admin/api/eyb/preview"): preview,
        ("POST", "**/admin/api/eyb/commit"): fail(500, "EYB commit exploded"),
    })
    page.set_input_files("#eybfile", files=[{"name": "recipes.csv", "mimeType": "text/csv", "buffer": b"a,b\n1,2\n"}])
    page.wait_for_selector("#eybgo")
    page.click("#eybgo")
    assert "EYB commit exploded" in toast_text(page)
    assert page.locator("#eybgo").is_enabled()


def test_covers_fetch_error_shows_toast_and_reenables(browser, server, book):
    page, _ = open_admin(browser, server, "#/eyb", {
        ("GET", "**/admin/api/enrich"): {"status": 200, "body": {"remaining": 3, "results": []}},
        ("POST", "**/admin/api/enrich"): fail(500, "Covers lookup exploded"),
    })
    page.wait_for_selector("#enrich:not([disabled])")
    page.click("#enrich")
    assert "Covers lookup exploded" in toast_text(page)
    assert page.locator("#enrich").is_enabled()


def test_want_to_try_toggle_error_shows_toast(browser, server, book):
    page, _ = open_admin(browser, server, f"#/book/{book}", {
        ("PUT", "**/admin/api/recipes/*"): fail(500, "Star toggle exploded"),
    })
    page.wait_for_selector("#rl li .want")
    page.click("#rl li .want")
    assert "Star toggle exploded" in toast_text(page)


def test_book_delete_error_shows_toast(browser, server, book):
    page, _ = open_admin(browser, server, f"#/book/{book}/edit", {
        ("DELETE", f"**/admin/api/books/{book}"): fail(500, "Book delete exploded"),
    })
    page.wait_for_selector("#delete")
    page.click("#delete")
    assert "Book delete exploded" in toast_text(page)


def test_recipe_delete_error_shows_toast(browser, server, book):
    page, _ = open_admin(browser, server, f"#/book/{book}", {
        ("DELETE", "**/admin/api/recipes/*"): fail(500, "Recipe delete exploded"),
    })
    page.wait_for_selector("#rl li .more")
    page.click("#rl li .more")
    page.click("#rl li .edit")
    page.wait_for_selector("dialog[open] #del")
    page.click("dialog[open] #del")
    assert "Recipe delete exploded" in toast_text(page)


def test_cover_can_be_picked_from_gallery_not_only_camera(browser, server, book):
    """The edit screen must offer a plain file input next to the camera one.

    `capture` on an <input type=file> makes Android open the camera directly with no gallery
    option, so a lone capture input means a cover can only be replaced by taking a new photo.
    """
    uploads = []
    page, _ = open_admin(browser, server, f"#/book/{book}/edit", {})
    page.route("**/admin/api/books/*/cover", lambda route, request: (
        uploads.append(request.method),
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True})),
    ))
    page.wait_for_selector("#cf-snap", state="attached")
    assert page.locator("#cf-snap").get_attribute("capture") == "environment"
    pick = page.locator("#cf-pick")
    assert pick.count() == 1 and pick.get_attribute("capture") is None
    assert pick.get_attribute("accept") == "image/*"
    pick.set_input_files(files=[{"name": "c.jpg", "mimeType": "image/jpeg", "buffer": b"\xff\xd8\xff\xd9"}])
    assert "Cover updated" in toast_text(page)
    assert uploads == ["POST"]


# --- The home page on a phone: the footer must not jump when the books arrive -------------------------------

PHONE = {"width": 390, "height": 844}
SHIFT_JS = """() => {
  window.__shift = 0; window.__shiftEntries = 0;
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) { window.__shift += e.value; window.__shiftEntries += 1; }
  }).observe({ type: "layout-shift", buffered: true });
}"""


def home_page(browser, base, rules, viewport=PHONE):
    """Open the public home page with the given {url_regex: handler} rules; returns (page, held routes)."""
    ctx = browser.new_context(viewport=viewport)
    page = ctx.new_page()
    page.add_init_script("(" + SHIFT_JS + ")()")
    held = []
    for pattern, handler in rules.items():
        page.route(re.compile(pattern), lambda route, request, h=handler: h(route, held))
    page.goto(f"{base}/#/")
    return page, held


def hold(route, held):
    held.append(route)  # answered later, so the loading state stays on screen


def fail_books(route, held):
    route.fulfill(status=500, content_type="application/json", body=json.dumps({"error": "Books exploded"}))


def footer_box(page):
    return page.locator("footer.foot").bounding_box()


def test_home_phone_loading_has_no_layout_shift(browser, server, book):
    page, held = home_page(browser, server, {r".*/api/books\?.*": hold})
    page.wait_for_timeout(1500)  # the books request is held: the loading state is on screen
    assert page.locator("footer.foot").is_hidden(), "footer should wait for the books"
    for route in held:
        route.continue_()
    page.wait_for_selector("#grid .card", timeout=10000)
    page.wait_for_timeout(1000)
    entries = page.evaluate("() => window.__shiftEntries")
    total = page.evaluate("() => window.__shift")
    assert total < 0.1, f"layout shift {total:.3f} over {entries} entries (hadRecentInput included)"
    assert page.locator("footer.foot").is_visible()


def test_home_footer_returns_when_books_fail(browser, server, book):
    page, held = home_page(browser, server, {r".*/api/books\?.*": fail_books})
    page.wait_for_timeout(1500)
    assert page.locator("footer.foot").is_visible()


def test_home_empty_search_footer_follows_message(browser, server, book):
    page, held = home_page(browser, server, {})
    page.wait_for_selector("#q", timeout=10000)
    page.wait_for_timeout(500)
    page.evaluate("() => { window.__shift = 0; }")   # count only what the search itself moves
    page.fill("#q", "zqxjvwk no such dish")
    page.wait_for_selector("#grid .empty", timeout=10000)
    page.wait_for_timeout(500)
    assert page.locator("footer.foot").is_visible()
    msg = page.locator("#grid .empty").bounding_box()
    foot = footer_box(page)
    gap = foot["y"] - (msg["y"] + msg["height"])
    assert 0 <= gap <= 60, f"footer is {gap:.0f}px below the empty message"


def test_home_grid_asks_for_no_full_size_covers(browser, server):
    """The grid draws covers at about 96x145, so it asks for the small copies; the book page, which draws
    one large, asks for the full file."""
    c = A.app.test_client()
    bid = c.post("/admin/api/books", json={"title": "Aaa Covered Book", "authors": "Aaa Aaa"}).json["id"]
    buf = io.BytesIO()
    Image.new("RGB", (800, 1200), "#884422").save(buf, "JPEG")
    r = c.post(f"/admin/api/books/{bid}/cover", data={"file": (io.BytesIO(buf.getvalue()), "c.jpg")},
               content_type="multipart/form-data")
    name = r.json["cover"]

    page = browser.new_page(viewport={"width": 1280, "height": 900})
    asked = []
    page.on("request", lambda q: asked.append(q.url.replace(server, "")) if "/covers" in q.url else None)
    page.goto(f"{server}/#/?q=Aaa+Covered+Book")
    img = page.locator("#grid .card .cover img").first
    img.wait_for(timeout=10000)
    page.wait_for_function("() => { const i = document.querySelector('#grid .card .cover img'); "
                           "return i.complete && i.naturalWidth > 0; }")
    assert img.evaluate("i => i.naturalWidth") == 240
    assert asked == [f"/covers-small/{name}"]

    asked.clear()
    page.goto(f"{server}/#/book/{bid}")
    page.wait_for_function("() => { const i = document.querySelector('.bh .cover img'); "
                           "return i && i.complete && i.naturalWidth > 0; }")
    assert asked == [f"/covers/{name}"]
    page.close()


# --- A recipe address opened directly: the layout is chosen once, and every way out shows the page ------------

DESKTOP = {"width": 1280, "height": 900}
NO_RECIPE = "f" * 32


@pytest.fixture(scope="module")
def recipe_uids(book):
    """An index-only recipe (in `book`) and a public house recipe with its own page."""
    c = A.app.test_client()
    made = c.post("/admin/api/house/recipes", json={
        "name": "Direct Link Soup", "ingredients": [{"item": "water"}, {"item": "salt"}],
        "steps": [{"text": "Boil the water."}, {"text": "Add the salt."}]})
    assert made.status_code == 201, made.json
    con = A.connect()
    was = con.execute("SELECT visibility FROM books WHERE kind='house'").fetchone()[0]
    con.execute("UPDATE books SET visibility='public' WHERE kind='house'")   # a visitor may read it
    con.commit()
    index_only = con.execute("SELECT uid FROM recipes WHERE book_id=? AND name='Test Stew'", (book,)).fetchone()[0]
    house = con.execute("SELECT uid FROM recipes WHERE id=?", (made.json["id"],)).fetchone()[0]
    con.close()
    yield {"index": index_only, "house": house}
    assert c.delete(f"/admin/api/recipes/{made.json['id']}").status_code == 200
    con = A.connect()
    con.execute("UPDATE books SET visibility=? WHERE kind='house'", (was,))
    con.commit()
    con.close()


@pytest.fixture
def new_page(browser):
    contexts = []

    def make(viewport=DESKTOP):
        contexts.append(browser.new_context(viewport=viewport))
        return contexts[-1].new_page()

    yield make
    for ctx in contexts:
        ctx.close()


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
@pytest.mark.parametrize("kind", ["index", "house"])
def test_recipe_direct_link_has_no_layout_shift(new_page, server, book, recipe_uids, kind, viewport):
    page = new_page(viewport)
    page.add_init_script("(" + SHIFT_JS + ")()")
    held = []
    page.route(re.compile(r".*/api/recipes/by-uid/.*"), lambda route: held.append(route))
    for visit in ("first", "repeat"):
        page.goto("about:blank")
        page.goto(f"{server}/#/recipe/{recipe_uids[kind]}")
        page.wait_for_timeout(700)  # the recipe request is held: whatever is painted while loading is on screen
        held.pop().continue_()
        page.wait_for_selector("#rl li" if kind == "index" else "article.recipe", timeout=10000)
        page.wait_for_timeout(1000)
        total = page.evaluate("() => window.__shift")
        entries = page.evaluate("() => window.__shiftEntries")
        assert total < 0.1, f"{visit} visit: layout shift {total:.3f} over {entries} entries (hadRecentInput included)"
        assert page.locator("main.page").is_visible()
        assert page.evaluate("() => document.body.className") == ("s-page" if kind == "index" else "s-recipe")
        assert (f"#/book/{book}" in page.url) == (kind == "index")


@pytest.mark.parametrize("answer,message", [
    (None, "isn't in the public catalog"),
    (lambda route: route.fulfill(status=500, content_type="application/json", body='{"error": "Recipe exploded"}'),
     "Recipe exploded"),
    (lambda route: route.abort(), "Couldn't reach the server"),
    (lambda route: route.fulfill(status=200, content_type="application/json", body="{}"), "undefined"),
], ids=["404", "500", "no-answer", "thrown-error"])
def test_recipe_direct_link_error_is_shown(new_page, server, recipe_uids, answer, message):
    page = new_page()
    if answer:
        page.route("**/api/recipes/by-uid/*", answer)
    page.goto(f"{server}/#/recipe/{recipe_uids['house'] if answer else NO_RECIPE}")
    assert message in page.locator("main.page .empty").inner_text(timeout=5000)


def test_recipe_that_never_answers_says_it_is_loading(new_page, server, recipe_uids):
    page = new_page()
    held = []
    page.route("**/api/recipes/by-uid/*", lambda route: held.append(route))
    page.goto(f"{server}/#/recipe/{recipe_uids['house']}")
    page.wait_for_function("""() => { const s = getComputedStyle(document.body, '::after');
        return s.content.includes('Loading') && s.visibility === 'visible'; }""", timeout=5000)
    assert page.locator("main.page").is_hidden()
    # leaving while it waits shows the next page, with no loading note left over
    page.evaluate("() => { location.hash = '#/photos'; }")
    page.locator("main.page").wait_for(timeout=5000)
    assert page.evaluate("() => getComputedStyle(document.body, '::after').content") == "none"


@pytest.mark.parametrize("path", ["admin#/recipe/new", "admin#/recipe/{house}/edit", "#/recipe/{house}/edit"],
                         ids=["new", "edit", "sent-to-admin"])
def test_recipe_editor_addresses_are_shown(new_page, server, recipe_uids, path):
    page = new_page()
    page.goto(f"{server}/{path.format(**recipe_uids)}")
    page.wait_for_selector("main.page h1", timeout=10000)
    assert "/admin#/recipe/" in page.url


def test_admin_not_signed_in_message_is_shown(new_page, server, recipe_uids):
    page = new_page()
    page.route("**/admin/api/me", lambda route: route.fulfill(
        status=401, content_type="application/json", body='{"error": "Sign in to edit"}'))
    page.goto(f"{server}/admin#/recipe/{recipe_uids['house']}")
    assert "not signed in" in page.locator("main.page .empty").inner_text(timeout=5000)
