"""Index prices keep the date of their exchange, and stay fresh."""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from components import benchmark_data as bd


@pytest.fixture(autouse=True)
def clean_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(bd, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(bd, "BENCHMARK_CACHE_FILE", tmp_path / "benchmark_cache.json")
    monkeypatch.setattr(bd, "_benchmark_cache", {})
    monkeypatch.setattr(bd, "_cache_loaded", True)
    monkeypatch.setattr(bd, "_cached_at", datetime.now())
    monkeypatch.setattr(bd, "_refresh_started", None)
    monkeypatch.setattr(bd, "_history_extended", set())
    monkeypatch.setattr(bd, "_sim_cache", {})


def _closes(days, prices, tz=None):
    return pd.DataFrame({"Close": [float(p) for p in prices]},
                        index=pd.DatetimeIndex(days, name="Date", tz=tz))


@pytest.mark.parametrize("tz", ["Europe/Berlin", "America/New_York", "UTC", None])
def test_a_close_keeps_its_trading_day(tz):
    days = ["2026-01-05", "2026-07-06"]
    df = bd._normalize_benchmark_df(_closes(days, [100, 110], tz))
    assert df.index.tolist() == [pd.Timestamp(d) for d in days]
    as_column = bd._normalize_benchmark_df(_closes(days, [100, 110], tz).reset_index())
    assert as_column.index.tolist() == [pd.Timestamp(d) for d in days]


@pytest.mark.parametrize("tz", ["Europe/Berlin", "America/New_York"])
def test_a_purchase_uses_the_close_of_its_own_day(monkeypatch, tz):
    """1,000 € at 100 on Monday are 10 units, worth 1,500 € at 150 on Tuesday."""
    raw = _closes(["2026-01-05", "2026-01-06"], [100, 150], tz)
    monkeypatch.setitem(bd._benchmark_cache, "X", bd._normalize_benchmark_df(raw))
    buy = [{"title": "ETF", "subtitle": "Kauforder", "amount": -1000.0,
            "timestamp": "2026-01-05T10:00:00+0000"}]
    result = bd.simulate_benchmark_investment(
        buy, "X", [datetime(2026, 1, 5), datetime(2026, 1, 6)])
    assert [r["value"] for r in result] == [1000.0, 1500.0]


def test_a_first_purchase_on_a_weekend_counts(monkeypatch):
    monkeypatch.setitem(bd._benchmark_cache, "X", _closes(["2026-01-02", "2026-01-05"], [100, 120]))
    buy = [{"title": "Bitcoin", "subtitle": "Kauforder", "amount": -1000.0,
            "timestamp": "2026-01-03T10:00:00+0000"}]
    result = bd.simulate_benchmark_investment(buy, "X", [datetime(2026, 1, 3), datetime(2026, 1, 5)])
    assert [(r["invested"], r["value"]) for r in result] == [(1000.0, 1000.0), (1000.0, 1200.0)]


def test_a_short_request_does_not_replace_the_long_history(monkeypatch):
    monkeypatch.setitem(bd._benchmark_cache, "X",
                        _closes(["2020-01-02", "2025-12-01"], [50, 100]))
    monkeypatch.setattr(bd, "fetch_benchmark",
                        lambda *a: _closes(["2026-01-05"], [110]))
    recent = bd.get_benchmark_data("X", "2026-01-01", "2026-01-06")
    assert recent["Close"].tolist() == [110.0]
    assert bd._benchmark_cache["X"]["Close"].tolist() == [50.0, 100.0, 110.0]


def test_day_old_prices_are_refreshed_while_the_server_runs(monkeypatch):
    started = []

    class Thread:
        def __init__(self, target, daemon):
            self.target = target

        def start(self):
            started.append(self.target)

    monkeypatch.setattr(bd.threading, "Thread", Thread)
    monkeypatch.setitem(bd._benchmark_cache, "X", _closes(["2026-01-05"], [100]))

    bd.get_benchmark_data("X")
    assert not started, "fresh prices are left alone"

    monkeypatch.setattr(bd, "_cached_at", datetime.now() - timedelta(hours=25))
    bd.get_benchmark_data("X")
    bd.get_benchmark_data("X")
    assert started == [bd.prefetch_all_benchmarks], "one refresh, not one per read"


def test_saving_one_symbol_does_not_make_the_file_look_fresh(monkeypatch):
    old = datetime.now() - timedelta(hours=30)
    monkeypatch.setattr(bd, "_cached_at", old)
    monkeypatch.setitem(bd._benchmark_cache, "X", _closes(["2026-01-05"], [100]))
    bd._save_cache()
    assert json.loads(bd.BENCHMARK_CACHE_FILE.read_text())["cached_at"] == old.isoformat()


def test_a_failed_refresh_keeps_the_old_time(monkeypatch):
    old = datetime.now() - timedelta(hours=30)
    monkeypatch.setattr(bd, "_cached_at", old)
    monkeypatch.setattr(bd, "fetch_benchmark", lambda *a: None)
    bd.prefetch_all_benchmarks()
    assert bd._cached_at == old
    monkeypatch.setattr(bd, "fetch_benchmark", lambda *a: _closes(["2026-01-05"], [100]))
    before = bd.data_version()
    bd.prefetch_all_benchmarks()
    assert bd.data_version() != before
