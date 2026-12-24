"""The theme switch: System follows the device, Light and Dark override it and are remembered in the browser. Skipped
when Playwright or Chromium isn't installed."""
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

LIGHT, DARK = "rgb(42, 37, 32)", "rgb(236, 230, 220)"   # --ink in each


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
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, color_scheme="light")
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    yield pg
    assert not pg.errors, pg.errors
    ctx.close()


def ink(page):
    return page.evaluate("getComputedStyle(document.body).color")


def pick(page, name):
    page.locator(".rail .themes").get_by_role("button", name=name).click()


def test_system_follows_the_device(server, page):
    page.goto(server)
    page.locator(".rail .themes").wait_for()
    assert ink(page) == LIGHT
    page.emulate_media(color_scheme="dark")
    page.wait_for_function("(c) => getComputedStyle(document.body).color === c", arg=DARK)   # the event comes a frame later
    assert page.locator('.rail .themes [aria-pressed="true"]').inner_text() == "System"


def test_a_pick_overrides_the_device_and_is_remembered(server, page):
    page.goto(server)
    pick(page, "Dark")
    assert ink(page) == DARK
    assert page.evaluate("[...document.querySelectorAll('meta[name=theme-color]')].every((m) => m.content === '#1c1a17')")
    page.reload(wait_until="commit")
    page.wait_for_function("document.body")
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"   # set before the page is drawn
    page.locator(".rail .themes").wait_for()
    assert page.locator('.rail .themes [aria-pressed="true"]').inner_text() == "Dark"
    pick(page, "Light")
    page.emulate_media(color_scheme="dark")
    assert ink(page) == LIGHT
    pick(page, "System")
    assert ink(page) == DARK and page.evaluate("localStorage.getItem('theme')") is None


def test_more_has_the_switch_and_both_stay_in_step(server, page):
    page.goto(f"{server}/admin#/more")
    page.locator("#view .themes").get_by_role("button", name="Dark").click()
    assert ink(page) == DARK
    assert page.locator('.themes [aria-pressed="true"]').all_inner_texts() == ["Dark", "Dark"]


def test_print_is_black_on_white_in_dark(server, page):
    page.goto(server)
    pick(page, "Dark")
    page.emulate_media(media="print")
    assert ink(page) == "rgb(0, 0, 0)"
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(255, 255, 255)"


def test_without_storage_it_still_works(server, page):
    page.add_init_script("Object.defineProperty(window, 'localStorage', { get() { throw new Error('refused'); } })")
    page.goto(server)
    pick(page, "Dark")
    assert ink(page) == DARK
