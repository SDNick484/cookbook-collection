"""Browser checks for the offline worker (static/sw.js, served at /sw.js): a recipe an editor opened can be read again
with no connection, an unopened one says so plainly, a write fails with a toast, the public site never gets an
editor's stored copy, a sign-out deletes the copies, the store is bounded, and a new release's worker replaces the
old one. Skipped when Playwright or Chromium isn't installed (CI's ui-tests job fails on a skip)."""
import os
import sys
import tempfile
import threading
from pathlib import Path

import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as A  # noqa: E402

sync_api = pytest.importorskip("playwright.sync_api")

RECIPES = "cb-editor-recipes"
DOC = {"name": "Offline Soup", "servings": "4", "ingredients": [
    {"quantity": "1", "unit": "kg", "item": "leeks"},
    {"quantity": "2", "item": "potatoes", "prep_note": "diced"}],
    "steps": ["Sweat the leeks.", "Add the potatoes and simmer."]}

READY = """async () => {
  await navigator.serviceWorker.ready;
  if (!navigator.serviceWorker.controller)
    await new Promise((r) => navigator.serviceWorker.addEventListener("controllerchange", r, { once: true }));
  return true;
}"""
CACHED = """async (name) => (await caches.has(name)) ? (await (await caches.open(name)).keys()).map((r) => new URL(r.url).pathname + new URL(r.url).search) : []"""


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
def recipes():
    """Two house recipes in a members-only house book: the public catalog can't read them at all."""
    c = A.app.test_client()
    out = [c.post("/admin/api/house/recipes", json=dict(DOC, name=n)).json for n in ("Offline Soup", "Never Opened Stew")]
    con = A.connect()
    con.execute("UPDATE books SET visibility='members' WHERE kind='house'")
    con.commit()
    con.close()
    return out


@pytest.fixture()
def ctx(browser):
    c = browser.new_context(viewport={"width": 390, "height": 844})
    c.set_default_timeout(8000)
    yield c
    c.close()


@pytest.fixture()
def page(ctx):
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    yield pg
    assert not pg.errors, pg.errors


@pytest.fixture()
def access(monkeypatch):
    """A stand-in for Cloudflare Access with an expired session: while `on`, every /admin request is redirected to
    a sign-in page, as Access does."""
    state = {"on": False}

    def hook():
        from flask import Response, redirect, request
        if request.path == "/signin":
            return Response("<!doctype html><title>Sign in</title><p id=signin>Sign in with Access</p>", mimetype="text/html")
        if state["on"] and request.path.startswith("/admin"):
            return redirect("/signin")
        return None

    funcs = A.app.before_request_funcs.setdefault(None, [])
    funcs.insert(0, hook)
    yield state
    funcs.remove(hook)


def editor_ready(pg, server):
    """Open the editor once so it registers the worker, and wait until the worker controls the page."""
    pg.goto(f"{server}/admin#/")
    pg.locator("#nav a", has_text="Cook").wait_for(state="attached")   # behind the menu button on a phone
    assert pg.evaluate(READY)


def open_recipe(pg, server, r):
    pg.goto(f"{server}/admin#/recipe/{r['uid']}")
    pg.locator("#ings input").first.wait_for()


def test_worker_is_served_fresh_and_only_from_the_root():
    c = A.app.test_client()
    r = c.get("/sw.js")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-cache" and "javascript" in r.content_type
    body = r.get_data(as_text=True)
    assert "__VERSION__" not in body and f'const VERSION = "{A._INDEX_ETAG}"' in body
    for name, h in A._ASSET_HASHES.items():
        assert f"/static/{name}?v={h}" in body
    assert r.headers["Content-Security-Policy"] == A.CSP
    assert c.get("/sw.js", headers={"If-None-Match": r.headers["ETag"]}).status_code == 304
    assert c.get("/static/sw.js").status_code == 404   # unversioned, and its scope would be /static/ only


def test_a_new_release_is_a_new_worker(tmp_path):
    for n in ("index.html", "app.js", "style.css", "sw.js"):
        (tmp_path / n).write_bytes((A.APP_DIR / "static" / n).read_bytes())
    body, _, hashes = A.render_index(tmp_path)
    before = A.render_service_worker(tmp_path, "e1", hashes)
    (tmp_path / "app.js").write_text((tmp_path / "app.js").read_text() + "\n// changed\n")
    body2, etag2, hashes2 = A.render_index(tmp_path)
    after = A.render_service_worker(tmp_path, etag2, hashes2)
    assert before[0] != after[0] and before[1] != after[1]


def test_offline_mark_only_on_an_editors_read(recipes, monkeypatch):
    c, uid = A.app.test_client(), recipes[0]["uid"]
    assert c.get(f"/admin/api/recipes/by-uid/{uid}").headers.get("X-Offline-Ok") == "editor"
    monkeypatch.setattr(A, "READ_TOKEN", "t0ken-for-tests")
    r = c.get(f"/admin/api/recipes/by-uid/{uid}", headers={"Authorization": "Bearer t0ken-for-tests"},
              environ_base={"REMOTE_ADDR": "203.0.113.9"})
    assert r.status_code == 200 and "X-Offline-Ok" not in r.headers   # Dinner Log's server read, not an editor
    monkeypatch.setattr(A, "LAN_EDIT", False)
    r = c.get(f"/admin/api/recipes/by-uid/{uid}")
    assert r.status_code == 401 and "X-Offline-Ok" not in r.headers


def test_an_opened_recipe_reads_offline(ctx, page, server, recipes):
    soup, stew = recipes
    editor_ready(page, server)
    open_recipe(page, server, soup)
    assert page.evaluate(CACHED, RECIPES) == [f"/admin/api/recipes/by-uid/{soup['uid']}"]
    shell = [n for n in page.evaluate("caches.keys()") if n.startswith("cb-shell-")]
    assert len(shell) == 1 and sorted(page.evaluate(CACHED, shell[0])) == sorted(
        ["/"] + [f"/static/{n}?v={h}" for n, h in A._ASSET_HASHES.items()])

    ctx.set_offline(True)
    page.reload()
    page.locator("#ings input").first.wait_for()
    assert page.locator("h1").inner_text() == "Offline Soup"
    assert "leeks" in page.locator("#ings").inner_text() and "Sweat the leeks." in page.locator(".rsteps").inner_text()
    assert "copy saved on this device" in page.locator("#toast").inner_text()
    page.locator("#ings label", has_text="leeks").click()   # the checklist works offline, and keeps its ticks
    page.reload()
    page.locator("#ings input").first.wait_for()
    assert page.locator("#ings input").first.is_checked()

    # A recipe never opened here: a plain message, not a blank page.
    page.goto(f"{server}/admin#/recipe/{stew['uid']}")
    msg = page.locator(".empty")
    msg.wait_for()
    assert "offline" in msg.inner_text() and "no copy of this recipe" in msg.inner_text()
    # Anything else that needs the server says so too.
    page.goto(f"{server}/admin#/cook")
    page.locator(".empty", has_text="offline").wait_for()


def test_a_write_offline_fails_with_a_toast(ctx, page, server, recipes):
    soup = recipes[0]
    editor_ready(page, server)
    open_recipe(page, server, soup)
    ctx.set_offline(True)
    page.reload()
    page.locator("#ings input").first.wait_for()
    page.locator("#redit").click()           # the editor opens from the stored copy
    page.locator("#rsave").wait_for()
    page.locator("#rsave").click()
    page.locator("#toast", has_text="You're offline").wait_for()
    assert page.locator("#rsave").is_enabled()   # it settled: nothing hangs, and the form is still there
    ctx.set_offline(False)
    assert A.app.test_client().get(f"/admin/api/recipes/by-uid/{soup['uid']}").json["name"] == "Offline Soup"


def test_the_public_site_never_sees_an_editors_copy(ctx, page, server, recipes):
    soup = recipes[0]
    editor_ready(page, server)
    open_recipe(page, server, soup)
    # Online: the public catalog asks /api, which says the members-only recipe isn't there.
    page.goto(f"{server}/#/recipe/{soup['uid']}")
    page.locator(".empty", has_text="isn't in the public catalog").wait_for()
    assert page.locator("#ings").count() == 0
    # Offline: the public /api is never answered from the editor's store either.
    ctx.set_offline(True)
    page.reload()
    page.locator(".empty", has_text="offline").wait_for()
    assert page.locator("#ings").count() == 0 and "leeks" not in page.content()


def test_an_expired_sign_in_deletes_the_copies(ctx, page, server, recipes, access):
    """Access's session ran out while the phone was offline. The stored copy still reads offline; back online,
    Access's redirect goes through to its sign-in page (never a stored page), and the copies are gone."""
    soup = recipes[0]
    editor_ready(page, server)
    open_recipe(page, server, soup)
    ctx.set_offline(True)
    access["on"] = True
    page.reload()
    page.locator("#ings input").first.wait_for()
    ctx.set_offline(False)
    page.reload()
    page.locator("#signin").wait_for()
    assert page.evaluate(CACHED, RECIPES) == []
    access["on"] = False


def test_a_refused_read_deletes_the_copies_and_is_not_served(page, server, recipes, monkeypatch):
    soup = recipes[0]
    editor_ready(page, server)
    open_recipe(page, server, soup)
    monkeypatch.setattr(A, "LAN_EDIT", False)   # the app now answers this browser 401: not an editor
    page.evaluate("() => { location.hash = '#/'; }")
    page.evaluate(f"() => {{ location.hash = '#/recipe/{soup['uid']}'; }}")
    page.locator(".empty", has_text="Sign in to edit").wait_for()
    assert page.locator("#ings").count() == 0
    assert page.evaluate(CACHED, RECIPES) == []


def test_only_recipe_reads_are_stored(page, server, recipes):
    soup = recipes[0]
    editor_ready(page, server)
    open_recipe(page, server, soup)
    page.goto(f"{server}/admin#/book/{A.app.test_client().get('/admin/api/house').json['id']}")
    page.locator("h1", has_text="House").wait_for()
    page.evaluate("""async () => {
      await fetch("/admin/api/house/recipes", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      await fetch("/api/recipes/by-uid/" + "0".repeat(32));
      await fetch("/admin/api/recipes/by-uid/" + "0".repeat(32));
    }""")
    names = page.evaluate("caches.keys()")
    assert sorted(n for n in names if not n.startswith("cb-shell-")) == [RECIPES]
    assert page.evaluate(CACHED, RECIPES) == [f"/admin/api/recipes/by-uid/{soup['uid']}"]


def test_the_store_is_bounded(ctx, page, server, recipes):
    c = A.app.test_client()
    many = [c.post("/admin/api/house/recipes", json=dict(DOC, name=f"Bulk {i}")).json["uid"] for i in range(32)]
    editor_ready(page, server)
    page.evaluate("""async (uids) => { for (const u of uids) await fetch("/admin/api/recipes/by-uid/" + u); }""", many)
    kept = page.evaluate(CACHED, RECIPES)
    assert len(kept) == 30
    assert f"/admin/api/recipes/by-uid/{many[0]}" not in kept and f"/admin/api/recipes/by-uid/{many[-1]}" in kept
    # A copy older than a week is never served, and is deleted.
    soup = recipes[0]
    open_recipe(page, server, soup)
    page.evaluate("""async ([name, key]) => {
      const cache = await caches.open(name), r = await cache.match(key), h = new Headers(r.headers);
      h.set("X-Offline-Copy", String(Date.now() - 8 * 864e5));
      await cache.put(key, new Response(await r.blob(), { headers: h }));
    }""", [RECIPES, f"/admin/api/recipes/by-uid/{soup['uid']}"])
    ctx.set_offline(True)
    page.reload()
    page.locator(".empty", has_text="no copy of this recipe").wait_for()
    assert f"/admin/api/recipes/by-uid/{soup['uid']}" not in page.evaluate(CACHED, RECIPES)


def test_a_new_release_replaces_the_worker_and_its_shell(page, server, recipes, monkeypatch):
    editor_ready(page, server)
    old = [n for n in page.evaluate("caches.keys()") if n.startswith("cb-shell-")]
    assert old == [f"cb-shell-{A._INDEX_ETAG}"]
    body, etag = A._SW
    monkeypatch.setattr(A, "_SW", (body.replace(A._INDEX_ETAG.encode(), b"nextrelease0001"), "next"))
    page.evaluate("""async () => {
      const reg = await navigator.serviceWorker.getRegistration();
      await reg.update();
      const w = reg.installing || reg.waiting;
      if (w && w.state !== "activated") await new Promise((r) => w.addEventListener("statechange", () => w.state === "activated" && r()));
    }""")
    names = page.evaluate("caches.keys()")
    assert "cb-shell-nextrelease0001" in names and old[0] not in names


def test_an_unmarked_answer_is_not_stored(page, server, recipes, monkeypatch):
    """Only a read house.py marked as an editor's is kept: a 200 from anything else (a proxy's page, a server's
    token read) passes through and is never stored."""
    import house
    monkeypatch.setattr(house, "OFFLINE_MARK", "X-Something-Else")
    editor_ready(page, server)
    open_recipe(page, server, recipes[0])
    assert page.evaluate(CACHED, RECIPES) == []
