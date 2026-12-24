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


# --------------------------------------------------------------------------- "Made before" in a row's menu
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


def open_panel(page, server, bid, rid):
    page.goto(f"{server}/admin#/book/{bid}")
    row = page.locator(f'#rl li[data-id="{rid}"]')
    row.locator("button.more").click()
    row.locator("button.mb").click()
    panel = row.locator(".mbp")
    panel.wait_for()
    return row, panel


def set_stars(panel, stars):
    """Click the half of a star that gives `stars` (the right half of the 4th star is 4)."""
    slider = panel.locator(".stars.big")
    box = slider.bounding_box()
    slider.click(position={"x": box["width"] * (stars / 5 - 0.02), "y": box["height"] / 2})


def test_mark_made_before(server, page, fresh):
    bid, (rid, _) = fresh
    row, panel = open_panel(page, server, bid, rid)
    save = panel.get_by_role("button", name="Save")
    assert save.is_disabled()                               # a range is required
    panel.get_by_role("button", name="2–5 yrs").click()
    assert panel.get_by_role("button", name="2–5 yrs").get_attribute("aria-pressed") == "true"
    set_stars(panel, 4)
    assert "4" in panel.locator(".ratev").inner_text()
    save.click()
    panel.locator(".mbl", has_text="2–5 yrs ago · 4★").wait_for()
    text = " ".join(row.locator(".extra").inner_text().split())
    assert "made 1× · last 2–5 yrs ago · 8/10" in text, text
    assert row.get_attribute("data-made") == "1"
    # The form is cleared and the panel stays open.
    assert panel.is_visible() and save.is_disabled()
    assert panel.locator('.mbc button[aria-pressed="true"]').count() == 0
    assert panel.locator(".ratev").inner_text() == "Not rated"
    assert [(e["bucket"], e["stars"]) for e in entries_of(rid)] == [("2_5_years", 4)]


def test_double_save_adds_one(server, page, fresh):
    bid, (rid, _) = fresh
    row, panel = open_panel(page, server, bid, rid)
    panel.get_by_role("button", name="Past year").click()
    panel.get_by_role("button", name="Save").dblclick()
    panel.locator(".mbl", has_text="in the past year").wait_for()
    page.wait_for_timeout(400)                              # a second request, if any, has landed by now
    assert len(entries_of(rid)) == 1
    assert panel.locator(".mbl .mbe").count() == 1


def test_remove(server, page, book):
    bid, rid = book
    row, panel = open_panel(page, server, bid, rid)
    entry = panel.locator(".mbl .mbe")
    entry.wait_for()
    assert " ".join(entry.inner_text().split()).startswith(f"{RANGE} · 3½★")
    entry.get_by_role("button", name="Remove").click()
    entry.wait_for(state="detached")
    assert row.locator(".extra").count() == 0               # no cookings left: no made line
    assert row.get_attribute("data-made") == "0"
    assert entries_of(rid) == []


def test_one_panel_open(server, page, fresh):
    bid, (first, second) = fresh
    row1, _ = open_panel(page, server, bid, first)
    row2 = page.locator(f'#rl li[data-id="{second}"]')
    row2.locator("button.more").click()
    row2.locator("button.mb").click()
    row2.locator(".mbp").wait_for()
    assert page.locator(".mbp").count() == 1
    assert row1.locator("button.mb").get_attribute("aria-expanded") == "false"
    row2.locator("button.more").click()
    row2.locator("button.mb").click()                      # the same button again closes it
    assert page.locator(".mbp").count() == 0


def test_cancel_closes(server, page, fresh):
    bid, (rid, _) = fresh
    row, panel = open_panel(page, server, bid, rid)
    panel.get_by_role("button", name="Don't know").click()
    panel.get_by_role("button", name="Cancel").click()
    assert page.locator(".mbp").count() == 0
    assert entries_of(rid) == []


def test_recipe_deleted_meanwhile(server, page, fresh):
    bid, (rid, _) = fresh
    row, panel = open_panel(page, server, bid, rid)
    assert A.app.test_client().delete(f"/admin/api/recipes/{rid}").status_code < 300
    panel.get_by_role("button", name="10+ yrs").click()
    panel.get_by_role("button", name="Save").click()
    toast = page.locator("#toast.show")
    toast.wait_for()
    assert "deleted" in toast.inner_text(), toast.inner_text()
    assert "Request failed" not in toast.inner_text()


def test_panel_controls_are_44px_on_a_phone(server, browser, book):
    bid, rid = book
    pg = browser.new_page(viewport={"width": 360, "height": 780}, is_mobile=True, has_touch=True)
    try:
        pg.goto(f"{server}/admin#/book/{bid}")
        pg.locator(f'#rl li[data-id="{rid}"] button.more').click()
        pg.locator(f'#rl li[data-id="{rid}"] button.mb').click()
        pg.locator(".mbp .mbe").wait_for()
        small = pg.evaluate("""() => [...document.querySelectorAll('.mbp button:not([hidden]), .mbp [role=slider]')]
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
