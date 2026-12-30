"""End to end calculations of a backtest, checked against hand-worked numbers."""

import sys
import time
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dash
from core import utils
from pages import backtesting_sim as bt


def _prices(pairs):
    idx = pd.DatetimeIndex([d for d, _ in pairs], name="Date")
    return pd.DataFrame({"price": [float(p) for _, p in pairs]}, index=idx)


def _run(data, buy=None, sell=None, cash=1000, invested=False, start=None,
         trade=1000, fee=0, tax=25, hold=365):
    return bt.execute_strategy(data, cash, invested, start or data.index[0], buy, sell,
                               trade, fee, "FIFO", tax, hold)


def _on(day):
    return f"current_date == '{day}'"


# ── Tax ──────────────────────────────────────────────────────────────────

def test_selling_a_fraction_of_a_share_is_taxed():
    """2 shares at 500, sold at 1,000: 1,000 € gain, 250 € tax."""
    data = _prices([("2024-01-02", 500), ("2024-06-03", 1000), ("2024-06-04", 1000)])
    trades, value = _run(data, _on("2024-01-02"), _on("2024-06-03"), trade=1000)
    sale = trades[trades["Action"] == "SELL"].iloc[0]
    assert sale["BTC"] == 1.0                       # 1,000 € worth
    assert sale["Taxable Amount"] == 125.0          # 25 % of 500 € gain
    assert value.iloc[-1] == 1000 + 875

    # Half a share: 0.5 x 500 € gain.
    trades, _ = _run(data, _on("2024-01-02"), _on("2024-06-03"), trade=500)
    assert trades.iloc[1]["BTC"] == 0.5
    assert trades.iloc[1]["Taxable Amount"] == round(0.5 * 500 * 0.25, 2)


def test_the_starting_position_is_a_purchase_too():
    data = _prices([("2024-01-02", 100), ("2024-06-03", 200)])
    trades, value = _run(data, sell=_on("2024-06-03"), invested=True, trade=10_000)
    assert trades.iloc[0]["Taxable Amount"] == 250.0
    assert trades.iloc[0]["Owned Cash"] == 1750.0


def test_units_held_longer_than_the_holding_period_are_tax_free():
    data = _prices([("2022-01-03", 100), ("2024-01-02", 200)])
    trades, _ = _run(data, sell=_on("2024-01-02"), invested=True, trade=10_000)
    assert trades.iloc[0]["Taxable Amount"] == 0


def test_a_loss_costs_no_tax_and_pays_none_back():
    data = _prices([("2024-01-02", 200), ("2024-06-03", 100)])
    trades, value = _run(data, sell=_on("2024-06-03"), invested=True, trade=10_000)
    assert trades.iloc[0]["Taxable Amount"] == 0
    assert trades.iloc[0]["Owned Cash"] == 500.0


def test_oldest_units_are_sold_first():
    lots = [{"date": pd.Timestamp("2024-01-01"), "amount": 1.0, "price": 100.0},
            {"date": pd.Timestamp("2024-02-01"), "amount": 1.0, "price": 180.0}]
    tax = bt._fifo_tax(lots, 1.5, 200.0, pd.Timestamp("2024-03-01"), 365, 25)
    assert tax == (100 + 10) * 0.25
    assert [lot["amount"] for lot in lots] == [0.5]


# ── Start date ───────────────────────────────────────────────────────────

def test_a_holiday_as_start_date_moves_to_the_next_trading_day():
    data = _prices([("1990-01-02", 1), ("2017-12-29", 90), ("2018-01-02", 100), ("2018-01-03", 110)])
    _, value = _run(data, invested=True, start="2018-01-01")
    assert value.index[0] == pd.Timestamp("2018-01-02")
    # Without rules the starting position is simply held.
    assert value.tolist() == [1000.0, 1100.0]


# ── Savings plan ─────────────────────────────────────────────────────────

def test_savings_plan_spends_exactly_the_starting_amount():
    """Four months, four purchases of 250 € at 10, 20, 25 and 50."""
    data = _prices([("2024-01-15", 10), ("2024-01-31", 10), ("2024-02-01", 20),
                    ("2024-03-01", 25), ("2024-04-02", 50), ("2024-04-30", 100)])
    plan = bt.monthly_dca_strategy(data, 1000)
    assert plan.iloc[0] == 250.0
    assert plan.iloc[-1] == (25 + 12.5 + 10 + 5) * 100


def test_savings_plan_inside_one_month_still_invests():
    data = _prices([("2024-01-02", 10), ("2024-01-20", 20)])
    assert bt.monthly_dca_strategy(data, 1000).tolist() == [1000.0, 2000.0]


# ── The Run button ───────────────────────────────────────────────────────

@pytest.fixture
def press_run(monkeypatch):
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
    bt.register_callbacks(app)
    data = _prices([("2024-01-02", 100), ("2024-06-03", 200), ("2024-06-04", 300)])
    monkeypatch.setattr(bt, "_load_asset_data", lambda ticker: data)

    def press(rules=(None, None), **changes):
        monkeypatch.setattr(bt, "rules_for_engine", lambda strategy: rules)
        form = dict(n_clicks=1, starting_investment=1000, start_invested=True,
                    start_date="2024-01-01", strategy=None, store_data=None, scale="linear",
                    trade_amount=10_000, transaction_fee=1, taxation_method="FIFO",
                    tax_amount=25, holding_period=365, selected_asset="AAPL", lang_data="de")
        form.update(changes)
        return captured["update_backtesting"](**form)
    return press


def _message(figure):
    return figure.layout.annotations[0].text if figure.layout.annotations else ""


def test_run_from_form_to_chart(press_run):
    rows, _, fig = press_run((None, _on("2024-06-03")))
    # 2,000 € from the sale, minus 250 € tax and 1 € fee.
    assert rows[0]["Owned Cash"] == 1749.0
    lines = {trace.name: list(trace.y) for trace in fig.data}
    assert lines["Portfoliowert"][-1] == 1749.0
    assert lines["Einmalanlage & Halten"] == [1000.0, 2000.0, 3000.0]


def test_empty_fee_and_tax_mean_none(press_run):
    rows, _, _ = press_run((None, _on("2024-06-03")), transaction_fee=None, tax_amount=None)
    assert rows[0]["Owned Cash"] == 2000.0


@pytest.mark.parametrize("field", ["starting_investment", "trade_amount", "holding_period", "start_date"])
def test_an_empty_required_field_is_named_in_a_message(press_run, field):
    rows, _, fig = press_run(**{field: None})
    assert rows == [] and "Kapital, Ordergröße" in _message(fig)


def test_a_start_date_after_the_data_says_where_the_data_ends(press_run):
    rows, _, fig = press_run(start_date="2030-01-01")
    assert rows == [] and "04.06.2024" in _message(fig)


def test_a_rule_that_compares_text_with_a_number_gives_a_message(press_run):
    rows, _, fig = press_run(("current_date > 5", None), start_invested=False)
    assert rows == [] and "passen" in _message(fig)


# ── Price cache ──────────────────────────────────────────────────────────

def _yahoo(monkeypatch, tmp_path, frames):
    calls = []

    def download(ticker, start=None, period=None, progress=False):
        calls.append("max" if period else "new")
        frame = frames["max" if period else "new"]
        return frame.copy()

    monkeypatch.setenv("APEX_ASSET_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(bt.yf, "download", download)
    monkeypatch.setattr(bt, "_asset_cache", {})
    return calls


def _closes(pairs):
    return pd.DataFrame({"Close": [float(p) for _, p in pairs]},
                        index=pd.DatetimeIndex([d for d, _ in pairs], name="Date"))


def test_a_split_reloads_the_whole_history(monkeypatch, tmp_path):
    old = _closes([("2024-01-02", 1000), ("2024-01-03", 1010), ("2024-01-04", 1020)])
    old.columns = ["close"]
    old.to_csv(tmp_path / "XYZ.csv")
    frames = {"new": _closes([("2024-01-03", 101), ("2024-01-04", 102), ("2024-01-05", 103)]),
              "max": _closes([("2024-01-02", 100), ("2024-01-03", 101), ("2024-01-04", 102), ("2024-01-05", 103)])}
    calls = _yahoo(monkeypatch, tmp_path, frames)
    assert bt._download_asset("XYZ")["price"].tolist() == [100, 101, 102, 103]
    assert calls == ["new", "max"]


def test_new_days_are_appended_without_a_split(monkeypatch, tmp_path):
    old = _closes([("2024-01-02", 100), ("2024-01-03", 101), ("2024-01-04", 99)])
    old.columns = ["close"]
    old.to_csv(tmp_path / "XYZ.csv")
    # The last stored day was still trading, so its close may differ.
    frames = {"new": _closes([("2024-01-03", 101), ("2024-01-04", 102), ("2024-01-05", 103)])}
    calls = _yahoo(monkeypatch, tmp_path, frames)
    assert bt._download_asset("XYZ")["price"].tolist() == [100, 101, 102, 103]
    assert calls == ["new"]


def test_prices_in_memory_expire(monkeypatch, tmp_path):
    frames = {"max": _closes([("2024-01-02", 100), ("2024-01-03", 101)]),
              "new": _closes([("2024-01-03", 101), ("2024-01-04", 102)])}
    calls = _yahoo(monkeypatch, tmp_path, frames)
    bt._download_asset("XYZ")
    bt._download_asset("XYZ")
    assert calls == ["max"], "the second read comes from memory"
    stored_at, frame = bt._asset_cache["XYZ"]
    bt._asset_cache["XYZ"] = (stored_at - bt._ASSET_CACHE_SECONDS - 1, frame)
    assert bt._download_asset("XYZ")["price"].iloc[-1] == 102


# ── Chart patterns offered in the rules ──────────────────────────────────

def test_pattern_functions_run():
    data = pd.Series([5, 1, 5, 0.5, 5, 0.9, 5, 3, 5, 3, 5, 4], dtype=float)
    assert utils.find_inverse_head_and_shoulders(data, window=1) == [(1, 3, 5)]
    assert utils.find_triple_top(data, window=1)
    assert isinstance(utils.find_triple_bottom(data, window=1), list)


# ── Bitcoin: the stored file plus the days since ─────────────────────────

@pytest.fixture
def bitcoin(monkeypatch):
    """Yahoo answers with the last stored 400 days and 60 new ones at
    70,000, 70,100, ... dollars."""
    stored = pd.read_csv(bt.PREPROC_FILENAME, parse_dates=["Date"], index_col="Date")
    shared = stored[bt._BTC_COLUMNS].tail(400)
    days = pd.date_range(stored.index[-1] + pd.Timedelta(days=1), periods=60, name="Date")
    price = pd.Series([70_000.0 + 100 * n for n in range(60)], index=days)
    new = pd.DataFrame({"price": price, "open": price - 50, "high": price + 200,
                        "low": price - 200, "volume": shared["volume"].median()})
    yahoo = pd.concat([shared, new])
    # Dollars, on ten times as many exchanges.
    yahoo["volume"] = yahoo["volume"] * yahoo["price"] * 10
    monkeypatch.setattr(bt, "_btc_cache", None)
    monkeypatch.setattr(bt, "_download_asset", lambda ticker: yahoo.copy())
    return stored, new


def test_bitcoin_continues_after_the_stored_file(bitcoin):
    stored, new = bitcoin
    data = bt._load_asset_data("BTC-USD")
    pd.testing.assert_frame_equal(data.iloc[:len(stored)], stored, check_freq=False)
    assert data.index[-1] == new.index[-1] and data.index.is_unique
    assert data["price"].iloc[-1] == 75_900.0

    last = data.iloc[-1]
    assert last["sma_10"] == pytest.approx(sum(75_900 - 100 * n for n in range(10)) / 10)
    assert last["last_highest"] == 75_800.0
    assert last["power_law_price_4y_window"] > 0
    assert last["days_since_last_halving"] == (new.index[-1] - pd.Timestamp("2024-04-20")).days
    # Same unit as the file, so the change of source is no spike.
    assert data["volume"].iloc[-1] == pytest.approx(new["volume"].iloc[-1])


def test_new_indicator_rows_match_a_full_calculation():
    stored = pd.read_csv(bt.PREPROC_FILENAME, parse_dates=["Date"], index_col="Date")
    part = stored[bt._BTC_COLUMNS].tail(1600)
    full = bt.add_historical_indicators(part.copy())
    tail = bt.add_historical_indicators(part.copy(), first_row=1500)
    pd.testing.assert_frame_equal(full.iloc[1500:], tail.iloc[1500:])


def test_a_bitcoin_backtest_runs_on_the_new_days(bitcoin):
    data = bt._load_asset_data("BTC-USD")
    _, value = _run(data, invested=True, start="2024-03-05")
    assert value.iloc[-1] == pytest.approx(1000 * 75_900 / 70_000)


def test_without_yahoo_the_stored_file_still_works(monkeypatch):
    monkeypatch.setattr(bt, "_btc_cache", None)
    monkeypatch.setattr(bt, "_download_asset", lambda ticker: None)
    assert bt._load_asset_data("BTC-USD").index[-1] == pd.Timestamp("2024-03-04")
    assert bt._btc_prices().index[-1] == pd.Timestamp("2024-03-04")
