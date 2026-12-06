"""Browser checks for wanted books in static/app.js: Add with "Don't own it yet", the Wanted tab,
staying off the catalog, and Bought it. Skipped when Playwright or Chromium isn't installed."""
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
    pg.close()


def add_wanted(title, **cols):
    con = A.connect()
    fields = {"title": title, "status": "wanted", **cols}
    bid = con.execute(f"INSERT INTO books({','.join(fields)}) VALUES ({','.join('?' * len(fields))})",
                      list(fields.values())).lastrowid
    A.reindex_book(con, bid)
    con.commit()
    con.close()
    return bid


def test_add_wanted_then_see_it_and_buy_it(server, page):
    page.goto(f"{server}/admin#/add")
    page.fill("#bf input[name=title]", "Browser Wanted Book")
    assert not page.is_visible("#want-fields")
    page.check("#dont-own")
    assert page.is_visible("#want-fields") and not page.is_visible("#loc-pick")
    page.fill("#bf input[name=release_date]", "2099-05")
    page.fill("#bf input[name=price]", "35")
    page.click("#save")
    page.wait_for_url("**#/book/*")
    page.locator("#bought").wait_for()

    page.goto(f"{server}/admin#/wanted")
    page.locator("#wanted-coming", has_text="Browser Wanted Book").wait_for()
    assert "May 2099" in page.inner_text("#wanted-coming") and "$35.00" in page.inner_text("#wanted-coming")

    page.goto(f"{server}/admin#/?q=browser wanted")
    page.locator("#wanted-list").wait_for(state="detached")  # a hash change renders after goto returns
    page.wait_for_load_state("networkidle")
    assert "Browser Wanted Book" not in page.inner_text("#view")

    page.goto(f"{server}/admin#/wanted")
    page.click("#wanted-coming a:has-text('Browser Wanted Book')")
    page.click("#bought")
    page.click("dialog button.primary")
    page.locator("#toast", has_text="On the shelf").wait_for()
    assert not page.is_visible("#bought")
    page.goto(f"{server}/admin#/?q=browser wanted")
    page.locator("#view", has_text="Browser Wanted Book").wait_for()
    assert page.errors == []


def test_wanted_screen_groups_sorts_and_links_safely(server, page):
    add_wanted("Ui Out Now Book", release_date="2001-01", price_cents=2450, price_currency="EUR", want_priority=2)
    add_wanted("Ui Junk Link Book", buy_url="javascript:alert(1)", want_priority=1)
    add_wanted("Ui Linked Book", buy_url="https://publisher.example/b", want_priority=3)
    page.goto(f"{server}/admin#/")
    tabs = page.locator("#nav a").all_inner_texts()
    assert tabs == ["Catalog", "Photos", "Cook", "Add", "Wanted", "Stats", "More"]
    page.click("#nav a[href='#/wanted']")
    page.locator("#nav a.on", has_text="Wanted").wait_for()  # the tab shows where you are
    out = page.locator("#wanted-out")
    out.locator("text=Ui Out Now Book").wait_for()
    assert "€24.50" in out.inner_text()
    assert page.locator("#wanted-out a[href^='javascript']").count() == 0
    link = page.locator("#wanted-out a.buy").first
    assert link.get_attribute("href") == "https://publisher.example/b" and link.get_attribute("rel") == "noopener noreferrer"
    titles = [t for t in page.locator("#wanted-out .wtitle").all_inner_texts() if t.startswith("Ui ")]
    assert titles == ["Ui Junk Link Book", "Ui Out Now Book", "Ui Linked Book"]  # priority 1, 2, 3
    page.select_option("#wanted-sort", "added")
    titles = [t for t in page.locator("#wanted-out .wtitle").all_inner_texts() if t.startswith("Ui ")]
    assert titles == ["Ui Linked Book", "Ui Junk Link Book", "Ui Out Now Book"]  # newest first
    page.reload()
    page.locator("#wanted-out .wtitle").first.wait_for()
    assert page.input_value("#wanted-sort") == "added"  # remembered in this browser
    assert page.errors == []


def test_no_wanted_tab_or_panel_where_it_does_not_belong(server, page):
    page.goto(f"{server}/#/")
    page.locator("#nav a").first.wait_for()
    assert "Wanted" not in page.locator("#nav").inner_text()  # the public view
    page.goto(f"{server}/admin#/more")
    page.locator("#nav a.on", has_text="More").wait_for()
    page.wait_for_load_state("networkidle")
    assert page.locator("#view a[href='#/wanted']").count() == 0  # the tab replaces the More panel


# ---------- price watch, part 1: the target price fields and the price box, at 412 px ----------

WATCH = """
window.__csp = [];
document.addEventListener("securitypolicyviolation",
  (e) => window.__csp.push(`${e.effectiveDirective} blocked ${e.blockedURI || "inline"}`));
"""


@pytest.fixture()
def phone(browser):
    pg = browser.new_page(viewport={"width": 412, "height": 900})
    pg.set_default_timeout(8000)
    pg.add_init_script(WATCH)
    pg.errors, pg.console = [], []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.console.append(m.text) if m.type in ("error", "warning") else None)
    yield pg
    pg.close()


def no_sideways_scroll(pg):
    return pg.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def assert_clean(pg):
    assert pg.evaluate("window.__csp") == []
    assert pg.errors == [] and pg.console == []


def test_target_fields_and_price_box(server, phone):
    pg = phone
    pg.goto(f"{server}/admin#/add")
    pg.fill("#bf input[name=title]", "Phone Target Book")
    pg.check("#dont-own")
    assert pg.is_visible("#bf input[name=target_price]")
    assert "Leave blank to keep it on the list without watching eBay." in pg.inner_text("#target-hint")
    assert "US $" in pg.inner_text("#want-fields")
    # no ISBN: the switch is off and says why
    ed = pg.locator("#bf input[name=exact_edition]")
    assert ed.is_disabled() and not ed.is_checked()
    assert pg.inner_text("#edition-hint") == "Needs an ISBN"
    assert pg.locator("#bf label.edition").bounding_box()["height"] >= 44
    # typing an ISBN enables it and names it in the hint
    pg.fill("#bf input[name=isbn]", "9780141439518")
    assert ed.is_enabled()
    assert pg.inner_text("#edition-hint") == "Only listings for ISBN 9780141439518"
    ed.check()
    pg.fill("#bf input[name=release_date]", "2099-05")
    pg.fill("#bf input[name=target_price]", "$20")
    assert no_sideways_scroll(pg)
    pg.click("#save")
    pg.wait_for_url("**#/book/*")
    pg.locator("#bought").wait_for()
    detail = pg.locator(".book dd .pbox")
    assert detail.inner_text() == "Target $20.00 · watched from May 2099"
    assert detail.get_attribute("data-state") == "unreleased"

    # the list: an unreleased book, a released one, one without a target
    add_wanted("Phone Out Book", release_date="2001-01", target_cents=1999)
    add_wanted("Phone No Target Book", release_date="2001-01")
    pg.goto(f"{server}/admin#/wanted")
    pg.locator("#wanted-out .wtitle", has_text="Phone Out Book").wait_for()
    coming = pg.locator("#wanted-coming li", has_text="Phone Target Book")
    assert coming.locator(".pbox").inner_text() == "Target $20.00 · watched from May 2099"
    out = pg.locator("#wanted-out li", has_text="Phone Out Book")
    assert out.locator(".pbox").inner_text() == "Target $19.99 · not checked yet"
    assert out.locator(".pbox").get_attribute("data-state") == "unchecked"
    assert pg.locator("#wanted-out li", has_text="Phone No Target Book").locator(".pbox").count() == 0
    assert no_sideways_scroll(pg)

    # editing: the saved values come back, clearing the ISBN switches the edition off and clearing the target removes the box
    pg.click("#wanted-coming a:has-text('Phone Target Book')")
    pg.locator("a.btn", has_text="Edit book").click()
    pg.locator("#bf input[name=target_price]").wait_for()
    assert pg.input_value("#bf input[name=target_price]") == "20.00"
    assert pg.locator("#bf input[name=exact_edition]").is_checked()
    assert no_sideways_scroll(pg)
    pg.fill("#bf input[name=isbn]", "")
    assert pg.locator("#bf input[name=exact_edition]").is_disabled() and not pg.locator("#bf input[name=exact_edition]").is_checked()
    pg.fill("#bf input[name=target_price]", "")
    pg.click("#save")
    pg.wait_for_url("**#/book/*")
    pg.locator("#bought").wait_for()
    assert pg.locator(".book dd .pbox").count() == 0
    con = A.connect()
    row = con.execute("SELECT target_cents, exact_edition, isbn FROM books WHERE title='Phone Target Book'").fetchone()
    con.close()
    assert tuple(row) == (None, 0, None)
    assert_clean(pg)


def test_target_does_not_appear_on_an_owned_book_form(server, phone):
    pg = phone
    pg.goto(f"{server}/admin#/add")
    pg.fill("#bf input[name=title]", "Phone Owned Book")
    assert not pg.is_visible("#bf input[name=target_price]")  # the Want to buy fieldset stays hidden
    pg.click("#save")
    pg.wait_for_url("**#/book/*")
    pg.locator(".book h1", has_text="Phone Owned Book").wait_for()
    con = A.connect()
    row = con.execute("SELECT target_cents, exact_edition FROM books WHERE title='Phone Owned Book'").fetchone()
    con.close()
    assert tuple(row) == (None, 0)
    assert_clean(pg)
