"""End to end: which source the daily prices come from, and the returns they give.

Trade Republic, Yahoo and CoinGecko are replaced by price functions, in the
form their real answers had on 2027-01-01. Everything after that is the real
code, up to the cells of the comparison table.
"""

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from components import portfolio_history as ph
from components import price_sources as ps
from components.tr_api import TRConnection
import test_performance_comparison_e2e as e2e
from test_performance_comparison_e2e import (  # noqa: F401 (fixtures)
    FLAT, TODAY, assert_cells, book, callbacks, day, deposit, mine, position, sync, text, yahoo)

STOXX, BTC, LINK, PEPE = "LU0908500753", "XF000BTC0017", "XF000LINK010", "XF000PEPE011"
BOND, ROCHE, WARRANT = "XS2829810923", "CH0012032048", "DE000HS00001"
FIVE_YEARS = 5 * 365


class TradeRepublic:
    """Answers like the websocket: one answer per question, silence for an
    exchange that does not have the security."""

    def __init__(self, prices, exchanges=None):
        self.prices, self.exchanges = prices, exchanges or {}
        self.asked, self.waiting, self.count = [], [], 0

    async def subscribe(self, payload):
        self.count += 1
        self.asked.append((payload["id"], payload.get("range")))
        answer = self.answer(payload)
        if answer is not None:
            self.waiting.append((str(self.count), payload, answer))
        return str(self.count)

    def answer(self, payload):
        if payload["type"] == "instrument":
            return {"exchanges": [{"slug": e, "active": True}
                                  for e in self.exchanges.get(payload["id"], [])]}
        assert payload["type"] == "aggregateHistoryLight" and payload["resolution"] == 86400000
        isin, exchange = payload["id"].split(".")
        usual = ["BHS" if isin.startswith("XF") else "LSX"]
        if isin not in self.prices or exchange not in self.exchanges.get(isin, usual):
            return None
        days = {"1m": 30, "3m": 91, "1y": 365, "5y": FIVE_YEARS}[payload["range"]]
        candles = []
        for ago in range(days, -1, -1):
            on = TODAY - timedelta(days=ago)
            price = self.prices[isin](ago)
            if price and (isin.startswith("XF") or on.weekday() < 5):
                at = datetime(on.year, on.month, on.day, tzinfo=timezone.utc)
                candles.append({"time": int(at.timestamp() * 1000), "close": str(price),
                                "adjValue": str(price * 0.5)})
        return {"aggregates": candles, "resolution": 86400000}

    async def recv(self):
        if not self.waiting:
            await asyncio.sleep(3600)
        return self.waiting.pop(0)

    async def unsubscribe(self, sub_id):
        pass


@pytest.fixture
def market(yahoo, monkeypatch):  # noqa: F811
    """Yahoo as in the other file, plus what its ISIN search finds."""
    yahoo["found"] = {}
    monkeypatch.setattr(ps, "_search_yahoo", lambda isin: yahoo["found"].get(isin, []))
    monkeypatch.setattr(ps, "coingecko_closes", lambda isin, first: (None, ""))
    for isin in (STOXX, BTC, LINK, PEPE, BOND, ROCHE, WARRANT):
        monkeypatch.setitem(e2e.SYMBOL, isin, isin)
    return yahoo


def load(api, bookings, positions):
    """The step of a sync with daily prices that asks Trade Republic."""
    conn = TRConnection()
    conn.api = api
    ask = conn._ask_many
    conn._ask_many = lambda requests: ask(requests, idle=0.05)
    return asyncio.run(conn._load_daily_closes(bookings, positions))


def source_of(payload, isin):
    return json.loads(payload)["data"]["positionHistories"][isin]["priceSource"]


def business_days(first, last):
    return [d.to_pydatetime() for d in pd.bdate_range(TODAY - timedelta(days=first),
                                                      TODAY - timedelta(days=last))]


# ── Trade Republic ───────────────────────────────────────────────────────

@pytest.mark.parametrize("isin, exchange", [
    (STOXX, "LSX"), (BTC, "BHS"), (PEPE, "BHS"), (ROCHE, "LSX")])
def test_what_yahoo_does_not_have_comes_from_trade_republic(callbacks, market, isin, exchange):  # noqa: F811
    # 100 € until half a year ago, 120 € since.
    api = TradeRepublic({isin: lambda ago: 100.0 if ago >= 180 else 120.0})
    bookings = [deposit(401, 10000), book(400, "X", "Kauforder", -10000, 100, isin)]
    held = [position(isin, 100, 10000, 120)]
    assert load(api, bookings, held) == 1
    payload = sync(bookings, held)
    row = mine(callbacks, payload)
    assert_cells(row, {**FLAT, "1Y": "+20,0 %", "GESAMT": "+20,0 %"})
    assert source_of(payload, isin)["source"] == "traderepublic"
    shown = text(callbacks["update_comparison_table"](payload, [], "de"))
    assert f"Trade Republic ({exchange})" in shown


def test_a_bond_is_quoted_in_percent(callbacks, market):  # noqa: F811
    # 9,700 € buy a nominal value of 10,000 at 97 %. It falls to 92.15 %: -5 %.
    api = TradeRepublic({BOND: lambda ago: 97.0 if ago >= 180 else 92.15})
    bookings = [deposit(401, 9700), {**book(400, "Mai 2037", "Kauforder", -9700),
                                     "icon": "logos/bondissuer-x/v2"}]
    held = [{**position(BOND, 10000, 9700, 0.9215), "name": "Mai 2037", "instrumentType": "bond"}]
    assert load(api, bookings, held) == 1
    payload = sync(bookings, held)
    values = {r["date"]: r["value"] for r in json.loads(payload)["data"]["history"]}
    assert values[day(400)] == values[day(300)] == pytest.approx(9700)
    assert values[day(100)] == pytest.approx(9215)
    assert_cells(mine(callbacks, payload), {**FLAT, "1Y": "-5,0 %", "GESAMT": "-5,0 %"})


def test_a_certificate_on_another_exchange_is_found(market):
    api = TradeRepublic({WARRANT: lambda ago: 5.0}, {WARRANT: ["XNAS", "HSB"]})
    bookings = [book(60, "Call", "Kauforder", -500, 100, WARRANT)]
    assert load(api, bookings, []) == 1
    assert ph.price_source(WARRANT)["symbol"] == "HSB"
    # A price in dollars is never asked for as if it were euro.
    assert not any(asked.endswith(".XNAS") for asked, _ in api.asked)


def test_the_next_sync_only_asks_for_the_last_month(market):
    api = TradeRepublic({STOXX: lambda ago: 100.0})
    bookings = [book(60, "X", "Kauforder", -500, 5, STOXX)]
    load(api, bookings, [])
    load(api, bookings, [])
    assert [asked for _, asked in api.asked] == ["5y", "1m"]


def test_a_split_replaces_everything_held(market):
    bookings = [book(60, "X", "Kauforder", -500, 5, STOXX)]
    load(TradeRepublic({STOXX: lambda ago: 1000.0}), bookings, [])
    api = TradeRepublic({STOXX: lambda ago: 100.0})
    load(api, bookings, [])
    assert [asked for _, asked in api.asked] == ["1m", "5y"]
    days = business_days(FIVE_YEARS - 10, 1)
    assert set(ph.get_prices_for_dates(STOXX, "X", days).values()) == {100.0}


@pytest.mark.parametrize("adjusted", [True, False])
def test_a_split_counts_once_whether_the_closes_know_it_or_not(callbacks, market, adjusted):  # noqa: F811
    # 4:1 two hundred days ago, booked three days later. Nothing gained.
    old = 100.0 if adjusted else 400.0
    api = TradeRepublic({STOXX: lambda ago: old if ago > 200 else 100.0})
    bookings = [deposit(401, 10000), book(400, "X", "Kauforder", -10000, 25, STOXX),
                book(197, "X", "Aktiensplit", 0, 75, STOXX)]
    held = [position(STOXX, 100, 10000, 100)]
    load(api, bookings, held)
    payload = sync(bookings, held)
    assert {r["value"] for r in json.loads(payload)["data"]["history"]} == {10000.0}
    assert_cells(mine(callbacks, payload), FLAT)


def test_a_delisted_share_keeps_its_prices_and_gets_no_new_ones(market):
    api = TradeRepublic({ROCHE: lambda ago: 300.0 if ago >= 200 else None})
    load(api, [book(600, "Roche", "Kauforder", -300, 1, ROCHE)], [])
    prices = ph.get_prices_for_dates(ROCHE, "Roche", business_days(600, 1))
    assert day(0) not in prices and min(prices) <= day(597)
    assert day(185) > max(prices) >= day(203)


def test_trade_republic_and_yahoo_together_cover_old_portfolios(callbacks, market):  # noqa: F811
    # Bought 6 years ago at 50 €. Trade Republic's closes start 5 years ago.
    market["found"] = {STOXX: ["WRONG.PA", "MEUD.PA"]}
    market["WRONG.PA"] = lambda ago: 7.0        # another fund
    market["MEUD.PA"] = lambda ago: 50.0 if ago >= 2000 else 100.0
    api = TradeRepublic({STOXX: lambda ago: 100.0})
    bookings = [deposit(2190, 5000), book(2189, "X", "Kauforder", -5000, 100, STOXX)]
    held = [position(STOXX, 100, 5000, 100)]
    load(api, bookings, held)
    payload = sync(bookings, held)
    values = {r["date"]: r["value"] for r in json.loads(payload)["data"]["history"]}
    assert values[day(2100)] == 5000 and values[day(1900)] == 10000
    source = source_of(payload, STOXX)
    assert source["source"] == "traderepublic" and source["others"]["symbol"] == "MEUD.PA"
    shown = text(callbacks["update_comparison_table"](payload, [], "de"))
    assert "Trade Republic (LSX), fehlende Tage von Yahoo Finance (MEUD.PA)" in shown


def test_a_gap_in_the_closes_of_trade_republic_is_filled(market):
    market["ETC-EUR"] = lambda ago: 20.0
    etc = "XF000ETC0014"
    load(TradeRepublic({etc: lambda ago: None if 300 > ago > 100 else 20.1}),
         [book(600, "ETC", "Kauforder", -300, 1, etc)], [])
    days = business_days(600, 1)
    prices = ph.get_prices_for_dates(etc, "ETC", days)
    assert len(prices) == len(days)
    assert {prices[d.strftime("%Y-%m-%d")] for d in business_days(280, 110)} == {20.0}


def test_a_single_wrong_close_of_trade_republic_does_not_count(callbacks, market):  # noqa: F811
    wrong = next(ago for ago in range(365, 360, -1)
                 if (TODAY - timedelta(days=ago)).weekday() < 5)
    api = TradeRepublic({STOXX: lambda ago: 400.0 if ago == wrong else 100.0})
    bookings = [deposit(401, 10000), book(400, "X", "Kauforder", -10000, 100, STOXX)]
    held = [position(STOXX, 100, 10000, 100)]
    load(api, bookings, held)
    assert_cells(mine(callbacks, sync(bookings, held)), FLAT)


def test_silence_of_trade_republic_leaves_it_to_yahoo(market):
    api = TradeRepublic({})
    assert load(api, [book(60, "SAP", "Kauforder", -500, 5, e2e.EURO_A)], []) == 0
    market["SAP.DE"] = lambda ago: 100.0
    days = business_days(60, 1)
    assert set(ph.get_prices_for_dates(e2e.EURO_A, "SAP", days).values()) == {100.0}
    assert ph.price_source(e2e.EURO_A)["source"] == "yahoo"


# ── Yahoo and CoinGecko without Trade Republic ───────────────────────────

def test_the_first_symbol_with_prices_is_taken(market):
    market["found"] = {STOXX: ["MEUDEUR", "MEUD.PA"]}
    market["MEUD.PA"] = lambda ago: 100.0
    assert ph.get_prices_for_dates(STOXX, "X", business_days(60, 1))
    assert ph.price_source(STOXX)["symbol"] == "MEUD.PA"


def test_a_search_that_failed_is_repeated_at_once(market, monkeypatch):
    def down(isin):
        raise ConnectionError
    monkeypatch.setattr(ps, "_search_yahoo", down)
    assert ph.get_prices_for_dates(STOXX, "X", business_days(60, 1)) == {}
    assert not ph.has_no_market_price(STOXX)
    monkeypatch.setattr(ps, "_search_yahoo", lambda isin: ["MEUD.PA"])
    market["MEUD.PA"] = lambda ago: 100.0
    assert ph.get_prices_for_dates(STOXX, "X", business_days(60, 1))


def test_a_search_without_a_result_is_repeated_after_a_week(market):
    assert ph.get_prices_for_dates(STOXX, "X", business_days(60, 1)) == {}
    assert ph.has_no_market_price(STOXX)
    market["found"] = {STOXX: ["MEUD.PA"]}
    market["MEUD.PA"] = lambda ago: 100.0
    assert ph.get_prices_for_dates(STOXX, "X", business_days(60, 1)) == {}
    ph._save_json_cache(ph.ISIN_SYMBOL_CACHE_FILE, {STOXX: {"symbol": None, "asked": day(8)}})
    assert ph.get_prices_for_dates(STOXX, "X", business_days(60, 1))


def test_bitcoin_reaches_back_further_than_a_year_without_trade_republic(market):
    market["BTC-EUR"] = lambda ago: 50000.0
    days = business_days(900, 1)
    assert len(ph.get_prices_for_dates(BTC, "Bitcoin", days)) == len(days)


def test_an_unknown_coin_with_the_same_short_name_is_not_taken(market, monkeypatch):
    market["PEPE-EUR"] = lambda ago: 9.0
    assert ph.get_prices_for_dates(PEPE, "Pepe", business_days(60, 1)) == {}
    gecko = pd.Series(0.5, index=pd.date_range(TODAY - timedelta(days=90), TODAY))
    monkeypatch.setattr(ps, "coingecko_closes", lambda isin, first: (gecko, "pepe"))
    ph.ISIN_SYMBOL_CACHE_FILE.unlink()
    assert set(ph.get_prices_for_dates(PEPE, "Pepe", business_days(60, 1)).values()) == {0.5}
    assert ph.price_source(PEPE)["source"] == "coingecko"


# ── Reading the answers ──────────────────────────────────────────────────

@pytest.mark.parametrize("isin, code", [
    (BTC, "BTC"), (LINK, "LINK"), ("XF0RENDER015", "RENDER"), ("XF0001INCH11", "1INCH"),
    ("XF00MELANIA2", "MELANIA"), ("XF000UMA0013", "UMA"), (STOXX, None), (BOND, None)])
def test_short_name_of_a_coin(isin, code):
    assert ps.crypto_code(isin) == code


def test_single_wrong_closes_are_dropped_and_real_jumps_stay():
    def after(values):
        index = pd.bdate_range("2026-01-05", periods=len(values))
        return ps.drop_spikes(pd.Series(values, index=index, dtype=float)).tolist()
    assert after([8.4, 8.5, 850.0, 8.5, 8.6]) == [8.4, 8.5, 8.5, 8.6]
    assert after([100, 100, 40, 41, 42]) == [100, 100, 40, 41, 42]


def test_openfigi_symbols(monkeypatch):
    class Answer:
        def raise_for_status(self): pass
        def json(self):
            return [{"data": [{"ticker": "MEUDEUR", "exchCode": "XV"},
                              {"ticker": "700", "exchCode": "HK"}, {"ticker": "RR/", "exchCode": "LN"},
                              {"ticker": "BRK/B", "exchCode": "US"}, {"ticker": "MEUD", "exchCode": "FP"}]}]
    monkeypatch.setattr(ps.requests, "post", lambda *a, **k: Answer())
    assert ps._ask_openfigi(STOXX) == ["MEUD.PA", "0700.HK", "RR.L", "BRK-B"]
