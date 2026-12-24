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


def as_shown(page, day):
    """The day as the page would show a date (fmtDay), with its year: what must never appear for a remembered one."""
    return page.evaluate("""(d) => new Date(d + "T12:00:00").toLocaleDateString(undefined,
      { month: "short", day: "numeric", year: "numeric" })""", day)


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
    shown = as_shown(page, day)                          # "Jun 16, 2023": how fmtDay would have shown the day
    assert shown == page.evaluate("(d) => fmtDay(d)", day)  # (the page's own helper agrees: not this year, so a year)
    assert shown and shown not in view, (shown, view)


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


# --------------------------------------------------------------------------- the stars and ranges on a row
@pytest.fixture()
def fresh():
    """A cookbook with two recipes and no cookings of either."""
    con = A.connect()
    bid = con.execute("INSERT INTO books(title) VALUES ('Made Before Test Kitchen')").lastrowid
    rids = [con.execute("INSERT INTO recipes(book_id, name, page) VALUES (?,?,?)", (bid, name, page)).lastrowid
            for name, page in (("Braised Leeks", "12"), ("Lemon Tart", "88"))]
    con.commit()
    con.close()
    yield bid, rids
    con = A.connect()
    con.execute(f"DELETE FROM remembered WHERE recipe_id IN ({','.join('?' * len(rids))})", rids)
    con.execute("DELETE FROM books WHERE id=?", (bid,))
    con.commit()
    con.close()


def entries_of(rid):
    return A.app.test_client().get(f"/admin/api/recipes/{rid}/made-before").json["entries"]


def rating_of(rid):
    con = A.connect()
    try:
        return con.execute("SELECT rating FROM recipes WHERE id=?", (rid,)).fetchone()[0]
    finally:
        con.close()


def open_book(page, server, bid, rid):
    page.goto(f"{server}/admin#/book/{bid}")
    row = page.locator(f'#rl li[data-id="{rid}"]')
    row.wait_for()
    return row


def spot(slider, stars):
    """Where in the slider to press for `stars`: a little inside the half it ends."""
    box = slider.bounding_box()
    return {"x": box["width"] * (stars / 10 - 0.02), "y": box["height"] / 2}


def tap_stars(page, row, stars):
    """Tap the stars and wait for the save."""
    slider = row.locator(".stars")
    with page.expect_response(lambda r: r.request.method == "PUT"):
        slider.click(position=spot(slider, stars))


def cook(row, words):
    return row.get_by_role("button", name=f"Cooked {words}")


def test_one_tap_rates_a_recipe(server, page, fresh):
    bid, (rid, other) = fresh
    row = open_book(page, server, bid, rid)
    for stars, text in ((7.5, "7.5"), (10, "10"), (0.5, "0.5"), (8, "8")):   # both halves, and both ends
        tap_stars(page, row, stars)
        assert row.locator(".ratev").inner_text() == text
        assert rating_of(rid) == stars
    slider = row.locator(".stars")
    assert slider.get_attribute("aria-valuenow") == "8" and slider.get_attribute("aria-valuetext") == "8 stars"
    assert rating_of(other) is None
    page.reload()
    assert row.locator(".ratev").inner_text() == "8"
    with page.expect_response(lambda r: r.request.method == "PUT"):
        row.get_by_role("button", name="Clear the rating").click()
    assert rating_of(rid) is None and row.locator(".ratev").inner_text() == ""


def test_rating_with_the_keyboard(server, page, fresh):
    bid, (rid, _) = fresh
    row = open_book(page, server, bid, rid)
    row.locator(".stars").focus()
    for _ in range(3):
        page.keyboard.press("ArrowRight")
    page.wait_for_timeout(300)
    assert rating_of(rid) == 1.5
    page.keyboard.press("End")
    page.wait_for_timeout(300)
    assert rating_of(rid) == 10


def test_quick_taps_end_on_the_last(server, page, fresh):
    bid, (rid, _) = fresh
    row = open_book(page, server, bid, rid)
    slider = row.locator(".stars")
    for stars in (3, 9.5, 6):
        slider.click(position=spot(slider, stars))
    page.wait_for_timeout(500)
    assert rating_of(rid) == 6 and row.locator(".ratev").inner_text() == "6"


def test_a_failed_save_puts_the_stars_back(server, page, fresh):
    bid, (rid, _) = fresh
    row = open_book(page, server, bid, rid)
    tap_stars(page, row, 6)
    page.route("**/admin/api/recipes/*", lambda r: r.fulfill(status=500, json={"error": "No luck"}))
    tap_stars(page, row, 9)
    page.locator("#toast.show", has_text="No luck").wait_for()
    page.mouse.move(0, 0)
    assert row.locator(".ratev").inner_text() == "6"


def test_a_scroll_that_starts_on_the_stars_rates_nothing(server, page, fresh):
    bid, (rid, _) = fresh
    row = open_book(page, server, bid, rid)
    row.locator(".stars").evaluate("""(el) => { const r = el.getBoundingClientRect();
      const at = { pointerId: 1, pointerType: "touch", clientX: r.left + 90, clientY: r.top + 9, bubbles: true };
      el.setPointerCapture = () => {};
      el.dispatchEvent(new PointerEvent("pointerdown", at)); el.dispatchEvent(new PointerEvent("pointercancel", at)); }""")
    page.wait_for_timeout(200)
    assert rating_of(rid) is None and row.locator(".ratev").inner_text() == ""


def test_the_average_shows_until_the_recipe_is_rated(server, page, book):
    bid, rid = book
    row = open_book(page, server, bid, rid)
    assert row.locator(".ratev").inner_text() == "7 avg"         # a remembered 7, once shown as 3½ of 5
    assert "avg" in row.locator(".stars").get_attribute("class")
    tap_stars(page, row, 8.5)
    assert row.locator(".ratev").inner_text() == "8.5"
    assert "avg" not in row.locator(".stars").get_attribute("class")
    assert entries_of(rid)[0]["stars"] == 7                      # the history keeps its own


def test_one_tap_marks_it_cooked_and_another_unmarks_it(server, page, fresh):
    bid, (rid, _) = fresh
    row = open_book(page, server, bid, rid)
    cook(row, "2–5 years ago").click()
    row.locator(".extra", has_text="made 1× · last 2–5 yrs ago").wait_for()
    assert cook(row, "2–5 years ago").get_attribute("aria-pressed") == "true"
    assert row.get_attribute("data-made") == "1"
    assert [(e["bucket"], e["stars"]) for e in entries_of(rid)] == [("2_5_years", None)]
    page.reload()
    row.locator('.ckb[aria-pressed="true"]').wait_for()
    assert row.locator('.ckb[aria-pressed="true"]').get_attribute("data-when") == "2_5_years"
    cook(row, "2–5 years ago").click()
    row.locator(".extra").wait_for(state="detached")
    assert row.get_attribute("data-made") == "0"
    assert row.locator('.ckb[aria-pressed="true"]').count() == 0 and entries_of(rid) == []


def test_two_ranges_tapped_quickly_both_count(server, page, fresh):
    bid, (rid, _) = fresh
    row = open_book(page, server, bid, rid)
    row.evaluate("""(li) => { li.querySelector('[data-when="5_10_years"]').click(); li.querySelector('[data-when="past_year"]').click(); }""")
    row.locator(".extra", has_text="made 2×").wait_for()
    assert {e["bucket"] for e in entries_of(rid)} == {"5_10_years", "past_year"}
    assert row.locator('.ckb[aria-pressed="true"]').count() == 2


def test_a_double_click_adds_one(server, page, fresh):
    bid, (rid, _) = fresh
    row = open_book(page, server, bid, rid)
    cook(row, "in the past year").dblclick()
    row.locator(".extra", has_text="made 1×").wait_for()
    page.wait_for_timeout(400)                              # a second request, if any, has landed by now
    assert len(entries_of(rid)) == 1


def test_two_in_one_range(server, page, book):
    """Recorded twice: the range says so, and a tap takes one away."""
    bid, rid = book
    con = A.connect()
    con.execute("INSERT INTO remembered(recipe_id, bucket, day) VALUES (?,?,?)", (rid, "2_5_years", remembered.approx_day("2_5_years")))
    con.commit()
    con.close()
    row = open_book(page, server, bid, rid)
    two = cook(row, "2–5 years ago")
    assert two.inner_text() == "2–5y ×2"
    two.click()
    row.locator(".extra", has_text="made 1×").wait_for()
    assert two.inner_text() == "2–5y" and two.get_attribute("aria-pressed") == "true"


def test_removing_a_rated_one_says_so(server, page, book):
    bid, rid = book
    row = open_book(page, server, bid, rid)
    cook(row, "2–5 years ago").click()
    page.locator("#toast.show", has_text="rating of 7").wait_for()
    assert row.locator(".ratev").inner_text() == ""          # its average went with it


def test_recipe_deleted_meanwhile(server, page, fresh):
    bid, (rid, _) = fresh
    row = open_book(page, server, bid, rid)
    assert A.app.test_client().delete(f"/admin/api/recipes/{rid}").status_code < 300
    cook(row, "over 10 years ago").click()
    page.locator("#toast.show", has_text="deleted").wait_for()
    assert "Request failed" not in page.locator("#toast").inner_text()


def test_visitors_get_no_stars_or_ranges(server, page, book):
    bid, rid = book
    con = A.connect()
    con.execute("UPDATE books SET visibility='public' WHERE id=?", (bid,))
    con.commit()
    con.close()
    page.goto(f"{server}/#/book/{bid}")
    page.locator(f'#rl li[data-id="{rid}"]').wait_for()
    assert page.locator(".rs, .stars, .ckb").count() == 0


def test_an_answer_in_ask_opens_the_same_strip(server, page, fresh):
    bid, (rid, _) = fresh
    page.goto(f"{server}/admin#/more")
    page.locator("#view .themes").wait_for()
    page.evaluate("""([bid, rid]) => {
      S.askThread = [{ q: "leeks?", a: "These.", items: [{ kind: "recipe", id: rid, book_id: bid, name: "Braised Leeks", page: "12",
        book_title: "Made Before Test Kitchen" }] }];
      openAsk(); }""", [bid, rid])
    row = page.locator(f'#askp li[data-id="{rid}"]')
    toggle = lambda: (row.locator("button.more").click(), row.locator("button.mb").click())
    toggle()
    row.locator(".rs").wait_for()
    tap_stars(page, row, 6.5)
    cook(row, "5–10 years ago").click()
    row.locator(".extra", has_text="made 1×").wait_for()
    assert rating_of(rid) == 6.5 and [e["bucket"] for e in entries_of(rid)] == ["5_10_years"]
    toggle()
    row.locator(".rs").wait_for(state="detached")
    assert "our rating 6.5/10" in row.locator(".extra").inner_text()


@pytest.mark.parametrize("wide_text", [False, True])
@pytest.mark.parametrize("width", [360, 390, 800, 1000, 1280])
def test_a_row_fits_at_every_width(server, browser, book, width, wide_text):
    bid, rid = book
    touch = width < 1200
    pg = browser.new_page(viewport={"width": width, "height": 780}, is_mobile=touch, has_touch=touch)
    try:
        pg.goto(f"{server}/admin#/book/{bid}")
        pg.locator(f'#rl li[data-id="{rid}"] .rs').wait_for()
        if wide_text:   # a wider font, or larger text set on the phone
            pg.evaluate("document.querySelectorAll('.rs *').forEach((el) => { el.style.fontSize = '18px'; })")
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
        out = pg.evaluate("""() => { const li = document.querySelector('#rl li').getBoundingClientRect();
          return [...document.querySelectorAll('#rl .rs button:not([hidden]), #rl .rs .stars')].filter((el) => {
            const r = el.getBoundingClientRect(); return r.left < li.left - 1 || r.right > li.right + 1; }).map((el) => el.outerHTML); }""")
        assert not out, out
        if touch:
            small = pg.evaluate("""() => [...document.querySelectorAll('.rs button:not([hidden]), .rs [role=slider]')]
              .map((el) => [el.textContent.trim(), el.getBoundingClientRect()])
              .filter(([, r]) => r.width < 44 || r.height < 44).map(([t, r]) => `${t} ${r.width}x${r.height}`)""")
            assert not small, small
    finally:
        pg.close()


def test_header_without_a_last_date(server, page, book):
    """A book cooked from only with "Don't know" dates: counted, but there is no last date to show."""
    bid, rid = book
    con = A.connect()
    con.execute("UPDATE remembered SET bucket='unknown', day=NULL WHERE recipe_id=?", (rid,))
    con.commit()
    con.close()
    page.goto(f"{server}/admin#/book/{bid}")
    page.locator(f'#rl li[data-id="{rid}"]').wait_for()
    view = " ".join(page.inner_text("#view").split())
    assert "Cooked from 1×" in view, view
    assert "Cooked from 1×, last" not in view, view


# --------------------------------------------------------------------------- "Don't know" only: a count, no last date
@pytest.fixture()
def unknown():
    """A cookbook (no star rating) with one recipe made once, date unknown, and never logged."""
    con = A.connect()
    bid = con.execute("INSERT INTO books(title) VALUES ('Undated Quokka Kitchen')").lastrowid
    rid = con.execute("INSERT INTO recipes(book_id, name, page) VALUES (?,?,?)",
                      (bid, "Quokkaberry Stew", "7")).lastrowid
    con.execute("INSERT INTO remembered(recipe_id, bucket, day, rating) VALUES (?,?,?,?)", (rid, "unknown", None, 8))
    con.commit()
    con.close()
    yield bid, rid
    con = A.connect()
    con.execute("DELETE FROM remembered WHERE recipe_id=?", (rid,))
    con.execute("DELETE FROM books WHERE id=?", (bid,))
    con.commit()
    con.close()


def test_cook_card_without_a_last_date(server, page, unknown):
    page.goto(f"{server}/admin#/cook")
    page.get_by_role("button", name="Not lately").click()
    page.fill("#ci0", "quokkaberry")
    card = page.locator("a.idea.cook", has_text="Quokkaberry Stew")
    card.wait_for()
    text = " ".join(card.locator(".extra").inner_text().split())
    assert text == "made 1× · 8/10", text


def test_stats_without_a_last_date(server, page, unknown):
    page.goto(f"{server}/admin#/stats")
    page.get_by_role("heading", name="Most cooked-from books").wait_for()
    bar = page.locator("a.hb", has_text="Undated Quokka Kitchen")
    bar.wait_for()
    assert bar.get_attribute("data-tip") == "Undated Quokka Kitchen: 1", bar.get_attribute("data-tip")
    unrated = page.locator(".panel", has=page.get_by_role("heading", name="Cooked a lot, never rated"))
    row = unrated.locator("li", has_text="Undated Quokka Kitchen")
    assert " ".join(row.inner_text().split()) == "Undated Quokka Kitchen cooked 1×", row.inner_text()
