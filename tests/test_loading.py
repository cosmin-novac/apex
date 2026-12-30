"""Apex answers and shows a loading sign, also while Yahoo does not answer."""

import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import main
from components import benchmark_data as bd


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(bd, "_yahoo_failed", {})
    monkeypatch.setattr(bd, "_sim_cache", {})
    # Requests in these tests must not install a browser or ask Yahoo.
    monkeypatch.setattr(main, "_warm_up_started", True)


def _ids_with_loading_sign(children):
    return [c.id for c in children
            if getattr(c.children, "className", None) == "page-loading"]


# ── The sign ─────────────────────────────────────────────────────────────

def test_the_loading_sign_comes_before_every_stylesheet_and_script():
    page = main.server.test_client().get("/").get_data(as_text=True)
    body = page[page.index("<body>"):]
    sign = body.index('id="apex-boot"')
    assert "Apex wird geladen" in body
    assert sign < body.index("bootstrap.min.css")
    assert sign < body.index("<script src=")
    # A stylesheet in the head would hold back the sign.
    head = page[:page.index("<body>")]
    assert "bootstrap.min.css" not in head and "/assets/style.css" not in head


def test_every_page_shows_the_sign_until_it_is_there():
    assert _ids_with_loading_sign(main.content.children) == \
        [f"page-wrap-{key}" for key in main._PAGE_KEYS]


# ── The size ─────────────────────────────────────────────────────────────

def test_scripts_are_sent_compressed():
    url = "/_dash-component-suites/dash/dcc/async-plotlyjs.js"
    client = main.server.test_client()
    client.get("/")
    plain = client.get(url)
    small = client.get(url, headers={"Accept-Encoding": "gzip"})
    assert small.headers["Content-Encoding"] == "gzip"
    assert len(small.data) < len(plain.data) / 2


def test_only_versioned_assets_are_kept_by_the_browser():
    client = main.server.test_client()
    assert "immutable" in client.get("/assets/style.css?m=1").headers["Cache-Control"]
    assert "immutable" not in client.get("/assets/style.css").headers.get("Cache-Control", "")


# ── The server keeps answering ───────────────────────────────────────────

def test_importing_the_app_starts_no_thread_and_asks_nobody():
    """gunicorn --preload forks after the import. A thread that runs at that
    moment leaves its locks behind in the serving process, locked for good."""
    script = textwrap.dedent("""
        import threading
        import components.benchmark_data as bd
        import components.tr_api as tr
        def fail(*a, **k):
            raise SystemExit("network or install during import")
        bd.initialize_benchmarks = fail
        tr.ensure_playwright_browser = fail
        before = set(threading.enumerate())
        import main
        extra = [t.name for t in set(threading.enumerate()) - before]
        assert not extra, extra
    """)
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, text=True,
                          capture_output=True, env=dict(os.environ), timeout=60)
    assert done.returncode == 0, done.stderr


def test_the_first_request_starts_the_warm_up_once(monkeypatch):
    ran = []
    monkeypatch.setattr(main, "_warm_up_started", False)
    monkeypatch.setattr(main, "_warm_up", lambda: ran.append(1))
    client = main.server.test_client()
    client.get("/")
    client.get("/")
    time.sleep(0.1)
    assert ran == [1]


def test_a_silent_yahoo_costs_one_short_wait_and_then_none(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(bd, "YAHOO_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(bd, "_fetch_from_yahoo", lambda *a: release.wait(20))
    try:
        started = time.perf_counter()
        for symbol in bd.BENCHMARKS:
            assert bd.fetch_benchmark(symbol, None) is None
        assert time.perf_counter() - started < 1
    finally:
        release.set()


def test_yahoo_is_asked_again_after_the_pause(monkeypatch):
    prices = pd.DataFrame({"Close": [1.0]}, index=pd.to_datetime(["2026-01-02"]))
    answers = [None, prices]
    monkeypatch.setattr(bd, "_fetch_from_yahoo", lambda *a: answers.pop(0))
    assert bd.fetch_benchmark("URTH", None) is None
    assert bd.fetch_benchmark("URTH", None) is None
    assert len(answers) == 1, "the second call must not reach Yahoo"
    bd._yahoo_failed["URTH"] -= bd.YAHOO_PAUSE
    assert bd.fetch_benchmark("URTH", None) is prices


def test_a_comparison_without_prices_is_calculated_again(monkeypatch):
    """The index line used to stay away until the server restarted."""
    prices = pd.DataFrame({"Close": [100.0, 110.0]},
                          index=pd.to_datetime(["2026-01-02", "2026-01-05"]))
    history = [{"date": "2026-01-02", "invested": 1000, "value": 1000},
               {"date": "2026-01-05", "invested": 1000, "value": 1050}]
    buys = [{"timestamp": "2026-01-02T00:00:00", "title": "ETF",
             "subtitle": "Kauforder", "amount": -1000}]
    monkeypatch.setattr(bd, "get_benchmark_data", lambda *a: None)
    assert bd.get_benchmark_simulation(history, buys, ["URTH"]) == {}
    monkeypatch.setattr(bd, "get_benchmark_data", lambda *a: prices)
    result = bd.get_benchmark_simulation(history, buys, ["URTH"])
    assert result["URTH"][-1] == {"date": "2026-01-05", "invested": 1000.0, "value": 1100.0}
