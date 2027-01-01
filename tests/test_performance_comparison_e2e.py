"""End to end: bookings and market prices in, the numbers on the page out.

Yahoo is replaced by price functions, everything after it is the real code:
price download, exchange rates, holdings, history, table, cards, summary.
Every case has a result that can be checked by hand.
"""

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import dash
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from components import benchmark_data as bd
from components import fx_rates
from components import portfolio_history as ph
from components import price_sources
from components.performance_calc import calculate_twr_series
from components.tr_api import TRConnection
from pages import portfolio_analysis as pa

EURO_A, EURO_B, DOLLAR = "DE0007164600", "DE0007236101", "US0378331005"
SYMBOL = {EURO_A: "SAP.DE", EURO_B: "SIE.DE", DOLLAR: "AAPL"}
CURRENCY = {"SAP.DE": "EUR", "SIE.DE": "EUR", "AAPL": "USD"}
TODAY = date.today()


def day(ago):
    return (TODAY - timedelta(days=ago)).strftime("%Y-%m-%d")


def book(ago, title, subtitle, amount, shares=None, isin=None):
    return {"title": title, "subtitle": subtitle, "icon": f"logos/{isin}/v2" if isin else "",
            "timestamp": f"{day(ago)}T10:00:00+0000", "amount": amount, "shares": shares}


def deposit(ago, amount):
    return book(ago, "Einzahlung", "Fertig", amount)


def position(isin, quantity, paid, price):
    return {"isin": isin, "name": SYMBOL[isin], "quantity": quantity, "averageBuyIn": paid / quantity,
            "invested": paid, "value": quantity * price, "currentPrice": price,
            "profit": quantity * price - paid, "instrumentType": "stock"}


@pytest.fixture(scope="module")
def callbacks():
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    captured, original = {}, app.callback

    def capture(*args, **kwargs):
        register = original(*args, **kwargs)

        def keep(func):
            captured[func.__name__] = func
            return register(func)
        return keep

    app.callback = capture
    pa.register_callbacks(app)
    return captured


@pytest.fixture
def yahoo(monkeypatch, tmp_path):
    """{symbol: price as a function of days ago}; unknown symbols are empty."""
    prices, asked = {"EURUSD=X": lambda ago: 1.0}, []

    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol
            self.info = {"currency": CURRENCY.get(symbol, "EUR")}

        def history(self, start=None, end=None, auto_adjust=True, **_):
            asked.append((self.symbol, auto_adjust))
            if self.symbol not in prices:
                return pd.DataFrame()
            first, last = (pd.Timestamp(d).tz_localize(None).normalize() for d in (start, end))
            days = pd.bdate_range(first, min(last - timedelta(days=1), pd.Timestamp(TODAY)))
            closes = [prices[self.symbol]((TODAY - d.date()).days) for d in days]
            return pd.DataFrame({"Close": closes}, index=days.tz_localize("Europe/Berlin"))

    for module in (price_sources, fx_rates, bd):
        monkeypatch.setattr(module.yf, "Ticker", Ticker)
    for search in ("_search_yahoo", "_ask_openfigi"):
        monkeypatch.setattr(price_sources, search, lambda isin: [])
    for name in ("PRICE_CACHE_FILE", "PRICE_SOURCE_FILE", "ISIN_SYMBOL_CACHE_FILE"):
        monkeypatch.setattr(ph, name, tmp_path / name)
    monkeypatch.setattr(ph, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(fx_rates, "FX_CACHE_FILE", tmp_path / "fx.json")
    monkeypatch.setattr(bd, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(bd, "BENCHMARK_CACHE_FILE", tmp_path / "bench.json")
    monkeypatch.setattr(bd, "_cached_at", datetime.now())
    for module, name in ((fx_rates, "_rates"), (fx_rates, "_asked"), (bd, "_benchmark_cache"),
                         (bd, "_series_used"), (bd, "_yahoo_failed"), (bd, "_sim_cache")):
        monkeypatch.setattr(module, name, {})
    monkeypatch.setattr(bd, "_history_extended", set())
    prices["asked"] = asked
    return prices


def sync(bookings, positions, daily=True, cash=0.0):
    """What a sync puts into the store."""
    conn = TRConnection()
    histories = conn._build_position_histories_from_transactions(
        bookings, positions, market_prices=daily)
    for pos in positions:               # the live price of today
        held = histories.setdefault(pos["isin"], {"history": []})
        held["history"] = [p for p in held["history"] if p["date"] != day(0)]
        held["history"].append({"date": day(0), "price": pos["currentPrice"]})
    value = sum(p["value"] for p in positions)
    paid = sum(p["invested"] for p in positions)
    history = conn._build_history_with_market_values(
        bookings, histories, conn._build_invested_series_from_transactions(bookings),
        value, positions)
    return json.dumps({"success": True, "cached_at": datetime.now().isoformat(), "data": {
        "history": history, "transactions": bookings, "positions": positions,
        "positionHistories": histories, "totalValue": value, "investedAmount": paid, "cash": cash,
        "totalProfit": value - paid, "totalProfitPercent": (value / paid - 1) * 100 if paid else 0}})


def text(node):
    if node is None:
        return ""
    if isinstance(node, (str, int, float)):
        return str(node)
    if isinstance(node, (list, tuple)):
        return " ".join(text(n) for n in node)
    return text(getattr(node, "children", ""))


def table(callbacks, payload, benchmarks=()):
    """{row name: {period: cell}}"""
    shown = callbacks["update_comparison_table"](payload, list(benchmarks), "de")
    grid = shown.children[0].children
    head = [text(h) for h in grid.children[0].children.children]
    return {text(r.children[0]): dict(zip(head[1:], map(text, r.children[1:])))
            for r in grid.children[1].children}


def mine(callbacks, payload):
    return table(callbacks, payload)["Dein Portfolio"]


def summary(callbacks, payload, selected_range):
    shown = callbacks["update_rendite_and_lists"](payload, None, selected_range, "de")
    rows = {}
    for row in shown[0].children:
        if isinstance(getattr(row, "children", None), list):
            rows[text(row.children[0])] = text(row.children[1])
    return rows, shown[2]


FLAT = {"1D": "+0,0 %", "1W": "+0,0 %", "1M": "+0,0 %", "3M": "+0,0 %", "1Y": "+0,0 %", "GESAMT": "+0,0 %"}


def assert_cells(row, expected):
    assert {name: row[name].replace("-0,0", "+0,0") for name in expected} == expected


# ── Holdings ─────────────────────────────────────────────────────────────

def test_a_gain_and_a_later_deposit(callbacks, yahoo):
    yahoo["SAP.DE"] = lambda ago: 100.0 if ago >= 365 else 110.0
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -10000, 100, EURO_A),
                deposit(100, 11000), book(99, "SAP", "Kauforder", -11000, 100, EURO_A)]
    row = mine(callbacks, sync(bookings, [position(EURO_A, 200, 21000, 110)]))
    assert_cells(row, {**FLAT, "1Y": "+10,0 %", "GESAMT": "+10,0 %", "2Y": "-"})


def test_a_sold_position_is_gone_from_the_day_of_the_sale(callbacks, yahoo):
    yahoo.update({"SAP.DE": lambda ago: 100.0, "SIE.DE": lambda ago: 100.0})
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -5000, 50, EURO_A),
                book(400, "SIE", "Kauforder", -5000, 50, EURO_B),
                book(200, "SIE", "Verkaufsorder", 5000, 50, EURO_B)]
    payload = sync(bookings, [position(EURO_A, 50, 5000, 100)], cash=5000)
    assert {row["value"] for row in json.loads(payload)["data"]["history"]} == {10000.0}
    assert_cells(mine(callbacks, payload), FLAT)


@pytest.mark.parametrize("subtitle, amount, lost", [("Wertlos", 0, "-10,0 %"), ("Tilgung", 1000, "+0,0 %")])
def test_an_expired_or_repaid_paper_is_gone(callbacks, yahoo, subtitle, amount, lost):
    yahoo["SAP.DE"] = lambda ago: 100.0
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -9000, 90, EURO_A),
                book(400, "Schein", "Kauforder", -1000, 100, EURO_B),
                book(200, "Schein", subtitle, amount, None, EURO_B)]
    payload = sync(bookings, [position(EURO_A, 90, 9000, 100)])
    assert_cells(mine(callbacks, payload), {**FLAT, "1Y": lost, "GESAMT": lost})
    assert pa.realized_profits(bookings) == [(day(200), amount - 1000)]


def test_shares_moved_to_another_bank_are_no_loss(callbacks, yahoo):
    yahoo.update({"SAP.DE": lambda ago: 100.0, "SIE.DE": lambda ago: 100.0})
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -5000, 50, EURO_A),
                book(400, "SIE", "Kauforder", -5000, 50, EURO_B)]
    assert_cells(mine(callbacks, sync(bookings, [position(EURO_A, 50, 5000, 100)])), FLAT)


@pytest.mark.parametrize("daily", [True, False])
def test_a_split_changes_nothing(callbacks, yahoo, daily):
    yahoo["SAP.DE"] = lambda ago: 100.0         # Yahoo's closes know the split
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -10000, 10, EURO_A),
                book(200, "SAP", "Aktiensplit", 0, 90, EURO_A)]
    payload = sync(bookings, [position(EURO_A, 100, 10000, 100)], daily)
    assert {row["value"] for row in json.loads(payload)["data"]["history"]} == {10000.0}
    if daily:
        assert_cells(mine(callbacks, payload), FLAT)
        _, rows = summary(callbacks, payload, "1Y")
        assert rows[0]["profit"] == 0


def test_prices_stored_before_a_split_are_fetched_again(yahoo):
    days = [datetime.combine(TODAY - timedelta(days=n), datetime.min.time()) for n in range(60, 20, -1)]
    yahoo["SAP.DE"] = lambda ago: 1000.0
    ph.get_prices_for_dates(EURO_A, "SAP", days)
    yahoo["SAP.DE"] = lambda ago: 100.0
    later = days + [datetime.combine(TODAY - timedelta(days=n), datetime.min.time()) for n in range(20, 0, -1)]
    assert set(ph.get_prices_for_dates(EURO_A, "SAP", later).values()) == {100.0}


def test_a_purchase_without_a_share_count(callbacks, yahoo):
    yahoo["SAP.DE"] = lambda ago: 100.0
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -5000, 50, EURO_A),
                deposit(101, 5000), book(100, "SAP", "Kauforder", -10000, None, EURO_A)]
    payload = sync(bookings, [position(EURO_A, 150, 15000, 100)])
    values = {row["date"]: row["value"] for row in json.loads(payload)["data"]["history"]}
    assert (values[day(300)], values[day(50)]) == (10000.0, 15000.0)
    assert_cells(mine(callbacks, payload), FLAT)


# ── Prices ───────────────────────────────────────────────────────────────

def test_old_dollar_prices_use_the_rate_of_their_day(callbacks, yahoo):
    # The share stands still, the dollar loses 1 - 1.04 / 1.17 = 11.1 %.
    yahoo.update({"AAPL": lambda ago: 100.0, "EURUSD=X": lambda ago: 1.04 if ago >= 200 else 1.17})
    shares = 104.0                              # 10,000 € at 100 $ and 1.04
    bookings = [deposit(401, 10000), book(400, "Apple", "Kauforder", -10000, shares, DOLLAR)]
    row = mine(callbacks, sync(bookings, [position(DOLLAR, shares, 10000, 100 / 1.17)]))
    assert_cells(row, {**FLAT, "1Y": "-11,1 %", "GESAMT": "-11,1 %"})


def test_without_exchange_rates_there_is_no_price_instead_of_a_wrong_one(yahoo):
    yahoo["AAPL"] = lambda ago: 100.0
    del yahoo["EURUSD=X"]
    wanted = [datetime.combine(TODAY - timedelta(days=30), datetime.min.time())]
    assert ph.get_prices_for_dates(DOLLAR, "Apple", wanted) == {}


def test_pence_are_hundredths_of_a_pound(yahoo):
    yahoo["EURGBP=X"] = lambda ago: 0.8
    prices = pd.Series([400.0], index=[pd.Timestamp(TODAY - timedelta(days=30))])
    assert fx_rates.to_eur(prices, "GBp").tolist() == pytest.approx([5.0])


def test_a_dividend_counts_once(callbacks, yahoo):
    # 5 € paid, and the price falls by the same 5 €: nothing gained.
    yahoo["SAP.DE"] = lambda ago: 100.0 if ago > 200 else 95.0
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -10000, 100, EURO_A),
                book(200, "SAP", "Dividende", 500, None, EURO_A)]
    row = mine(callbacks, sync(bookings, [position(EURO_A, 100, 10000, 95)], cash=500))
    assert_cells(row, FLAT)
    assert {adjusted for symbol, adjusted in yahoo["asked"] if symbol == "SAP.DE"} == {False}


def test_without_daily_prices_there_is_a_dash_and_the_reason(callbacks, yahoo):
    yahoo["SAP.DE"] = lambda ago: 100.0 if ago >= 365 else 110.0
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -10000, 100, EURO_A)]
    payload = sync(bookings, [position(EURO_A, 100, 10000, 110)], daily=False)
    row = mine(callbacks, payload)
    assert {row[p] for p in ("1D", "1W", "1M", "3M", "1Y")} == {"-"}
    assert row["GESAMT"] == "+10,0 %"           # from the purchase to today is known
    assert "Tageskurse laden" in text(callbacks["update_comparison_table"](payload, [], "de"))
    cards = callbacks["update_return_metrics"](payload, "de")
    assert cards[0] == "--" and cards[2] == "Tageskurse laden"
    rows, securities = summary(callbacks, payload, "1M")
    assert rows["Netto Gesamt"] == "-" and securities[0]["profit"] is None


# ── Indices ──────────────────────────────────────────────────────────────

def test_indices_are_in_euro_and_contain_dividends(callbacks, yahoo):
    # +17 % in dollars, while the dollar goes from 1.00 to 1.17: 0 % in euro.
    yahoo.update({"SAP.DE": lambda ago: 100.0,
                  "EURUSD=X": lambda ago: 1.0 if ago >= 200 else 1.17,
                  "^SP500TR": lambda ago: 1000.0 if ago >= 200 else 1170.0,
                  "^GSPC": lambda ago: 1000.0,
                  "^IXIC": lambda ago: 1000.0 if ago >= 200 else 1170.0 * 1.1,
                  "^GDAXI": lambda ago: 1000.0 if ago >= 200 else 1200.0})
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -10000, 100, EURO_A)]
    payload = sync(bookings, [position(EURO_A, 100, 10000, 100)])
    shown = table(callbacks, payload, ["^GSPC", "^IXIC", "^GDAXI"])
    assert shown["S&P 500"]["1Y"] == "+0,0 %"
    assert shown["NASDAQ"]["1Y"] == "+10,0 %"   # no ^XCMP here, so without dividends
    assert shown["DAX"]["1Y"] == "+20,0 %"
    assert bd.series_info("^GSPC") == {"series": "^SP500TR", "currency": "USD", "dividends": True}
    assert bd.series_info("^IXIC") == {"series": "^IXIC", "currency": "USD", "dividends": False}


def test_an_index_line_survives_sales_above_the_capital(monkeypatch):
    days = pd.date_range(day(420), day(0))
    closes = [100.0 if (TODAY - d.date()).days > 300 else 200.0 for d in days]
    monkeypatch.setattr(bd, "get_benchmark_data", lambda *a: pd.DataFrame({"Close": closes}, index=days))
    bookings = [book(400, "SAP", "Kauforder", -10000, 100, EURO_A),
                book(200, "SAP", "Verkaufsorder", 15000, 75, EURO_A)]
    line = bd.simulate_benchmark_investment(
        bookings, "X", [datetime.strptime(day(n), "%Y-%m-%d") for n in range(400, -1, -1)])
    assert line[-1]["value"] == 5000.0
    assert calculate_twr_series([r["value"] for r in line],
                                [r["invested"] for r in line])[-1] == pytest.approx(100.0)


# ── Cards, summary, securities ───────────────────────────────────────────

def test_cards_show_the_returns_of_the_table(callbacks, yahoo):
    yahoo["SAP.DE"] = lambda ago: 100.0 if ago > 20 else 110.0
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -10000, 100, EURO_A), deposit(10, 90000)]
    payload = sync(bookings, [position(EURO_A, 100, 10000, 110)], cash=90000)
    row, cards = mine(callbacks, payload), callbacks["update_return_metrics"](payload, "de")
    assert [cards[0], cards[3], cards[6], cards[9]] == [row["1M"], row["3M"], row["YTD"], row["GESAMT"]]
    assert cards[0] == "+10,0 %" and cards[2] == "+1.000 €"


@pytest.mark.parametrize("title, subtitle, amount, shown, net", [
    ("Steuern", "Vorabpauschale", -100, "-100,00 €", "-100,00 €"),
    ("Steuerkorrektur", "", 100, "+100,00 €", "+100,00 €")])
@pytest.mark.parametrize("selected", ["1M", "MAX"])
def test_taxes_count_once_and_refunds_are_no_costs(
        callbacks, yahoo, title, subtitle, amount, shown, net, selected):
    yahoo["SAP.DE"] = lambda ago: 100.0
    bookings = [deposit(401, 10000), book(400, "SAP", "Kauforder", -9000, 90, EURO_A),
                book(10, title, subtitle, amount)]
    rows, _ = summary(callbacks, sync(bookings, [position(EURO_A, 90, 9000, 100)], cash=900), selected)
    assert rows["Kursgewinne"].startswith("0,00 €")
    assert (rows["Steuern"], rows["Netto Gesamt"]) == (shown, net)


def test_shares_bought_yesterday_earned_nothing_last_year(callbacks, yahoo):
    yahoo["SAP.DE"] = lambda ago: 100.0 if ago > 200 else 200.0
    bookings = [deposit(401, 100), book(400, "SAP", "Kauforder", -100, 1, EURO_A),
                deposit(2, 19800), book(1, "SAP", "Kauforder", -19800, 99, EURO_A)]
    _, rows = summary(callbacks, sync(bookings, [position(EURO_A, 100, 19900, 200)]), "1Y")
    assert rows[0]["profit"] == 100.0           # one share, from 100 to 200
    assert rows[0]["profit_pct"] == round(100 / 19900 * 100, 2)


def test_a_sale_takes_the_oldest_shares_first():
    prices = [{"date": "2026-01-01", "price": 100.0}, {"date": "2026-06-01", "price": 200.0}]
    trades = [["2025-01-01", 1, 50.0], ["2026-03-01", 1, 150.0], ["2026-04-01", -1, 180.0]]
    assert pa.position_range_pl(prices, 1, datetime(2026, 1, 1), trades) == (50.0, 33.33)


# ── The details ──────────────────────────────────────────────────────────

def test_details_name_rates_sources_and_days(callbacks, yahoo):
    yahoo.update({"AAPL": lambda ago: 100.0, "^SP500TR": lambda ago: 1000.0,
                  "EURUSD=X": lambda ago: 1.04 if ago >= 200 else 1.17})
    bookings = [deposit(401, 10000), book(400, "Apple", "Kauforder", -10000, 104, DOLLAR)]
    payload = sync(bookings, [position(DOLLAR, 104, 10000, 100 / 1.17)])
    shown = callbacks["update_comparison_table"](payload, ["^GSPC"], "de")
    details = next(c for c in shown.children if isinstance(c, dash.html.Details))
    words = text(details)
    for expected in ("1 € in USD", "1,0400 USD", "1,1700 USD", "Yahoo Finance (AAPL)",
                     "Yahoo Finance (^SP500TR)", "enthalten",
                     (TODAY - timedelta(days=365)).strftime("%d.%m.%Y")):
        assert expected in words, expected
