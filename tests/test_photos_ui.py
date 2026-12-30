"""The Photos page (#/photos) in Chromium: one day at a time, the strip of days, the day in the address, naming a day.

Skipped when Playwright or Chromium isn't installed (CI's ui-tests job runs it through .github/scripts/run-ui-tests.sh,
which fails on a skip).
"""
import io
import os
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ["LAN_EDIT"] = "1"
import app as A  # noqa: E402

sync_api = pytest.importorskip("playwright.sync_api")
LONG = "Oxtail braised slowly with tomato, celery, pine nuts, and bittersweet chocolate (Coda alla vaccinara)"
CURRENT = ".dstrip a[aria-current]"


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
    """Five days: a portrait, a landscape, two dishes in one day, one dish with two photos, and a dish with no page."""
    from PIL import Image
    c = A.app.test_client()
    con = A.connect()
    con.execute("DELETE FROM recipe_photos"); con.execute("DELETE FROM photo_days")
    con.commit(); con.close()
    bid = c.post("/admin/api/books", json={"title": "Photo Days Cookbook"}).json["id"]

    def add(name, page, *shots):
        rid = c.post(f"/admin/api/books/{bid}/recipes", json={"name": name, "page": page}).json["id"]
        for day, size in shots:
            out = io.BytesIO()
            Image.new("RGB", size, (170, 90, 50)).save(out, "JPEG")
            out.seek(0)
            r = c.post(f"/admin/api/recipes/{rid}/photos", content_type="multipart/form-data",
                       data={"file": (out, "dish.jpg"), "taken_on": day})
            assert r.status_code == 201
        return rid
    ids = {"long": add(LONG, "580", ("2023-12-28", (900, 1200))), "sushi": add("Chirashi sushi", "175", ("2023-11-29", (1200, 900))),
           "eggs": add("Shakshuka", "66", ("2022-12-25", (900, 1200))), "leek": add("Braised eggs with leek", "6", ("2022-12-25", (900, 1200))),
           "squid": add("Crispy squid", None, ("2019-03-02", (900, 1200)), ("2019-03-02", (1000, 1000))),
           "soup": add("Bean soup", "9", ("2019-02-01", (900, 1200)))}
    yield {"id": bid, **ids}
    c.delete(f"/admin/api/books/{bid}")


def open_page(browser, url, w=1440, h=900, **kw):
    page = browser.new_page(viewport={"width": w, "height": h}, **kw)
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.goto(url)
    page.locator("#days, .empty").first.wait_for()
    return page


def day_is(page, day):
    page.wait_for_function("(d) => document.querySelector('.dstrip a[aria-current]').dataset.day === d", arg=day)
    page.wait_for_function("(d) => location.hash === (d ? '#/photos?day=' + d : '#/photos')",
                           arg="" if day == page.locator(".day").first.get_attribute("data-day") else day)


def test_a_day_is_one_entry(browser, server, book):
    page = open_page(browser, f"{server}/#/photos")
    assert page.locator(".day").evaluate_all("(ds) => ds.map((d) => d.dataset.day)") == [
        "2023-12-28", "2023-11-29", "2022-12-25", "2019-03-02", "2019-02-01"]
    first = page.locator(".day").first
    assert first.locator("h2").inner_text() == LONG                      # an ordinary day is headed by its dish
    assert "December 28" in first.locator(".dt").inner_text() and first.locator(".pg").inner_text() == "p. 580"
    both = page.locator('.day[data-day="2022-12-25"]')
    assert both.locator("h2").inner_text() == "December 25, 2022" and sorted(both.locator("h3").all_inner_texts()) == [
        "Braised eggs with leek", "Shakshuka"]
    squid = page.locator('.day[data-day="2019-03-02"]')                  # one dish, two photos, no page number
    assert squid.locator(".dish").count() == 1 and squid.locator(".shot").count() == 2 and squid.locator(".pg").count() == 0
    assert page.locator(".dyr > span").all_inner_texts() == ["2023", "2022", "2019"]
    assert page.locator(".dname").count() == 0                           # a visitor sees no way to name a day
    assert not page.errors
    page.close()


@pytest.mark.parametrize("size", [(1440, 900), (1024, 768), (820, 1180), (360, 740)])
def test_photos_keep_their_shape_and_nothing_is_cut(browser, server, book, size):
    page = open_page(browser, f"{server}/#/photos", *size)
    page.wait_for_load_state("networkidle")
    got = page.evaluate("""() => ({
        wide: document.documentElement.scrollWidth - innerWidth,
        ratio: [...document.querySelectorAll('.shot img')].map((i) => { const r = i.getBoundingClientRect(); return +(r.width / r.height).toFixed(2); }),
        cut: [...document.querySelectorAll('.said :is(h2, h3, a, .pg, time)')].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflow !== 'visible').length,
        out: [...document.querySelectorAll('.said *')].filter((e) => e.getBoundingClientRect().right > innerWidth).length })""")
    assert got["wide"] <= 0 and not got["cut"] and not got["out"]
    assert sorted(got["ratio"]) == [0.75, 0.75, 0.75, 0.75, 0.75, 1.0, 1.33]
    shot = page.locator(".shot").first.bounding_box()
    assert shot["width"] == 360 if size[0] == 360 else shot["y"] + shot["height"] < size[1]   # full width, or the next day shows
    page.close()


def test_strip_arrows_and_address(browser, server, book):
    page = open_page(browser, f"{server}/#/photos")
    day_is(page, "2023-12-28")
    page.locator('.dstrip a[data-day="2019-03-02"]').click()
    day_is(page, "2019-03-02")
    page.keyboard.press("ArrowRight")
    day_is(page, "2019-02-01")
    page.keyboard.press("ArrowRight")                                    # the oldest day: stays
    day_is(page, "2019-02-01")
    page.keyboard.press("ArrowLeft")
    day_is(page, "2019-03-02")
    page.locator('.dstrip a[data-day="2022-12-25"]').focus()
    page.keyboard.press("Enter")                                         # from the keyboard, focus goes to the day
    day_is(page, "2022-12-25")
    assert page.evaluate("document.activeElement.dataset.day") == "2022-12-25"
    page.evaluate("window.scrollTo(0, 0)")                               # plain scrolling moves the mark too
    day_is(page, "2023-12-28")
    page.close()


def test_the_address_opens_a_day_and_back_returns_to_it(browser, server, book):
    page = open_page(browser, f"{server}/#/photos?day=2022-12-25")
    day_is(page, "2022-12-25")
    top = page.locator('.day[data-day="2022-12-25"]').bounding_box()["y"]
    assert 0 <= top < 120
    page.get_by_role("link", name="Shakshuka", exact=True).click()       # the dish opens its book at that recipe
    page.locator("#rl li.hl").wait_for()
    assert "Shakshuka" in page.locator("#rl li.hl").inner_text() and page.url.endswith(f"?recipe={book['eggs']}")
    page.keyboard.press("ArrowRight")                                    # the arrows belong to the Photos page only
    page.go_back()
    page.locator("#days").wait_for()
    day_is(page, "2022-12-25")
    page.goto(f"{server}/#/photos?day=1990-01-01")                       # no such day: the newest
    day_is(page, "2023-12-28")
    assert not page.errors
    page.close()


def test_viewer_opens_the_photo_and_keeps_its_own_arrows(browser, server, book):
    page = open_page(browser, f"{server}/#/photos?day=2019-03-02")
    day_is(page, "2019-03-02")
    page.locator('.day[data-day="2019-03-02"] .shot').nth(1).click()
    assert "Crispy squid" in page.locator("dialog.lb").inner_text() and "6/7" in page.locator("dialog.lb").inner_text()
    page.keyboard.press("ArrowRight")
    page.get_by_text("7/7").wait_for()
    assert page.locator(CURRENT).get_attribute("data-day") == "2019-03-02"
    page.keyboard.press("Escape")
    page.locator("dialog.lb").wait_for(state="detached")
    page.close()


def test_an_editor_names_a_day_in_place(browser, server, book):
    page = open_page(browser, f"{server}/admin#/photos?day=2022-12-25")
    day = page.locator('.day[data-day="2022-12-25"]')
    day.locator(".dname").click()
    field = day.get_by_label("Name for December 25, 2022")
    field.fill("Not this")
    field.press("ArrowLeft")                                             # typing, not stepping
    field.press("Escape")
    assert day.locator("h2").inner_text() == "December 25, 2022"
    assert page.evaluate("document.activeElement.classList.contains('dname')")
    day.locator(".dname").click()
    page.keyboard.type("Christmas <b>breakfast</b>")
    page.keyboard.press("Enter")
    day.locator("h2.big").wait_for()
    assert day.locator("h2").inner_text() == "Christmas <b>breakfast</b>" and "December 25, 2022" in day.locator(".dt").inner_text()
    assert "Christmas" in page.locator('.dstrip a[data-day="2022-12-25"]').get_attribute("aria-label")
    visitor = open_page(browser, f"{server}/#/photos")
    assert visitor.locator('.day[data-day="2022-12-25"] h2').inner_text() == "Christmas <b>breakfast</b>"
    visitor.close()
    day.locator(".dname").click()
    page.keyboard.press("Backspace")                                     # the name is selected; empty takes it off
    page.keyboard.press("Enter")
    day.locator("h2.dt").wait_for()
    assert not page.errors
    page.close()


def test_hundreds_of_days(browser, server, book):
    """The strip scrolls to the current day, a year can be picked, and only photos nearby are fetched."""
    con = A.connect()
    f, w, h = con.execute("SELECT file, width, height FROM recipe_photos WHERE recipe_id=?", (book["soup"],)).fetchone()
    con.executemany("INSERT INTO recipe_photos(recipe_id, file, width, height, taken_on, caption) VALUES (?,?,?,?,?,'many')",
                    [(book["soup"], f"{n:032x}.jpg", w, h, (date(2018, 12, 30) - timedelta(days=5 * n)).isoformat()) for n in range(300)])
    con.commit(); con.close()
    try:
        page = browser.new_page(viewport={"width": 390, "height": 844})
        full = []
        page.on("request", lambda r: full.append(r.url) if "/photos/" in r.url and not r.url.endswith("-t.jpg") else None)
        page.goto(f"{server}/#/photos")
        page.locator(".day").nth(304).wait_for(state="attached")
        page.wait_for_load_state("networkidle")
        assert len(full) < 30
        page.get_by_label("Go to a year").select_option("2016")
        page.wait_for_function("document.querySelector('.dstrip a[aria-current]').dataset.day.startsWith('2016')")
        assert page.locator("#dyear").inner_text() == "2016"
        page.wait_for_function("""() => { const a = document.querySelector('.dstrip a[aria-current]').getBoundingClientRect(),
            s = document.querySelector('.dstrip').getBoundingClientRect(); return a.left >= s.left - 1 && a.right <= s.right + 1; }""")
        assert len(full) < 60
        page.close()
    finally:
        con = A.connect()
        con.execute("DELETE FROM recipe_photos WHERE caption='many'")
        con.commit(); con.close()


def test_one_photo_has_no_strip_and_none_says_so(browser, server, book):
    page = browser.new_page()
    one = {"photos": A.app.test_client().get("/api/photos").json["photos"][:1], "days": {}}
    page.route("**/api/photos", lambda r: r.fulfill(json=one))
    page.goto(f"{server}/#/photos")
    page.locator(".day").wait_for()
    assert page.locator(".day").count() == 1 and page.locator(".dnav").count() == 0
    page.keyboard.press("ArrowRight")
    one["photos"] = []
    page.reload()
    page.locator(".empty").wait_for()
    assert "No photos yet" in page.locator(".empty").inner_text()
    page.close()
