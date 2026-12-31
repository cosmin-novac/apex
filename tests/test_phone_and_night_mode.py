"""The phone layout, the swipe that opens the menu, and night mode."""

import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import main
from components.i18n import t

ASSETS = ROOT / "assets"
MOBILE = (ASSETS / "style_mobile.css").read_text()
NIGHT = (ASSETS / "style_night.css").read_text()


# ── The style sheets ─────────────────────────────────────────────────────

def test_phone_and_night_rules_are_loaded_after_the_desktop_rules():
    """With the same selector the later file wins. The phone rules inside
    style.css lost to desktop rules further down in it."""
    page = main.server.test_client().get("/").get_data(as_text=True)
    order = [page.index(f"/assets/{name}")
             for name in ("style.css", "style_mobile.css", "style_night.css")]
    assert order == sorted(order)


def test_night_rules_never_reach_the_day():
    css = re.sub(r"/\*.*?\*/", "", NIGHT, flags=re.S)
    for selectors in re.findall(r"([^{}]+)\{", css):
        for selector in re.split(r",(?![^\[(]*[\])])", selectors):
            assert "body.theme-night" in selector, selector.strip()


def test_the_night_class_is_set_before_the_scripts_load():
    page = main.server.test_client().get("/").get_data(as_text=True)
    assert page.index('classList.add("theme-night")') < page.index("_dash-component-suites")


# ── Securities on a phone ────────────────────────────────────────────────

def _securities_table():
    (callback,) = [c for key, c in main.app.callback_map.items()
                   if key == "securities-table-container.children"]
    build = callback["callback"].__wrapped__
    row = {"name": "Core MSCI World", "isin": "IE00B4L5Y983", "type": "ETF", "qty": 5.0,
           "avg_buy": 100.0, "value": 750.0, "profit": 250.0, "profit_pct": 50.0,
           "dividends": 3.2, "allocation": 75.0}
    other = dict(row, name="Tesla", isin="US88160R1014", dividends=0)
    return build([row, other], {"col": "value", "asc": False}, "de", "MAX")


def test_every_figure_of_a_security_has_a_place_on_a_phone():
    table = _securities_table()
    first, second = table.children[1].children
    for cell in first.children:
        (place,) = re.findall(r"sec-c-(\w+)", cell.className)
        assert f"grid-area: {place}" in MOBILE, place
    by_place = {re.search(r"sec-c-(\w+)", c.className).group(1): c for c in first.children}
    assert by_place["value"].children == "750,00 €"
    assert by_place["pct"].children == "50,00 %"
    assert getattr(by_place["div"], "data-label") == t("pa.div", "de")
    assert getattr(by_place["alloc"], "data-label") == t("pa.alloc", "de")
    empty = next(c for c in second.children if "sec-c-div" in c.className)
    assert "is-empty" in empty.className


# ── The swipe, in a real browser ─────────────────────────────────────────

PAGE = """<!DOCTYPE html><meta name="viewport" content="width=device-width">
<body style="margin:0;height:2000px">
<div id="wide" style="overflow-x:auto;height:100px"><div style="width:900px;height:80px">x</div></div>
<div class="rc-slider" style="height:100px">x</div>
</body>"""


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        preset = "/opt/pw-browsers/chromium"
        options = {"executable_path": preset} if os.path.exists(preset) else {}
        try:
            chromium = p.chromium.launch(**options)
        except sync_api.Error as exc:
            pytest.skip(f"no browser here: {str(exc)[:80]}")
        yield chromium
        chromium.close()


@pytest.fixture
def phone(browser):
    """A fresh page for each test, because a swipe can leave it scrolled."""
    context = browser.new_context(viewport={"width": 390, "height": 844},
                                  has_touch=True, is_mobile=True)
    page = context.new_page()
    page.set_content(PAGE)
    page.add_script_tag(path=str(ASSETS / "mobile_menu.js"))
    yield page, context.new_cdp_session(page)
    context.close()


def _swipe_opens(phone, start, end):
    page, touch = phone

    def send(kind, *point):
        touch.send("Input.dispatchTouchEvent", {
            "type": kind, "touchPoints": [{"x": point[0], "y": point[1]}] if point else []})

    send("touchStart", *start)
    for i in range(1, 9):
        send("touchMove", *(a + (b - a) * i / 8 for a, b in zip(start, end)))
    send("touchEnd")
    return page.evaluate("document.body.classList.contains('sidebar-open')")


@pytest.mark.parametrize("start, end, opens", [
    ((150, 600), (300, 610), True),      # to the right, from the middle
    ((300, 600), (120, 600), False),     # to the left
    ((200, 600), (215, 300), False),     # scrolling
    ((100, 500), (200, 600), False),     # neither one nor the other
    ((200, 600), (235, 600), False),     # too short to mean it
    ((100, 150), (300, 150), False),     # on a slider, which moves its handle
])
def test_a_swipe_to_the_right_opens_the_menu(phone, start, end, opens):
    assert _swipe_opens(phone, start, end) is opens


def test_a_table_goes_back_before_the_menu_opens(phone):
    page, _touch = phone
    page.evaluate("document.getElementById('wide').scrollLeft = 200")
    assert not _swipe_opens(phone, (100, 40), (250, 40))
    page.evaluate("document.getElementById('wide').scrollLeft = 0")
    assert _swipe_opens(phone, (100, 40), (250, 40))
