"""Layout mistakes on the editor's pages that only a real browser shows: a control drawn over another one, and a chart
whose bars don't match its numbers. Skipped when Playwright or Chromium isn't installed (CI's ui-tests job runs it)."""
import os
import tempfile
import threading
from datetime import date
from pathlib import Path

import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
import sys  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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


@pytest.mark.parametrize("width", [360, 820, 1024, 1440])
def test_recipe_editor_rows_do_not_overlap(browser, server, width):
    uid = A.app.test_client().post("/admin/api/house/recipes", json={
        "name": f"Layout ragù {width}", "ingredients": [{"quantity_text": "500", "unit": "g", "item": "beef", "prep_note": "cubed"}],
        "steps": [{"text": "Brown the beef.", "timer_minutes": 10}]}).json["uid"]
    page = browser.new_page(viewport={"width": width, "height": 900})
    try:
        page.goto(f"{server}/admin#/recipe/{uid}/edit")
        page.locator("#ing-rows .ectl button").first.wait_for()
        clashes = page.evaluate("""() => [...document.querySelectorAll('.erow')].flatMap((row) => {
          const label = row.querySelector('label.chk'), out = [];
          const parts = [...row.querySelectorAll('input:not([type=checkbox]), textarea, .ectl button')].map((el) => [el.getAttribute('aria-label'), el.getBoundingClientRect()]);
          if (label) { const r = document.createRange(); r.selectNodeContents(label); parts.push(['optional', r.getBoundingClientRect()]); }
          const edge = row.getBoundingClientRect().right + .5;
          parts.forEach(([a, p], i) => { if (p.right > edge) out.push(`${a} leaves the row`);
            parts.slice(i + 1).forEach(([b, q]) => { if (p.left < q.right - .5 && q.left < p.right - .5 && p.top < q.bottom - .5 && q.top < p.bottom - .5) out.push(`${a} over ${b}`); }); });
          return out; })""")
        assert not clashes, clashes
    finally:
        page.close()


@pytest.mark.parametrize("width", [360, 1440])
def test_monthly_bars_match_their_numbers(browser, server, width):
    page = browser.new_page(viewport={"width": width, "height": 900})

    def add(name, change):
        def answer(route):
            got = route.fetch()
            route.fulfill(json={**got.json(), **change})
        page.route(name, answer)

    this_year = date.today().year
    add("**/admin/api/dinnerlog*", {"available": True, "meals": 1, "recipe_matched": 0, "linked": 0, "book_only": 1, "unmatched_titles": []})
    add("**/admin/api/stats", {"months": [{"m": f"{y}-{m:02d}", "n": m} for y in (this_year - 1, this_year) for m in range(1, 13)]})
    try:
        page.goto(f"{server}/admin#/stats")
        page.locator(".vb").first.wait_for()
        bars = page.evaluate("() => [...document.querySelectorAll('.vb')].map((b) => [+b.querySelector('.vv').textContent, b.querySelector('.vf').getBoundingClientRect().height])")
        assert sorted(n for n, _ in bars) == list(range(1, 13))
        tallest = max(h for _, h in bars)
        assert tallest > 60
        for n, h in bars:
            assert abs(h - tallest * n / 12) < 1, bars
    finally:
        page.close()
