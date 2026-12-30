"""Browser checks for the Cook page (static/app.js): opening a dish and coming back keeps the list and your place in it,
a new list starts at the top, and a failed or empty answer says what to do next. Skipped when Playwright or Chromium
isn't installed (CI's ui-tests job runs it)."""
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
DISHES = 75
LONG = "The Complete and Unabridged Encyclopedia of Regional Vegetable Cooking"


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server

    con = A.connect()
    bid = con.execute("INSERT INTO books(title) VALUES (?)", (LONG,)).lastrowid
    con.executemany("INSERT INTO recipes(book_id, name, page) VALUES (?,?,?)",
                    [(bid, f"Quillberry dish {i}", str(i + 1)) for i in range(DISHES)])
    con.commit()
    con.close()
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


@pytest.fixture(params=[(390, 844), (1024, 768), (1440, 900)], ids=["phone", "tablet", "desktop"])
def page(browser, server, request):
    """The Cook page showing the quillberry dishes."""
    w, h = request.param
    pg = browser.new_page(viewport={"width": w, "height": h})
    pg.set_default_timeout(8000)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"{server}/admin#/cook")
    pg.fill("#ci0", "quillberry")
    pg.locator("#cook-note", has_text=f"{DISHES} recipes fit").wait_for()
    yield pg
    pg.close()
    assert not errors, errors


def until(page, js):
    """Wait for a condition. The page's Content-Security-Policy refuses wait_for_function's polling."""
    for _ in range(80):
        if page.evaluate(js):
            return
        page.wait_for_timeout(50)
    pytest.fail(f"never true: {js}")


def names(page):
    return page.locator(".idea .in").all_inner_texts()


def open_a_late_dish(page):
    """Load more dishes until 60 show, past the 50 one request can return, and open a late one: (its name, where it was
    on the screen, the whole list)."""
    for n in (40, 60):
        page.click("#cook-more-btn")
        page.locator(".idea").nth(n - 1).wait_for()
    card = page.locator(".idea").nth(54)
    card.scroll_into_view_if_needed()
    seen = card.locator(".in").inner_text(), card.bounding_box()["y"], names(page)
    card.click()
    page.locator(".bh").wait_for()
    return seen


@pytest.mark.parametrize("how", ["browser", "link"])
def test_coming_back_from_a_dish_keeps_your_place(page, how):
    name, y, before = open_a_late_dish(page)
    if how == "browser":
        page.go_back()
    else:
        page.locator("a.back", has_text="Suggestions").click()
    card = page.locator(".idea", has=page.get_by_text(name, exact=True))
    card.wait_for()
    assert names(page) == before
    page.wait_for_timeout(150)      # the browser's own scroll restoring, if any, has happened
    assert abs(card.bounding_box()["y"] - y) <= 2
    page.click("#cook-more-btn")    # paging goes on from where it was
    page.locator(".idea").nth(DISHES - 1).wait_for()
    assert len(set(names(page))) == DISHES


def test_marking_a_dish_cooked_shows_when_you_come_back(page):
    name, _, before = open_a_late_dish(page)
    row = page.locator(".rlist li.hl")
    with page.expect_response(lambda r: "/made-before" in r.url and r.ok):
        row.get_by_role("button", name="2–5 years ago").click()
    page.go_back()
    card = page.locator(".idea", has=page.get_by_text(name, exact=True))
    card.wait_for()
    assert "made 1×, last 2–5 yrs ago" in card.inner_text()
    assert names(page) == before
    con = A.connect()
    con.execute("DELETE FROM remembered")
    con.commit()
    con.close()


def test_a_save_beside_the_list_does_not_break_it(page):
    """Asking a question in the Ask panel is a POST while the suggestions are showing."""
    before = names(page)
    page.evaluate("api('nothing-here', { method: 'POST', body: {} }).catch(() => 0)")
    page.locator(".idea").nth(12).click()
    page.locator(".bh").wait_for()
    page.go_back()
    page.locator(".idea").nth(19).wait_for()
    assert names(page) == before


def test_a_filter_typed_just_before_opening_a_dish_still_counts(page):
    page.evaluate("""() => { const el = document.querySelector('#ci0'); el.value = 'quillberry dish 7';
      el.dispatchEvent(new Event('input')); document.querySelector('.idea').click(); }""")
    page.locator(".bh").wait_for()
    page.wait_for_timeout(600)      # the typed filter lands after the page has changed
    page.go_back()
    page.locator(".idea").first.wait_for()
    assert page.input_value("#ci0") == "quillberry dish 7"
    assert names(page) and all("dish 7" in n for n in names(page))


def test_leaving_for_another_page_starts_the_list_again(page):
    open_a_late_dish(page)
    page.evaluate("location.hash = '#/stats'")
    page.get_by_role("heading", name="Stats", exact=True).wait_for()
    page.evaluate("location.hash = '#/cook'")
    page.locator(".idea").first.wait_for()
    assert page.evaluate("scrollY") == 0
    assert page.locator(".idea").count() == 20


def test_shuffle_goes_back_to_the_top(page):
    page.evaluate("scrollTo(0, 1500)")
    until(page, "scrollY > 200")
    before = names(page)
    page.click("#shuffle")
    until(page, "scrollY === 0")
    assert names(page) != before


def test_a_failed_load_can_be_tried_again(page):
    page.route("**/admin/api/cook?*", lambda r: r.fulfill(status=500, json={"error": "The kitchen is closed"}))
    page.click("#shuffle")
    box = page.locator("#cook-list .empty")
    box.wait_for()
    assert "The kitchen is closed" in box.inner_text()
    assert page.locator(".idea").count() == 0 and not page.locator("#cook-more").is_visible()
    page.unroute("**/admin/api/cook?*")
    box.get_by_role("button", name="Try again").click()
    page.locator(".idea").first.wait_for()


def test_a_failed_show_more_keeps_the_list(page):
    page.route("**/admin/api/cook?*", lambda r: r.fulfill(status=500, json={"error": "The kitchen is closed"}))
    page.click("#cook-more-btn")
    page.locator("#toast.show", has_text="The kitchen is closed").wait_for()
    assert page.locator(".idea").count() == 20 and page.locator("#cook-more-btn").is_enabled()


def test_nothing_fits_offers_a_way_out(page):
    page.fill("#ci1", "zzyzx")
    page.get_by_role("button", name="Clear ingredients and cuisine").click()
    page.locator(".idea").first.wait_for()
    assert page.input_value("#ci0") == page.input_value("#ci1") == ""


def test_layout(page):
    """The page number and a long book title share a line, the mode names clear their radio buttons, and the chosen mode
    is in view when the page opens."""
    pg, bk = page.locator(".idea .pg").first.bounding_box(), page.locator(".idea .bk").first.bounding_box()
    assert abs(pg["y"] - bk["y"]) <= 2 and bk["x"] >= pg["x"] + pg["width"]
    b = page.locator(".cookbar .seg button", has_text="From a neglected book")
    b.click()
    if page.viewport_size["width"] >= 768:
        assert b.evaluate("(b) => { const r = document.createRange(); r.selectNodeContents(b); return b.getBoundingClientRect().right"
                          " - parseFloat(getComputedStyle(b).paddingRight) - 20 - r.getBoundingClientRect().right; }") >= 7.5
    page.evaluate("location.hash = '#/stats'")
    page.get_by_role("heading", name="Stats", exact=True).wait_for()
    page.evaluate("location.hash = '#/cook'")
    on = page.locator(".cookbar .seg button.on")
    on.wait_for()
    page.wait_for_timeout(100)
    box = on.bounding_box()
    assert on.inner_text() == "From a neglected book"
    assert box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"]
