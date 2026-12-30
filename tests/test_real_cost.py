"""End to end calculation of the real cost page."""

import sys
from pathlib import Path

import dash
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pages import the_real_cost as rc


@pytest.fixture
def callbacks(monkeypatch):
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    captured = {}
    original = app.callback

    def capture(*args, **kwargs):
        register = original(*args, **kwargs)

        def keep(func):
            captured[func.__name__] = func
            return register(func)
        return keep

    monkeypatch.setattr(app, "callback", capture)
    rc.register_callbacks(app)

    class Ctx:
        triggered_id = "recalc-btn"
    monkeypatch.setattr(rc, "ctx", Ctx)
    return captured


def _text(node):
    if node is None:
        return ""
    if isinstance(node, (str, int, float)):
        return str(node)
    if isinstance(node, (list, tuple)):
        return " ".join(_text(n) for n in node)
    return _text(getattr(node, "children", ""))


def _calculate(callbacks, age, growth, cost=1000):
    return _text(callbacks["calculate_real_cost"](1, 1, "Rad", cost, age, growth, "de"))


def test_ten_years_at_ten_percent(callbacks):
    text = _calculate(callbacks, 70, 10)
    assert "2.594 €" in text and "1.594 €" in text     # 1,000 x 1.1^10


def test_zero_growth_stays_zero(callbacks):
    text = _calculate(callbacks, 70, 0)
    assert "bei 0% Wachstum" in text
    assert "1.967 €" not in text, "0 % must not turn into the default of 7 %"
    assert "1,0×" in text


def test_empty_fields_use_the_defaults(callbacks):
    assert "in 55 Jahren bei 7% Wachstum" in _calculate(callbacks, None, None)


def test_the_growth_rate_is_written_the_german_way(callbacks):
    assert "bei 7,5% Wachstum" in _calculate(callbacks, 70, 7.5)


@pytest.mark.parametrize("lang, name", [("de", "Solaranlage"), ("en", "Solar Panels")])
def test_a_preset_fills_in_its_name_in_the_page_language(callbacks, lang, name):
    index = next(i for i, o in enumerate(rc.PRESET_OPTIONS) if o["i18n"] == "rc.solar")
    rc.ctx.triggered_id = {"type": "preset-card", "index": index}
    clicks = [0] * len(rc.PRESET_OPTIONS)
    clicks[index] = 1
    assert callbacks["fill_from_preset"](clicks, lang) == (name, 12_000)
