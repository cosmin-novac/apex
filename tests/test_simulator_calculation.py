"""End to end calculations of the investment simulator."""

import sys
import types
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dash
from pages import portfolio_sim
from pages.portfolio_sim import simulate_portfolio, sp500_annual_returns


def _run(monkeypatch, triggered="run-simulation-btn", **changes):
    """Press Run with the given form values and return the callback's answer."""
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
    portfolio_sim.register_callbacks(app)
    monkeypatch.setattr(portfolio_sim, "ctx", types.SimpleNamespace(triggered_id=triggered))
    form = dict(n_clicks=1, n_clicks_mc=None, current_value=100_000, growth_rate=10,
                monthly_deposit=0, wtype="fixed", withdrawal=11_000, min_withdrawal=0,
                time_frame="custom", years=2, sp500_year=2020, tax_rate=25,
                tax_method="FIFO", volatility=15, mc_samples=50, lang_data="de")
    form.update(changes)
    return captured["run_simulation"](**form)


def _error_text(result):
    return result[3].children[1] if result[3] else ""


def test_two_years_with_withdrawal_and_tax_worked_out_by_hand(monkeypatch):
    """100,000 € grow by 10 % to 110,000 €, of which 10,000 € are gain.

    11,000 € are withdrawn. A gain share of 1/11 is taxed at 25 %: 250 €.
    11,250 of 110,000 € were sold, so the same share of the cost basis goes.
    """
    rows = _run(monkeypatch)[1]
    assert rows[0]["Taxes Paid"] == 250.0
    assert rows[0]["Ending Value"] == 98_750.0
    basis = 100_000 * (1 - 11_250 / 110_000)
    assert rows[0]["Cost Basis"] == round(basis, 2) == 89_772.73

    value = 98_750 * 1.10
    tax = 11_000 * (value - basis) / value * 0.25
    assert rows[1]["Taxes Paid"] == round(tax, 2)
    assert rows[1]["Ending Value"] == round(value - 11_000 - tax, 2)


@pytest.mark.parametrize("lang, decimal, group, symbol", [
    ("de", ",", ".", ["", " €"]),       # 98.750,00 €
    ("en", ".", ",", ["€", ""]),        # €98,750.00
])
def test_the_yearly_table_shows_amounts_as_euros(monkeypatch, lang, decimal, group, symbol):
    rows, columns = _run(monkeypatch, lang_data=lang)[1:3]
    assert rows[0]["Ending Value"] == 98_750.0          # still a number
    year, *amounts = columns
    assert year["id"] == "Year" and "format" not in year
    assert {c["id"] for c in amounts} == set(rows[0]) - {"Year"}
    for column in amounts:
        assert column["type"] == "numeric"
        assert column["format"]["specifier"] == "$,.2f"
        assert column["format"]["locale"] == {"decimal": decimal, "group": group, "symbol": symbol}


def test_the_gain_share_does_not_change_when_only_money_is_withdrawn():
    """Selling a part of a portfolio leaves the gain share of the rest alone."""
    df = simulate_portfolio(100_000, 0.0, "fixed", 5_000, 5, 0.25)
    assert (df["Cost Basis"] == df["Ending Value"]).all()
    assert (df["Taxes Paid"] == 0).all()


def test_a_percentage_above_100_is_refused(monkeypatch):
    result = _run(monkeypatch, wtype="percentage", withdrawal=30_000)
    assert "zwischen 0 und 100" in _error_text(result)
    assert not _error_text(_run(monkeypatch, wtype="percentage", withdrawal=3.5))


def test_the_withdrawal_field_accepts_decimals():
    found = []

    def walk(node):
        if getattr(node, "id", None) == "input-annual-withdrawal":
            found.append(node)
        children = getattr(node, "children", None)
        for child in children if isinstance(children, (list, tuple)) else [children]:
            if child is not None and not isinstance(child, (str, int, float)):
                walk(child)
    walk(portfolio_sim.layout("de"))
    assert found and found[0].step == "any"


# ── Past S&P 500 years ───────────────────────────────────────────────────

def _fake_yahoo(monkeypatch, closes):
    series = pd.Series(closes)
    series.index = pd.to_datetime(series.index).tz_localize("America/New_York")

    class Ticker:
        def __init__(self, symbol):
            pass

        def history(self, start):
            return pd.DataFrame({"Close": series[series.index >= pd.Timestamp(start, tz="America/New_York")]})

    monkeypatch.setattr(portfolio_sim, "yf", types.SimpleNamespace(Ticker=Ticker))


CLOSES = {"2019-12-31": 100.0, "2020-12-31": 110.0, "2021-12-31": 99.0,
          "2022-12-30": 198.0, "2023-06-30": 400.0}


def test_the_start_year_counts_and_the_running_year_does_not(monkeypatch):
    _fake_yahoo(monkeypatch, CLOSES)
    returns = sp500_annual_returns(2020, today="2023-07-01")
    assert [round(r, 4) for r in returns] == [0.10, -0.10, 1.00]


def test_replay_from_the_form(monkeypatch):
    _fake_yahoo(monkeypatch, CLOSES)
    # The growth field is hidden in this mode and may be empty.
    result = _run(monkeypatch, time_frame="sp500", growth_rate=None, withdrawal=0)
    assert not _error_text(result)
    assert [r["Ending Value"] for r in result[1]][:3] == [110_000.0, 99_000.0, 198_000.0]


def test_missing_market_data_gives_a_readable_message(monkeypatch):
    class Ticker:
        def __init__(self, symbol):
            pass

        def history(self, start):
            return pd.DataFrame()

    monkeypatch.setattr(portfolio_sim, "yf", types.SimpleNamespace(Ticker=Ticker))
    result = _run(monkeypatch, time_frame="sp500")
    assert "S&P 500 konnten nicht geladen werden" in _error_text(result)


@pytest.mark.parametrize("years", [0, 101, None])
def test_years_outside_the_stated_limits_are_refused(monkeypatch, years):
    assert "zwischen 1 und 100" in _error_text(_run(monkeypatch, years=years))
