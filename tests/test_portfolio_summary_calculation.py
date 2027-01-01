"""End to end calculations behind the portfolio page: returns, realized
profit, dividends and the chart of a single asset class."""

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import dash
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from components.tr_api import TRConnection
from pages import portfolio_analysis as pa

AAPL = "US0378331005"
ETF = "IE00B8GKDB10"


@pytest.fixture(scope="module")
def callbacks():
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    captured = {}
    original = app.callback

    def capture(*args, **kwargs):
        register = original(*args, **kwargs)

        def keep(func):
            captured[func.__name__] = func
            return register(func)
        return keep

    app.callback = capture
    pa.register_callbacks(app)
    return captured


def _trade(day, subtitle, amount, shares=None, isin=AAPL, title="Apple"):
    return {"title": title, "subtitle": subtitle, "icon": f"logos/{isin}/v2",
            "timestamp": f"{day}T10:00:00+0000", "amount": amount, "shares": shares}


def _text(node):
    if node is None:
        return ""
    if isinstance(node, (str, int, float)):
        return str(node)
    if isinstance(node, (list, tuple)):
        return " ".join(_text(n) for n in node)
    return _text(getattr(node, "children", ""))


def _summary(callbacks, portfolio, selected_range="MAX"):
    """{label: amount} of the summary card, plus the rows of the table."""
    payload = json.dumps({"success": True, "data": portfolio})
    result = callbacks["update_rendite_and_lists"](payload, None, selected_range, "de")
    rows = {}
    for row in result[0].children:
        parts = getattr(row, "children", None)
        if isinstance(parts, list):
            rows[_text(parts[0])] = _text(parts[1])
    return rows, result[2]


# ── What a transaction is ────────────────────────────────────────────────

@pytest.mark.parametrize("title, subtitle, kind", [
    ("Kaufland", "Kartenzahlung", "other"),
    ("Pinterest (A)", "Kauforder", "buy"),
    ("Pinterest (A)", "", "other"),
    ("Coffee Holding", "Verkaufsorder", "sell"),
    ("Taxi Group", "", "other"),
    ("FTSE All-World High Dividend Yield", "Sparplan ausgeführt", "savings_plan"),
    ("FTSE All-World High Dividend Yield", "Kauforder", "buy"),
    ("Apple", "Bardividende", "dividend"),
    ("iBonds", "Zinszahlung", "interest"),
    ("Zinsen", "2 % p.a.", "interest"),
    ("Steuerkorrektur", None, "tax"),
])
def test_the_name_of_an_instrument_does_not_decide_the_kind(title, subtitle, kind):
    assert pa.activity_kind(title, subtitle) == kind


@pytest.mark.parametrize("text, amount", [
    ("1.234,56 €", 1234.56), ("1,234.56", 1234.56), ("-12,5", -12.5),
    ({"value": "3,00"}, 3.0), (None, 0.0), ("", 0.0),
])
def test_amounts_in_both_number_formats(text, amount):
    assert pa.parse_amount(text) == amount


# ── Realized profit ──────────────────────────────────────────────────────

def test_realized_profit_is_the_sale_minus_the_cost():
    """10 at 100 and 10 at 200 cost 150 on average; 5 sold for 1,000."""
    trades = [_trade("2025-03-01", "Verkaufsorder", 1000.0, 5),
              _trade("2025-02-01", "Kauforder", -2000.0, 10),
              _trade("2025-01-01", "Sparplan ausgeführt", -1000.0, 10)]
    assert pa.realized_profits(trades) == [("2025-03-01", 250.0)]


def test_a_split_changes_the_cost_per_share():
    trades = [_trade("2025-01-01", "Kauforder", -1000.0, 1),
              _trade("2025-02-01", "Aktiensplit", 0.0, 9),
              _trade("2025-03-01", "Limit-Sell-Order", 600.0, 5)]
    assert pa.realized_profits(trades) == [("2025-03-01", 100.0)]


def test_a_sale_without_a_known_cost_is_left_out():
    assert pa.realized_profits([_trade("2025-03-01", "Verkaufsorder", 1000.0, 5)]) == []
    assert pa.realized_profits([_trade("2025-01-01", "Tausch", 0.0, 5),
                                _trade("2025-03-01", "Verkaufsorder", 1000.0, 5)]) == []


# ── The summary card ─────────────────────────────────────────────────────

def _portfolio():
    """2,000 € paid in on 2 January 2025, all of it invested.

    10 Apple shares at 100 and 10 fund shares at 100. In February 2026 five
    Apple shares are sold for 1,000 € and the fund pays 30 €. Apple ends at
    200 and the fund at 110, so 5 x 200 + 10 x 110 = 2,100 € in securities
    and 1,030 € in cash.
    """
    return {
        "totalValue": 2100.0, "investedAmount": 1500.0, "cash": 1030.0,
        "totalProfit": 600.0, "totalProfitPercent": 40.0,
        "positions": [
            {"isin": AAPL, "name": "Apple", "quantity": 5, "averageBuyIn": 100,
             "invested": 500.0, "value": 1000.0, "profit": 500.0, "instrumentType": "stock"},
            {"isin": ETF, "name": "High Dividend Yield", "quantity": 10, "averageBuyIn": 100,
             "invested": 1000.0, "value": 1100.0, "profit": 100.0, "instrumentType": "fund"},
        ],
        "transactions": [
            _trade("2025-01-02", "Kauforder", -1000.0, 10),
            _trade("2025-01-02", "Sparplan ausgeführt", -1000.0, 10, ETF, "High Dividend Yield"),
            _trade("2026-02-02", "Verkaufsorder", 1000.0, 5),
            _trade("2026-02-03", "Dividende", 30.0, None, ETF, "High Dividend Yield"),
        ],
        "history": [
            {"date": "2025-01-02", "invested": 2000.0, "value": 2000.0},
            {"date": "2025-12-30", "invested": 2000.0, "value": 2500.0},
            {"date": "2026-01-02", "invested": 2000.0, "value": 2600.0},
            {"date": "2026-02-10", "invested": 2000.0, "value": 3130.0},
        ],
        "positionHistories": {},
    }


def test_summary_over_the_whole_history(callbacks):
    rows, table = _summary(callbacks, _portfolio())
    assert rows["Realisiert G/V"] == "+500,00 €"
    assert rows["Dividenden (brutto)"] == "+30,00 €", "savings plans in a dividend fund are no dividends"
    # 600 open + 500 realized + 30 dividend = 3,130 value - 2,000 paid in.
    assert rows["Netto Gesamt"] == "+1.130,00 €"
    assert {r["name"]: r["dividends"] for r in table} == {"Apple": 0, "High Dividend Yield": 30.0}


def test_summary_of_a_range_counts_nothing_twice(callbacks):
    rows, _ = _summary(callbacks, _portfolio(), "YTD")
    # From 2,500 € at the end of December to 3,130 €.
    assert rows["Netto Gesamt"] == "+630,00 €"
    assert rows["Realisiert G/V"] == "+500,00 €"
    assert rows["Kursgewinne"].startswith("+100,00 €")


def test_return_cards_compare_like_with_like(callbacks):
    payload = json.dumps({"success": True, "data": _portfolio()})
    cards = callbacks["update_return_metrics"](payload, "de")
    ytd_percent, _, ytd_euro, _, _, total_euro = cards[6:]
    assert ytd_euro == "+630 €"
    assert ytd_percent == "+25,2 %"      # 3,130 / 2,500, as in the comparison table
    assert total_euro == "+1.130 €"


def test_year_to_date_starts_from_the_last_close_of_december(callbacks):
    payload = json.dumps({"success": True, "data": _portfolio()})
    text = _text(callbacks["update_comparison_table"](payload, [], "de"))
    assert "+25,2 %" in text             # 3,130 / 2,500

    days = pd.to_datetime(["2025-12-30", "2026-01-02", "2026-01-05"])
    assert pa.year_start_index(days, 2026) == 0
    assert pa.year_start_index(days[1:], 2026) == 0
    assert pa.year_start_index(pd.to_datetime(["2025-12-31", "2026-01-01"]), 2026) == 1
    assert pa.year_start_index([], 2026) is None


# ── Chart of one asset class ─────────────────────────────────────────────

def _prices(pairs):
    return {"history": [{"date": d, "price": p} for d, p in pairs]}


def test_a_later_purchase_is_no_gain():
    positions = [
        {"isin": "US0000000001", "quantity": 10, "invested": 1000.0, "instrumentType": "stock"},
        {"isin": "US0000000002", "quantity": 5, "invested": 1000.0, "instrumentType": "stock"},
    ]
    histories = {"US0000000001": _prices([("2025-01-01", 100.0), ("2025-01-02", 100.0), ("2025-01-03", 110.0)]),
                 "US0000000002": _prices([("2025-01-02", 200.0), ("2025-01-03", 200.0)])}
    trades = [_trade("2025-01-01", "Kauforder", -1000.0, 10, "US0000000001"),
              _trade("2025-01-02", "Kauforder", -1000.0, 5, "US0000000002")]
    expected = [{"date": "2025-01-01", "value": 1000.0, "invested": 1000.0},
                {"date": "2025-01-02", "value": 2000.0, "invested": 2000.0},
                {"date": "2025-01-03", "value": 2100.0, "invested": 2000.0}]
    assert pa.build_filtered_history(positions, histories, {"stock"}, trades) == expected
    # Without the trades, each position counts from its first price.
    assert pa.build_filtered_history(positions, histories, {"stock"}) == expected
    assert pa.build_filtered_history(positions, histories, {"crypto"}, trades) == []


def test_buying_in_steps_uses_the_shares_held_on_each_day():
    positions = [{"isin": AAPL, "quantity": 2, "invested": 300.0, "instrumentType": "stock"}]
    histories = {AAPL: _prices([("2025-01-01", 100.0), ("2025-01-02", 200.0)])}
    trades = [_trade("2025-01-01", "Kauforder", -100.0, 1), _trade("2025-01-02", "Kauforder", -200.0, 1)]
    assert [(p["value"], p["invested"]) for p in
            pa.build_filtered_history(positions, histories, {"stock"}, trades)] == [(100, 100), (400, 300)]


def test_chart_labels_follow_the_language(callbacks):
    payload = pa._load_demo_json()
    names = {}
    for lang in ("en", "de"):
        figures = callbacks["update_chart_figures"](payload, "MAX", [], ["etf"], lang)
        names[lang] = {trace.name for trace in figures["tab-value"].data}
    assert names["en"] != names["de"]


def test_every_benchmark_has_its_name_and_its_own_colour(callbacks):
    assert callbacks["update_benchmark_label"](["BTC-EUR"], "de") == "Bitcoin"
    assert set(pa._BENCHMARK_COLORS) == set(pa.BENCHMARKS)
    assert len(set(pa._BENCHMARK_COLORS.values())) == len(pa.BENCHMARKS)


# ── Trade Republic sync ──────────────────────────────────────────────────

def test_the_last_day_counts_cash_like_every_day_before():
    """1,500 € paid in, 1,000 € of it invested, prices unchanged."""
    first = (date.today() - timedelta(days=3)).isoformat()
    days = [(date.today() - timedelta(days=n)).isoformat() for n in (3, 2, 1, 0)]
    transactions = [
        {"title": "Einzahlung", "subtitle": "Fertig", "amount": 1500.0,
         "timestamp": f"{first}T08:00:00+0000"},
        _trade(first, "Kauforder", -1000.0, 10),
    ]
    positions = [{"isin": AAPL, "name": "Apple", "quantity": 10}]
    conn = TRConnection()
    history = conn._build_history_with_market_values(
        transactions, {AAPL: _prices([(d, 100.0) for d in days])},
        conn._build_invested_series_from_transactions(transactions),
        current_total=1000.0, current_positions=positions)
    assert [h["value"] for h in history] == [1500.0] * 4


@pytest.mark.parametrize("text, number", [
    ("12.5", 12.5), ("0.25", 0.25), ("1.234", 1.234), ("7.470352", 7.470352),
    ("1.234,56", 1234.56), ("1.234.567", 1234567.0), ("7,5", 7.5), ("x", None),
])
def test_share_counts_are_read_in_both_formats(text, number):
    assert TRConnection()._parse_german_number(text) == number
