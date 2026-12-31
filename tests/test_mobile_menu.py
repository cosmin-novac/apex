"""The menu and the page switch do not wait for the server.

Dash holds a callback back while another one that writes to its inputs is
running. A server callback that writes the address therefore delayed every page
switch until the server had answered, and with it the menu on a phone.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import main

CALLBACKS = main.app._callback_list


def _writing(target):
    return [c for c in CALLBACKS if target in c["output"]]


def test_everything_that_writes_the_address_runs_in_the_browser():
    writers = _writing("url.pathname")
    assert writers
    assert all(c["clientside_function"] for c in writers)


def test_the_page_switch_and_the_menu_highlight_run_in_the_browser():
    for target in ("page-wrap-home.style", "compare-link.active"):
        (callback,) = _writing(target)
        assert callback["clientside_function"], target


def test_the_menu_button_works_without_dash():
    used = {i["id"] for c in CALLBACKS for i in c["inputs"]}
    assert not used & {"mobile-menu-btn", "mobile-overlay"}
    script = (ROOT / "assets" / "mobile_menu.js").read_text()
    assert "#mobile-menu-btn" in script and "#mobile-overlay" in script


def test_pages_are_built_ahead_only_through_the_screen_width_check():
    (mount,) = _writing("page-wrap-home.children")
    ids = [i["id"] for i in mount["inputs"]]
    assert "prefetch-tick" in ids and "page-prefetch" not in ids
    (tick,) = _writing("prefetch-tick.data")
    assert tick["clientside_function"]
