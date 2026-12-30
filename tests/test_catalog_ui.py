"""Browser checks for the catalog (static/app.js): going back keeps your place, covers are shown whole, the letter ranges
jump through the books on a phone or tablet, and a search puts the dishes named for it first. Skipped when Playwright
or Chromium isn't installed (CI's ui-tests job runs it)."""
import io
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
WIDE = "Zanthor Wide Cover"


@pytest.fixture(scope="module")
def server():
    from PIL import Image
    from werkzeug.serving import make_server

    con = A.connect()
    buf = io.BytesIO()
    Image.new("RGB", (240, 300), "#456").save(buf, "JPEG")
    (A.COVER_DIR / "wide-test.jpg").write_bytes(buf.getvalue())
    con.execute("INSERT INTO books(title, cover) VALUES (?, 'wide-test.jpg')", (WIDE,))
    # Two books: dishes named for the search, and one that only a tag finds. The second has no page numbers.
    tag = con.execute("INSERT INTO ingredients(name) VALUES ('Quillfruit')").lastrowid
    for title, page in (("Aardvark Suppers", "12"), ("Basic Unpaged Dinners", None)):
        bid = con.execute("INSERT INTO books(title) VALUES (?)", (title,)).lastrowid
        soup = con.execute("INSERT INTO recipes(book_id, name, page) VALUES (?,?,?)", (bid, "Plain Tuesday soup with nothing much in it", page and "3")).lastrowid
        con.execute("INSERT INTO recipe_ingredients(recipe_id, ingredient_id) VALUES (?,?)", (soup, tag))
        con.executemany("INSERT INTO recipes(book_id, name, page) VALUES (?,?,?)",
                        [(bid, f"Quillfruit and barley pot number {i}", page) for i in range(40)])
    con.commit()
    con.close()
    assert A.app.test_client().post("/admin/api/books", json={"title": "The Quillfruit Companion"}).status_code < 300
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


def opened(browser, server, size, path="/"):
    pg = browser.new_page(viewport={"width": size[0], "height": size[1]})
    pg.set_default_timeout(8000)
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.goto(server + path)
    pg.locator(".card").first.wait_for()
    return pg


PHONE, TABLET, DESKTOP = (360, 780), (1024, 768), (1440, 900)


@pytest.fixture(params=[PHONE, TABLET, DESKTOP], ids=["phone", "tablet", "desktop"])
def page(browser, server, request):
    pg = opened(browser, server, request.param)
    yield pg
    pg.close()
    assert not pg.errors, pg.errors


@pytest.fixture(params=[PHONE, TABLET], ids=["phone", "tablet"])
def touch(browser, server, request):
    pg = opened(browser, server, request.param)
    yield pg
    pg.close()
    assert not pg.errors, pg.errors


def top(loc):
    return loc.evaluate("(e) => e.getBoundingClientRect().top")


def search(page, text):
    page.fill("#q", text)
    page.locator("#recipes .idx").first.wait_for()


@pytest.mark.parametrize("how", ["browser", "link"])
def test_coming_back_from_a_book_keeps_your_place(page, how):
    card = page.locator(".card").nth(90)
    href = card.get_attribute("href")
    card.scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    was = top(card)
    assert page.evaluate("scrollY") > 1000
    card.click()
    page.locator(".bh").wait_for()
    if how == "browser":
        page.go_back()
    else:
        page.locator("a.back", has_text="All books").click()
    card = page.locator(f".card[href='{href}']")
    card.wait_for()
    page.wait_for_timeout(400)
    assert abs(top(card) - was) <= 2


def test_coming_back_from_a_search_result_keeps_the_longer_list(page):
    search(page, "quillfruit")
    page.click("#more")
    row = page.locator("#recipes .cov").nth(70)
    row.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    was, n = top(row), page.locator("#recipes .cov").count()
    row.click()
    page.locator(".bh").wait_for()
    page.go_back()
    page.locator("#recipes .cov").nth(70).wait_for()
    page.wait_for_timeout(400)
    assert page.locator("#recipes .cov").count() == n > 60
    assert abs(top(page.locator("#recipes .cov").nth(70)) - was) <= 2


def test_another_page_in_between_starts_at_the_top(page):
    page.locator(".card").nth(90).click()
    page.locator(".bh").wait_for()
    page.evaluate("location.hash = '#/photos'")
    page.get_by_role("heading", name="What we've cooked").wait_for()
    page.evaluate("location.hash = '#/'")
    page.locator(".card").first.wait_for()
    page.wait_for_timeout(300)
    assert page.evaluate("scrollY") == 0


def test_a_search_starts_at_the_top(page):
    page.evaluate("scrollTo(0, 3000)")
    page.wait_for_timeout(200)
    search(page, "quillfruit")
    assert page.evaluate("scrollY") == 0


def test_covers_are_whole_and_stand_on_one_line(page):
    img = page.locator(".card", has_text=WIDE).locator("img")
    img.scroll_into_view_if_needed()
    page.wait_for_timeout(500)
    box = img.bounding_box()
    assert abs(box["width"] / box["height"] - 240 / 300) < .02
    page.evaluate("scrollTo(0, 0)")
    page.wait_for_timeout(300)
    drawn = page.locator(".card .cover.ph").first.bounding_box()       # a book without a picture has a drawn cover
    assert abs(drawn["width"] / drawn["height"] - 2 / 3) < .02 and drawn["width"] > 60
    gaps = page.evaluate("""() => [...document.querySelectorAll('.card')].filter((c) => { const r = c.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight; })
      .map((c) => Math.round(c.querySelector('.stage').getBoundingClientRect().bottom - c.querySelector('.cover').getBoundingClientRect().bottom))""")
    assert len(set(gaps)) == 1, gaps


def test_named_dishes_come_first_and_the_rest_are_kept(page):
    search(page, "quillfruit")
    assert page.locator("#summary").inner_text().startswith("82 recipes in 2 books")
    page.click("#more")
    page.locator("h2", has_text="Other matches").wait_for()
    got = page.locator("#recipes .cov").all_inner_texts()
    assert len(got) == 82
    assert all("Quillfruit" in x for x in got[:80]) and all("Tuesday" in x for x in got[80:])
    assert page.locator("h2", has_text="Other matches").inner_text().split() == ["Other", "matches", "2"]


def test_matching_books_are_one_tap_away(page):
    search(page, "quillfruit")
    page.get_by_role("button", name="1 matching book").click()
    page.wait_for_timeout(300)
    book = page.locator(".card", has_text="The Quillfruit Companion")
    assert 0 < top(book) < page.viewport_size["height"]


def test_names_without_pages_use_the_whole_row(page):
    search(page, "quillfruit barley")
    row = page.locator(".rlist.nopg li").first
    row.scroll_into_view_if_needed()
    assert row.locator(".rn").bounding_box()["width"] > row.bounding_box()["width"] * .8


@pytest.mark.parametrize("sort", ["author", "title"])
def test_letter_ranges_jump_through_the_books(touch, sort):
    if sort == "title":
        touch.select_option("#sort", "title")
        touch.get_by_role("navigation", name="Jump to a title").wait_for()
    buttons = touch.locator("#az button")
    labels = buttons.all_inner_texts()
    ends = "".join(x.replace("–", "") for x in labels)
    assert len(labels) >= 6 and list(ends) == sorted(ends), labels       # the same order as the server's
    assert all(b.bounding_box()["width"] >= 44 and b.bounding_box()["height"] >= 44 for b in buttons.all())
    assert touch.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for i in (len(labels) // 2, 2):
        buttons.nth(i).click()
        touch.wait_for_timeout(500)
        name = touch.evaluate("""(sort) => { const y = document.querySelector('.strip').getBoundingClientRect().bottom;
          const row = [...document.querySelectorAll('.card')].filter((c) => { const t = c.getBoundingClientRect().top; return t >= y && t < y + 20; });
          return row.map((c) => sort === 'title' ? c.querySelector('.ttl').textContent.replace(/^(the|a|an) /i, '') : c.querySelector('.by').textContent.split(', ')[0].split(' ').pop()); }""", sort)
        assert any(n.upper().startswith(labels[i][0]) for n in name), (labels[i], name)
        assert buttons.nth(i).get_attribute("aria-current") == "true"
    touch.evaluate("scrollTo(0, 0)")
    touch.wait_for_timeout(300)
    assert buttons.first.get_attribute("aria-current") == "true"


def test_letter_ranges_only_where_they_help(browser, server, touch):
    touch.select_option("#sort", "added")
    touch.locator("#az").wait_for(state="hidden")
    search(touch, "quillfruit")
    assert not touch.locator("#az").is_visible()
    wide = opened(browser, server, DESKTOP)
    assert not wide.locator("#az").is_visible()
    wide.set_viewport_size({"width": 1024, "height": 768})      # a tablet turned, or a window made narrower
    wide.locator("#az button").first.wait_for()
    wide.close()


def test_a_loaned_books_badge_stays_on_its_card(browser, server):
    con = A.connect()
    con.execute("INSERT INTO books(title, status, loaned_to) VALUES ('Zz Lent Book', 'loaned', 'Jordan Longsurname-Example')")
    con.commit()
    con.close()
    pg = opened(browser, server, PHONE, "/admin#/")
    card = pg.locator(".card", has_text="Zz Lent Book")
    card.scroll_into_view_if_needed()
    badge, stage = card.locator(".away").bounding_box(), card.locator(".stage").bounding_box()
    assert badge["x"] >= stage["x"] and badge["x"] + badge["width"] <= stage["x"] + stage["width"]
    pg.close()
