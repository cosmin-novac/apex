"""
Portfolio Analysis Page
Analyze your Trade Republic portfolio with performance charts and metrics
Inspired by Parqet's design
"""

import dash
from dash import html, dcc, Input, Output, State, callback, dash_table, ctx, no_update
import dash_bootstrap_components as dbc
from dash.exceptions import PreventUpdate
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from datetime import datetime, timedelta
from pathlib import Path
import json
import logging
import threading
import bisect
import math
import re
import time
from collections import OrderedDict

_log = logging.getLogger(__name__)

# Import the TR connector component
from components.tr_connector import create_tr_connector_card, register_tr_callbacks
from components.tr_api import fetch_all_data, is_connected, reconnect, drop_connection
from components import fx_rates
from components.benchmark_data import get_benchmark_data, data_version, series_info, BENCHMARKS
from components.performance_calc import window_returns, year_start_index
from components.portfolio_history import (
    END_SUBTITLES, extract_isin_from_icon, fill_missing_shares, in_spans, share_ledger)
from components.i18n import t, get_lang
from components import auth
from core import utils as cu

# ── Hostname helpers ─────────────────────────────────────────────────
# ── Demo account data ────────────────────────────────────────────────
_DEMO_JSON_PATH = Path(__file__).resolve().parent.parent / "data" / "demo_portfolio.json"

# What goes into portfolio-data-store when the user is on their real account
# and there is no real data anywhere. Not the demo payload: that is what put
# demo holdings on the real account in the first place.
NO_DATA = json.dumps({"success": False, "no_data": True})

_DEMO_LEAN = None


# What the browser never needs to carry. The store's value is uploaded with
# every callback request that reads it and sent back down with every one
# that writes it, so half a megabyte of transactions, daily history,
# per-position price series and pre-computed chart series went over the wire
# ten callbacks deep on every change. On a phone that is the difference
# between a page that responds and one that looks frozen. The five callbacks
# that need any of it run on the server, where the same data is already
# sitting in the cache, so they read it from there instead.
_BULK_FIELDS = ("transactions", "history", "positionHistories", "cachedSeries")

def _lean(payload, uid=None):
    """A portfolio payload with the bulk taken out, as JSON, for the store.

    The owning account travels with it so the callbacks that need the bulk
    can find the cache on their own. Taking the uid from current-user-store
    instead would have been the obvious thing, and it is a trap: that store
    is written by a one second poll, and naming it as State makes Dash hold
    every one of these callbacks back behind that poll, every second.
    """
    try:
        parsed = json.loads(payload) if isinstance(payload, str) else payload
    except Exception:
        return payload
    if not isinstance(parsed, dict) or not isinstance(parsed.get("data"), dict):
        return payload if isinstance(payload, str) else json.dumps(parsed)
    slim = dict(parsed)
    slim["data"] = {k: v for k, v in parsed["data"].items() if k not in _BULK_FIELDS}
    slim["data"]["lean"] = True
    if uid:
        slim["uid"] = uid
    return json.dumps(slim)


def _full_portfolio(store_json):
    """The complete portfolio behind a (lean) store value.

    Demo payloads come back from the demo file, real ones from the cache of
    the account the payload names: the same copy the sync wrote, which is
    where the bulk lives. Returns an empty dict rather than None so the
    callers can go straight on reading fields off it.
    """
    try:
        parsed = json.loads(store_json) if isinstance(store_json, str) else store_json
    except Exception:
        return {}
    if not isinstance(parsed, dict):
        return {}
    if not parsed.get("data", {}).get("lean"):
        return parsed                       # already whole (or not a portfolio)
    if parsed.get("is_demo"):
        try:
            return json.loads(_load_demo_json())
        except Exception:
            return parsed
    return _cached_portfolio_parsed(parsed.get("uid")) or parsed


def _cached_portfolio_parsed(uid):
    """The whole portfolio this process is holding for *uid*, or None."""
    if not uid:
        return None
    try:
        from components.tr_api import get_cached_portfolio
        held = get_cached_portfolio(user_id=uid)
    except Exception:
        return None
    return held if isinstance(held, dict) else None


def _is_demo_payload(payload) -> bool:
    """Whether this is the demo portfolio, in whatever shape it arrives."""
    try:
        parsed = json.loads(payload) if isinstance(payload, str) else payload
        return bool(isinstance(parsed, dict) and parsed.get("is_demo"))
    except Exception:
        return False


def _dashboard_visibility(portfolio, demo_mode):
    """Styles for (dashboard, empty state). Never show numbers that are not
    the user's own.

    Demo mode shows the demo portfolio and the banner says so. Off demo
    mode, the only thing worth rendering is real synced data: without it
    every figure on the dashboard would be demo data wearing the real
    account's name, so the whole dashboard goes away and the empty state
    takes its place.
    """
    if demo_mode or _is_real_portfolio(portfolio):
        return {}, {"display": "none"}
    return {"display": "none"}, {}


def _load_demo_lean() -> str:
    """The demo portfolio as the store carries it: lean, like a real one."""
    global _DEMO_LEAN
    if _DEMO_LEAN is None:
        _DEMO_LEAN = _lean(_load_demo_json())
    return _DEMO_LEAN


def _load_demo_json() -> str:
    """Return the demo portfolio JSON string (static file, ~/10 of real data)."""
    try:
        return _DEMO_JSON_PATH.read_text(encoding="utf-8")
    except Exception as e:
        _log.warning("Could not load demo data: %s", e)
        return json.dumps({"success": False, "error": "Demo data file not found"})

def _is_real_portfolio(data) -> bool:
    """True if *data* is a successful portfolio JSON string that holds something.

    Used to decide whether the browser-only backup or the disk cache holds real
    synced data we can restore.

    The success flag alone is not enough, for two reasons.

    A sync whose position fetch came back empty still reports success, and
    accepting that payload takes the user out of demo mode and leaves the page
    showing 0 € with no holdings, no banner and no way back: the demo data is
    gone and the empty payload is what gets restored on every reload. A
    portfolio with nothing in it is a failed sync, not an empty portfolio, so
    it has to hold either a position or some cash.

    And the demo portfolio is a perfectly well-formed successful payload with
    39 positions in it, so it passed every other test here. If it ever reached
    the vault (any moment with demo data in the store and demo-mode already
    off would do it), it was then restored as "your data" on every load, and
    the real portfolio sitting in the disk cache was never even looked at:
    the user saw demo holdings on their real account and no banner saying so.
    It carries is_demo, and that is disqualifying wherever real data is what
    is being asked for."""
    if not data:
        return False
    try:
        parsed = json.loads(data) if isinstance(data, str) else data
        if not (isinstance(parsed, dict) and parsed.get("success")):
            return False
        if parsed.get("is_demo"):
            return False
        inner = parsed.get("data") or {}
        if inner.get("positions"):
            return True
        try:
            return float(inner.get("cash") or 0) > 0
        except (TypeError, ValueError):
            return False
    except Exception:
        return False


def _wrap_backup(uid: str, portfolio_json) -> str:
    """Wrap a real portfolio with its owner uid for the browser-only backup."""
    return json.dumps({"uid": uid, "portfolio": portfolio_json})


def _synced_at(payload) -> str:
    """The cached_at stamp of a portfolio payload, or "" if it has none."""
    try:
        parsed = json.loads(payload) if isinstance(payload, str) else payload
        return str((parsed or {}).get("cached_at") or "")
    except Exception:
        return ""


def _fresher(a, b):
    """Whichever of two real portfolios was synced more recently.

    The browser vault and the server-side cache can disagree: a sync writes
    the cache on the server and only reaches the vault if its result made it
    back to the browser. When that hand-off is lost (a worker restart, a
    dropped response), the vault holds the older copy, and preferring it
    unconditionally showed the user stale holdings with a fresh sync sitting
    on disk. cached_at is written by the server in ISO form, which sorts
    correctly as a string.

    Call it as _fresher(vault_copy, disk_copy): an exact tie means both come
    from the same sync, and then the disk copy is the one to take.
    """
    if not a:
        return b
    if not b:
        return a
    # Ties go to b, the server-side cache. Both describe the same sync then,
    # but the browser copy may have been slimmed down to fit localStorage
    # (see assets/secure_store.js), so the complete one wins.
    return a if _synced_at(a) > _synced_at(b) else b


def _held_portfolio(uid):
    """The working copy this process is holding for *uid*, lean, or None.

    Nothing is read off a disk here: the durable copy is the browser's, and
    this is the copy the server was handed, either by a sync it just ran or
    by the browser putting it back (see seed_server_copy).
    """
    if not uid:
        return None
    try:
        from components.tr_api import get_cached_portfolio
        held = get_cached_portfolio(user_id=uid)
        return _lean(held, uid) if _is_real_portfolio(held) else None
    except Exception:
        return None


def _backup_for_uid(local_backup, uid):
    """Return the real portfolio JSON string from the browser backup iff it
    belongs to *uid*; otherwise None. Scoping by uid prevents one user from
    seeing another user's data on a shared browser."""
    if not local_backup or not uid:
        return None
    try:
        wrap = json.loads(local_backup) if isinstance(local_backup, str) else local_backup
        if not isinstance(wrap, dict) or wrap.get("uid") != uid:
            return None
        portfolio = wrap.get("portfolio")
        # Lean for the store; the vault keeps the whole thing, because the
        # browser is the only place this portfolio lasts.
        return _lean(portfolio, uid) if _is_real_portfolio(portfolio) else None
    except Exception:
        return None


def _bench_name(symbol: str) -> str:
    """What a benchmark is called on screen. BENCHMARKS is the one list of
    them, so a symbol added there is named everywhere without a second copy
    of the mapping going stale."""
    return (BENCHMARKS.get(symbol) or {}).get("name", symbol)


def bench_trailing_return(bdf, days_ago):
    """Trailing return of a benchmark over its own last *days_ago* days.

    Anchored to the benchmark's own last close on purpose: the portfolio
    history always ends today (live prices), while index data ends at the
    last completed close, usually one day earlier. Anchoring the window at
    the portfolio's last date would make every benchmark window one day
    short, and the 1D column exactly 0.00% every day.
    """
    if bdf is None or len(bdf) == 0:
        return None
    current = bdf['Close'].iloc[-1]
    target = bdf['Date'].iloc[-1] - timedelta(days=days_ago)
    if target < bdf['Date'].iloc[0] - timedelta(days=5):
        return None
    past = bdf[bdf['Date'] <= target]
    if len(past) == 0:
        return None
    past_val = past['Close'].iloc[-1]
    return (current - past_val) / past_val * 100 if past_val > 0 else None


def range_start_date(selected_range, end_date):
    """Start of the header timeframe window ending at *end_date*.

    Returns None for 'max'; callers treat that as "whole history"."""
    r = (selected_range or "max").lower()
    if r == "1w":
        return end_date - timedelta(days=7)
    if r == "1m":
        return end_date - timedelta(days=30)
    if r == "ytd":
        return datetime(end_date.year, 1, 1)
    if r == "1y":
        return end_date - timedelta(days=365)
    if r == "3y":
        return end_date - timedelta(days=365 * 3)
    if r == "5y":
        return end_date - timedelta(days=365 * 5)
    return None


def range_label(selected_range, lang):
    """Short human label for the header timeframe ('1M', 'YTD', … / 'Gesamt')."""
    r = (selected_range or "max").lower()
    if r == "max":
        return t("pa.total", lang)
    return r.upper()


def _position_trades(position, transactions, prices):
    """The trades of one holding in today's shares, [date, shares, amount]."""
    days = sorted(prices)

    def price_on(day):
        at = bisect.bisect_right(days, day) - 1
        return prices[days[max(at, 0)]] if days else None

    return fill_missing_shares(
        share_ledger(transactions, get_position_asset_class(position) == "bond", price_on),
        float(position.get("quantity") or 0), price_on)


def position_range_pl(price_history, quantity, start_date, trades=None, stale_spans=None):
    """(P&L €, P&L %) of the current holding over the selected window.

    Shares held since before the window count from the price at its start,
    shares bought inside it from what they cost. Sales take the shares bought
    first, as Trade Republic does. Without ``trades`` all shares count as held
    since the start of the window. Returns (None, None) when there is no
    usable price for the start. The table shows a dash instead of silently
    falling back to the all-time number under a range-labeled column."""
    points = price_history or []
    if not points or not quantity:
        return None, None
    start_str = start_date.strftime("%Y-%m-%d")
    p_now = points[-1].get("price")
    p_start = None
    for pt in points:  # ascending by date
        if pt.get("date", "") <= start_str:
            p_start = pt.get("price")
        else:
            break
    if p_start is None:
        p_start = points[0].get("price")
    if not p_now or not p_start or p_start <= 0:
        return None, None

    lots = []                                   # [date, shares, price paid]
    for day, shares, amount in trades or []:
        if shares > 0:
            lots.append([day, shares, amount / shares])
            continue
        sold = -shares
        while sold > 0 and lots:
            taken = min(sold, lots[0][1])
            lots[0][1] -= taken
            sold -= taken
            if lots[0][1] <= 1e-9:
                lots.pop(0)
    held = sum(lot[1] for lot in lots)
    if held <= 0:
        lots, held = [["", quantity, p_start]], quantity
    # A split that was never booked: same money, other number of shares.
    fit = quantity / held
    before = [lot for lot in lots if lot[0] <= start_str]
    if before and in_spans(start_str, stale_spans):
        return None, None
    basis = (sum(lot[1] for lot in before) * fit * p_start
             + sum(lot[1] * lot[2] for lot in lots if lot[0] > start_str))
    if basis <= 0:
        return None, None
    pl = quantity * p_now - basis
    return round(pl, 2), round(pl / basis * 100, 2)


# Words that name an activity in a transaction title. Whole words only: the
# title is often the instrument, and Kaufland is not a purchase, Pinterest no
# interest and Coffee Holding no fee.
_TITLE_KINDS = [
    ("sell", r"verkauf\w*|sell"),
    ("buy", r"kauf|kauforder|buy"),
    ("dividend", r"\w*dividende|dividend"),
    ("interest", r"zinsen|interest"),
    ("deposit", r"einzahlung|deposit"),
    ("withdrawal", r"auszahlung|withdraw\w*"),
    ("tax", r"steuer\w*|tax|taxes"),
    ("fee", r"gebühr\w*|fee|fees"),
]
_TITLE_KINDS = [(kind, re.compile(rf"\b(?:{words})\b")) for kind, words in _TITLE_KINDS]


def activity_kind(title, subtitle):
    """What a Trade Republic transaction is, or "other".

    The subtitle states the kind of booking ("Kauforder", "Dividende"), so it
    decides. The title only counts when the subtitle says nothing, because on
    a trade or a dividend it holds the name of the instrument.
    """
    s = str(subtitle or "").strip().lower()
    title = str(title or "").strip().lower()
    if "sparplan" in s:
        return "savings_plan"
    # "kauf" is part of "verkauf", so sells are matched first.
    if "verkauf" in s or "sell" in s:
        return "sell"
    if "kauf" in s or "buy" in s:
        return "buy"
    if "dividend" in s:
        return "dividend"
    if s in ("zinszahlung", "festzins"):
        return "interest"
    if s == "gesendet":
        return "withdrawal"
    if "steuer" in s or s == "vorabpauschale":
        return "tax"
    if "gebühr" in s:
        return "fee"
    if "sparplan" in title:
        return "savings_plan"
    for kind, pattern in _TITLE_KINDS:
        if pattern.search(title):
            return kind
    return "other"


_ACTIVITY_BADGES = {
    "savings_plan": ("pa.savings_plan", "bi-arrow-repeat", "info"),
    "sell": ("pa.sell", "bi-cart-dash", "warning"),
    "buy": ("pa.buy", "bi-cart-plus", "info"),
    "dividend": ("pa.dividend", "bi-cash-coin", "success"),
    "interest": ("pa.interest_activity", "bi-cash-coin", "success"),
    "deposit": ("pa.deposit", "bi-box-arrow-in-down", "success"),
    "withdrawal": ("pa.withdrawal", "bi-box-arrow-up", "danger"),
    "tax": ("pa.tax", "bi-receipt", "secondary"),
    "fee": ("pa.fee", "bi-receipt", "secondary"),
    "other": ("pa.activity", "bi-clock-history", "primary"),
}


def classify_activity(title_raw, subtitle_raw, lang):
    """Return (label, icon, badge_color) for a Trade Republic activity row."""
    key, icon, color = _ACTIVITY_BADGES[activity_kind(title_raw, subtitle_raw)]
    return t(key, lang), icon, color


def txn_isin(txn):
    """The instrument of a transaction, or "" if it has none."""
    return (extract_isin_from_icon(txn.get("icon") or "", txn.get("title"))
            or txn.get("isin") or txn.get("instrumentId") or "")


def parse_amount(value):
    """A transaction amount as a float; 0.0 when there is none."""
    if isinstance(value, dict):
        for key in ("amount", "value", "val"):
            if key in value:
                return parse_amount(value[key])
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = "".join(ch for ch in value if ch.isdigit() or ch in ",.-")
        if "," in cleaned and "." in cleaned:
            # The separator that comes last is the decimal one.
            thousands = "." if cleaned.rfind(",") > cleaned.rfind(".") else ","
            cleaned = cleaned.replace(thousands, "")
        cleaned = cleaned.replace(",", ".")
        try:
            return float(cleaned)
        except ValueError:
            return 0.0
    return 0.0


# Bookings that change a holding without a price of their own.
_SPLIT_SUBTITLES = {"Aktiensplit", "Bonusaktien"}
_EXCHANGE_SUBTITLES = {"Tausch", "Fusion", "Spin-off"}


def realized_profits(transactions):
    """[(date, profit)] for every sale whose purchase cost is known.

    The profit is the money received minus the average cost of the shares
    sold. A sale is left out when its cost cannot be worked out: shares that
    arrived in a merger or a transfer carry no purchase price.
    """
    held = {}  # isin -> [shares, cost], or None once the cost is unknown
    result = []
    for txn in sorted(transactions or [], key=lambda x: str(x.get("timestamp") or "")):
        subtitle = txn.get("subtitle") or ""
        isin = txn_isin(txn)
        shares = parse_amount(txn.get("shares"))
        if isin and subtitle in END_SUBTITLES:
            # Expired or repaid: what came in, minus everything it had cost.
            position = held.pop(isin, None)
            if position and position[0] > 0:
                result.append((str(txn.get("timestamp") or "")[:10],
                               abs(parse_amount(txn.get("amount"))) - position[1]))
            continue
        if not isin or shares <= 0:
            continue
        if subtitle in _EXCHANGE_SUBTITLES:
            held[isin] = None
            continue
        position = held.setdefault(isin, [0.0, 0.0])
        if position is None:
            continue
        amount = abs(parse_amount(txn.get("amount")))
        if subtitle in _SPLIT_SUBTITLES or activity_kind("", subtitle) in ("buy", "savings_plan"):
            position[0] += shares
            position[1] += amount
        elif subtitle == "Reverse Split":
            position[0] = max(0.0, position[0] - shares)
        elif activity_kind("", subtitle) == "sell":
            if shares > position[0] * 1.001:
                held[isin] = None
                continue
            cost = position[1] * min(1.0, shares / position[0])
            position[0] = max(0.0, position[0] - shares)
            position[1] -= cost
            result.append((str(txn.get("timestamp") or "")[:10], amount - cost))
    return result


def _holding_steps(position, transactions, prices):
    """(date, shares held, capital put in) after every trade in a position.

    None when the trades do not add up to the shares held today, for example
    after a transfer from another bank.
    """
    steps, shares, capital = [], 0.0, 0.0
    for day, count, amount in _position_trades(position, transactions, prices):
        shares += count
        capital += amount if count > 0 else -amount
        steps.append((day, shares, capital))
    quantity = float(position.get("quantity") or 0)
    if not steps or quantity <= 0 or abs(shares - quantity) > 0.01 * quantity:
        return None
    return steps


def build_filtered_history(positions, position_histories, selected_classes, transactions=None):
    """Daily value and capital of the open positions in the chosen classes.

    A position counts from its first trade, with the shares held on each day.
    Counting today's shares and cost from the first day of the portfolio made
    every later purchase look like a sudden gain. Where the trades are not
    known, today's holding counts from the first day it has a price.
    """
    by_isin = {}
    for txn in transactions or []:
        by_isin.setdefault(txn_isin(txn), []).append(txn)

    parts = []
    for pos in positions:
        isin = pos.get("isin", "")
        points = (position_histories.get(isin) or {}).get("history") or []
        prices = {p["date"]: p["price"] for p in points
                  if p.get("date") and (p.get("price") or 0) > 0}
        if get_position_asset_class(pos) not in selected_classes or not prices:
            continue
        steps = _holding_steps(pos, by_isin.get(isin, []), prices)
        if steps is None:
            quantity = float(pos.get("quantity") or 0)
            cost = pos.get("invested")
            if cost is None:
                cost = quantity * float(pos.get("averageBuyIn") or 0)
            steps = [(min(prices), quantity, float(cost))]
        held = pd.DataFrame(steps, columns=["date", "shares", "capital"])
        held = held.drop_duplicates("date", keep="last").set_index("date")
        parts.append((pd.Series(prices), held))
    if not parts:
        return []

    days = sorted(set().union(*(set(p.index) | set(h.index) for p, h in parts)))
    value = pd.Series(0.0, index=days)
    capital = pd.Series(0.0, index=days)
    for prices, held in parts:
        held = held.reindex(days).ffill().fillna(0.0)
        # A trade can be booked a day before the first known price.
        price = prices.reindex(days).ffill().bfill()
        value += held["shares"] * price
        capital += held["capital"]
    return [{"date": day, "value": float(value[day]), "invested": float(capital[day])}
            for day in days if value[day] > 0]


# Timeframe pill-bar constants (shared between layout and callbacks)
_TF_IDS  = ["tf-1w", "tf-1m", "tf-ytd", "tf-1y", "tf-3y", "tf-5y", "tf-max"]
_TF_VALS = ["1W",    "1M",    "YTD",    "1Y",    "3Y",    "5Y",    "MAX"]


# Small in-memory cache to avoid re-building identical figures on page refresh.
# Keyed by (cached_at, chart_type, range, benchmarks, include_benchmarks).
_FIG_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_FIG_CACHE_MAX = 24
_DEBUG_WRITE_COMPARE_SUMMARY = False


def _fig_cache_get(key: str):
    try:
        fig_dict = _FIG_CACHE.get(key)
        if fig_dict is None:
            return None
        _FIG_CACHE.move_to_end(key)
        return fig_dict
    except Exception:
        return None


def _fig_cache_set(key: str, fig_dict: dict):
    try:
        _FIG_CACHE[key] = fig_dict
        _FIG_CACHE.move_to_end(key)
        while len(_FIG_CACHE) > _FIG_CACHE_MAX:
            _FIG_CACHE.popitem(last=False)
    except Exception:
        pass


# Chart series colors: a CVD-validated categorical set (checked with a palette
# validator; worst adjacent pair ΔE ≥ 9 under CVD simulation). Color follows
# the entity: the portfolio is always violet, each index keeps its hue.
_PORTFOLIO_COLOR = "#4a3aa7"
_BENCHMARK_COLORS = {
    "^GSPC": "#2a78d6",   # S&P 500: blue
    "^IXIC": "#eb6834",   # NASDAQ: orange
    "URTH": "#1baf7a",    # MSCI World: aqua
    "^GDAXI": "#eda100",  # DAX: yellow
    "^STOXX": "#e87ba4",  # STOXX 600: magenta
    "BTC-EUR": BENCHMARKS["BTC-EUR"]["color"],
    "4GLD.DE": BENCHMARKS["4GLD.DE"]["color"],
}


def _source_name(source, lang):
    """"Yahoo Finance (SAP.DE)", or that there are only the user's own trades."""
    name = {"traderepublic": "Trade Republic", "yahoo": "Yahoo Finance",
            "coingecko": "CoinGecko"}.get(source.get("source"))
    return f"{name} ({source.get('symbol')})" if name else t("pa.calc_trades_only", lang)


def calculation_details(data, windows, last_date, last_closes, lang):
    """What the comparison was calculated with, folded in below the table.

    Only what is already held is shown, nothing is fetched for it.
    """
    portfolio = data.get("data") or {}

    def day(value):
        return cu.fmt_date(pd.Timestamp(value), lang, "%d.%m.%Y" if lang == "de" else "%d %b %Y") \
            if value is not None else "-"

    def table(headers, rows):
        return html.Div(html.Table([
            html.Thead(html.Tr([html.Th(h) for h in headers])),
            html.Tbody([html.Tr([html.Td(c) for c in row]) for row in rows]),
        ], className="calc-table"), className="pcmp-wrap")

    # ── Where each security's prices come from ──
    histories = portfolio.get("positionHistories") or {}
    securities, currencies = [], []
    for pos in sorted(portfolio.get("positions") or [],
                      key=lambda p: p.get("value") or 0, reverse=True):
        held = histories.get(pos.get("isin")) or {}
        source = held.get("priceSource")
        if not source:
            continue
        currency = fx_rates.main_currency(source.get("currency") or "EUR")[0]
        currencies.append(currency)
        label = _source_name(source, lang)
        others = source.get("others")
        if others:
            currencies.append(fx_rates.main_currency(others.get("currency") or "EUR")[0])
            label = t("pa.calc_source_others", lang).format(
                source=label, others=_source_name(others, lang))
        securities.append([pos.get("name") or pos.get("isin"), label, currency,
                           day(held.get("lastClose"))])

    # ── The indices ──
    with_dividends = {True: "pa.calc_div_yes", False: "pa.calc_div_no", None: "pa.calc_div_none"}
    indices = []
    for symbol, last_close in last_closes.items():
        info = series_info(symbol)
        currencies.append(info["currency"])
        indices.append([_bench_name(symbol), f"Yahoo Finance ({info['series']})", info["currency"],
                        t(with_dividends[info["dividends"]], lang), day(last_close)])

    # ── The exchange rate at the start of every window ──
    foreign = [c for c in dict.fromkeys(currencies) if c != "EUR"]

    def rate(currency, on):
        found = fx_rates.rate_on(currency, on)
        return f"{cu.fmt_num(found[0], lang, 4)} {currency}" if found else "-"

    dates = [(t("pa.calc_end", lang), last_date)]
    dates += [(t("pa.total", lang) if name == "TOTAL" else name, windows[name]["start"])
              for name in ("1D", "1W", "1M", "3M", "YTD", "1Y", "2Y", "3Y", "5Y", "10Y", "TOTAL")
              if windows[name]["missing"] != "short"]
    windows_table = table(
        [t("pa.calc_window", lang), t("pa.calc_start", lang)]
        + [t("pa.calc_rate", lang).format(currency=c) for c in foreign],
        [[name, day(on)] + [rate(c, on) for c in foreign] for name, on in dates])

    synced = data.get("cached_at")
    if data.get("is_demo"):
        today_prices = t("pa.calc_demo", lang)
    else:
        today_prices = t("pa.calc_today", lang).format(
            day=day(synced) if synced else day(last_date))
    parts = [
        html.P(today_prices),
        html.H6(t("pa.calc_rates_title", lang)),
        html.P(t("pa.calc_rates", lang)),
        windows_table,
    ]
    if indices:
        parts += [html.H6(t("pa.calc_indices_title", lang)),
                  html.P(t("pa.calc_indices", lang)),
                  table([t("pa.calc_index", lang), t("pa.calc_source", lang),
                         t("pa.calc_currency", lang), t("pa.dividends_short", lang),
                         t("pa.calc_last_close", lang)], indices)]
    if securities:
        parts += [html.H6(t("pa.calc_securities_title", lang)),
                  html.P(t("pa.calc_securities", lang)),
                  table([t("pa.name", lang), t("pa.calc_source", lang),
                         t("pa.calc_currency", lang), t("pa.calc_last_close", lang)], securities)]
    return html.Details([html.Summary(t("pa.calc_title", lang)),
                         html.Div(parts, className="calc-body")], className="calc-details")


def fetch_benchmark_data(symbol, start_date, end_date):
    """Fetch historical data for a benchmark using cached data."""
    try:
        # Use cached benchmark data
        df = get_benchmark_data(symbol, start_date, end_date)
        if df is not None and len(df) > 0:
            df = df.reset_index()
            return df[["Date", "Close"]]
        return None
    except Exception as e:
        _log.warning("Error fetching %s: %s", symbol, e)
        return None



def create_position_icon(position, size=32):
    """Create a simple, clean icon element for a position with colored initials.
    
    Uses a minimalistic approach with colored backgrounds based on asset class
    and initials from the position name. No external images to avoid loading issues.
    """
    asset_class = get_position_asset_class(position)
    name = position.get("name", "?")
    
    # Asset class colors
    class_colors = {
        "etf": "#3b82f6",    # Blue
        "stock": "#10b981",  # Green
        "crypto": "#f59e0b", # Orange
        "bond": "#8b5cf6",   # Purple
        "cash": "#6b7280",   # Gray
    }
    bg_color = class_colors.get(asset_class, "#6b7280")
    
    # Calculate initials for display
    words = [w for w in name.split() if w]
    if len(words) >= 2:
        initials = (words[0][0] + words[1][0]).upper()
    elif len(words) == 1 and len(words[0]) >= 2:
        initials = words[0][:2].upper()
    elif name:
        initials = name[0].upper()
    else:
        initials = "?"
    
    return html.Div(
        initials,
        style={
            "width": f"{size}px",
            "height": f"{size}px",
            "minWidth": f"{size}px",
            "display": "flex",
            "alignItems": "center",
            "justifyContent": "center",
            "color": "#fff",
            "fontSize": f"{size * 0.4}px",
            "fontWeight": "600",
            "backgroundColor": bg_color,
            "borderRadius": "6px",
            "flexShrink": "0",
        }
    )


# TR Connect Modal
def _create_tr_connect_modal(lang="en"):
    return dbc.Modal([
        dbc.ModalHeader([
            html.Div([
                html.I(className="bi bi-bank me-2"),
                t("pa.connect_tr", lang)
            ], className="d-flex align-items-center")
        ], close_button=True),
        dbc.ModalBody([
            create_tr_connector_card(lang),
        ]),
    ], id="tr-connect-modal", size="md", centered=True, className="tr-modal", is_open=False)


def create_metric_card(title, value_id, subtitle_id=None, icon=None, color_class="",
                       value_sensitive=True, subtitle_sensitive=False):
    """Create a metric card component.

    Privacy mode blurs only absolute money amounts: mark the main value
    and/or the subtitle as sensitive depending on which of them carries a
    euro amount. Percent values stay readable."""
    value_style = {
        "whiteSpace": "nowrap",
        "overflow": "hidden",
        "fontSize": "clamp(0.7rem, 14cqw, 1.25rem)",
        "fontVariantNumeric": "tabular-nums",
        "lineHeight": "1.2",
    }
    card_style = {
        "containerType": "inline-size",
    }
    value_cls = "metric-value sensitive" if value_sensitive else "metric-value"
    subtitle_cls = "metric-subtitle sensitive" if subtitle_sensitive else "metric-subtitle"
    return html.Div([
        html.Div([
            html.Div(title, className="metric-label"),
            html.Div(id=value_id, className=f"{value_cls} {color_class}",
                     children="--", style=value_style),
            html.Div(
                id=subtitle_id,
                className=subtitle_cls,
                children="",
            ) if subtitle_id else html.Div(
                className="metric-subtitle metric-subtitle-placeholder",
                children="",
            ),
        ], className="metric-content"),
    ], className="metric-card", style=card_style)


def get_position_asset_class(position):
    """Get standardized asset class for a position.
    
    Uses TR's instrumentType field first, then falls back to heuristics based on name/ISIN.
    TR instrumentType values: 'stock', 'fund', 'crypto', 'bond', 'derivative', etc.
    """
    # Check TR's instrumentType field first (most reliable)
    instrument_type = position.get("instrumentType", "")
    if instrument_type:
        type_lower = instrument_type.lower()
        if type_lower in ("fund", "etf", "etp"):
            return "etf"
        elif type_lower in ("crypto", "cryptocurrency"):
            return "crypto"
        elif type_lower in ("bond", "anleihe"):
            return "bond"
        elif type_lower in ("stock", "equity", "derivative", "warrant"):
            return "stock"
    
    # Fallback: check other potential fields
    for key in ("assetClass", "asset_class", "assetType", "type", "category"):
        value = position.get(key)
        if value:
            value_lower = str(value).lower()
            # Map to standard categories
            if any(x in value_lower for x in ["etf", "fund", "etp", "index"]):
                return "etf"
            elif any(x in value_lower for x in ["crypto", "bitcoin", "coin", "krypto"]):
                return "crypto"
            elif any(x in value_lower for x in ["bond", "anleihe", "fixed", "renten"]):
                return "bond"
            elif any(x in value_lower for x in ["stock", "equity", "aktie", "share", "derivative", "warrant", "option"]):
                return "stock"
    
    # Heuristic: check name for common patterns
    name = position.get("name", "").lower()
    isin = position.get("isin", "")
    
    # ETF patterns in name
    if any(x in name for x in [" etf", "ishares", "vanguard", "xtrackers", "lyxor", "amundi", "spdr", "invesco"]):
        return "etf"
    
    # Crypto patterns (common crypto ISINs start with certain prefixes or have crypto names)
    if any(x in name for x in ["bitcoin", "ethereum", "crypto", "btc", "eth", "solana", "cardano"]):
        return "crypto"
    
    # Bond patterns
    if any(x in name for x in ["bond", "anleihe", "treasury", "bundesanleihe"]):
        return "bond"
    
    # Default to stock for any position without clear classification
    return "stock"


# Layout for the analysis page
def layout(lang="en"):
  return dbc.Container([
    # Demo Account Banner, only visible in demo mode
    html.Div(
        [
            html.Div([
                html.Strong(t("pa.demo_account", lang)), " ",
                html.Span(t("pa.demo_banner", lang)), " ",
                html.A(t("pa.demo_login", lang), href="#", id="demo-login-link"),
                html.Span(t("pa.demo_suffix", lang), id="demo-banner-suffix"),
            ]),
            html.Div([html.I(className="bi bi-lock me-1"), t("pa.local_only", lang)],
                     id="demo-banner-local-note"),
        ],
        id="demo-banner",
        style={"display": "none"},
    ),

    # Sticky Header Bar
    html.Div([
        # Left side - compact title + metadata
        html.Div([
            html.I(className="bi bi-briefcase-fill", style={"color": "#10b981", "fontSize": "1rem"}),
            html.Span(id="header-meta", className="header-meta-compact", children=""),
            html.Span(id="data-freshness", className="header-freshness", children=""),
        ], className="header-left"),
        
        # Right side - Controls
        html.Div([
            # Sync, the demo toggle and the privacy toggle live in the menu
            # at the end of this row. The buttons themselves stay here, out
            # of sight: the menu items click them, so each action has one
            # implementation and every callback bound to them still works.
            html.Div([
                dbc.Button([
                    html.I(className="bi bi-arrow-repeat"),
                    html.Span(t("pa.sync", lang), className="ms-1"),
                ], id="sync-tr-data-btn", color="link", size="sm", className="header-icon-btn", n_clicks=0, title=t("pa.sync", lang)),

                dbc.Button([
                    html.I(className="bi bi-person-badge", id="demo-toggle-icon"),
                ], id="demo-toggle-btn", color="link", size="sm", className="header-icon-btn", n_clicks=0, title=t("pa.switch_demo", lang)),

                dbc.Button([
                    html.I(className="bi bi-eye-slash", id="privacy-icon"),
                ], id="toggle-privacy-btn", color="link", size="sm", className="header-icon-btn", n_clicks=0, title=t("pa.hide", lang)),
            ], style={"display": "none"}),

            html.Div(className="header-divider"),
            
            # Asset Class Dropdown Button
            html.Div([
                dbc.Button([
                    html.Span(id="asset-class-label", children=t("pa.all", lang)),
                    html.I(className="bi bi-chevron-down ms-1", style={"fontSize": "9px"}),
                ], id="asset-class-btn", color="link", className="header-dropdown-btn"),
                dbc.Popover([
                    dbc.PopoverBody([
                        dbc.Checklist(
                            id="asset-class-filter",
                            options=[
                                {"label": t("pa.etfs", lang), "value": "etf"},
                                {"label": t("pa.stocks", lang), "value": "stock"},
                                {"label": t("pa.crypto", lang), "value": "crypto"},
                                {"label": t("pa.bonds", lang), "value": "bond"},
                                {"label": t("pa.cash", lang), "value": "cash"},
                            ],
                            value=["etf", "stock", "crypto", "bond"],  # Cash excluded by default
                            className="header-checklist",
                        ),
                    ], className="p-2"),
                ], id="asset-class-popover", target="asset-class-btn", trigger="legacy", placement="bottom-end"),
            ], className="header-dropdown-wrapper"),
            
            # Benchmark Dropdown Button  
            html.Div([
                dbc.Button([
                    html.Span(id="benchmark-label", children=t("pa.bench", lang)),
                    html.I(className="bi bi-chevron-down ms-1", style={"fontSize": "9px"}),
                ], id="benchmark-btn", color="link", className="header-dropdown-btn"),
                dbc.Popover([
                    dbc.PopoverBody([
                        dbc.Checklist(
                            id="benchmark-selector",
                            options=[
                                {"label": info["name"], "value": symbol}
                                for symbol, info in BENCHMARKS.items()
                            ],
                            value=list(BENCHMARKS.keys()),
                            className="header-checklist",
                        ),
                    ], className="p-2"),
                ], id="benchmark-popover", target="benchmark-btn", trigger="legacy", placement="bottom-end"),
            ], className="header-dropdown-wrapper"),
            
            html.Div(className="header-divider"),
            
            # Timeframe Pill Bar (inline buttons like Finanzfluss)
            html.Div([
                dbc.ButtonGroup([
                    dbc.Button("1W",  id="tf-1w",  n_clicks=0, size="sm", outline=True, color="light", className="tf-pill"),
                    dbc.Button("1M",  id="tf-1m",  n_clicks=0, size="sm", outline=True, color="light", className="tf-pill"),
                    dbc.Button("YTD", id="tf-ytd", n_clicks=0, size="sm", outline=True, color="light", className="tf-pill active"),
                    dbc.Button("1Y",  id="tf-1y",  n_clicks=0, size="sm", outline=True, color="light", className="tf-pill"),
                    dbc.Button("3Y",  id="tf-3y",  n_clicks=0, size="sm", outline=True, color="light", className="tf-pill"),
                    dbc.Button("5Y",  id="tf-5y",  n_clicks=0, size="sm", outline=True, color="light", className="tf-pill"),
                    dbc.Button(t("pa.all", lang), id="tf-max", n_clicks=0, size="sm", outline=True, color="light", className="tf-pill"),
                ], className="timeframe-btn-group", size="sm"),
            ], className="timeframe-pill-bar"),

            html.Div(className="header-divider"),

            # The actions menu, at the end of the bar on every width.
            html.Div([
                dbc.Button(html.I(className="bi bi-list"),
                           id="pa-actions-btn", color="link", size="sm",
                           className="header-icon-btn pa-actions-btn",
                           n_clicks=0, title=t("pa.actions", lang)),
                dbc.Popover(dbc.PopoverBody([
                    html.Button([html.I(className="bi bi-arrow-repeat me-2"),
                                 t("pa.sync", lang)],
                                id="pa-menu-sync", className="pa-menu-item", n_clicks=0),
                    html.Button([html.I(className="bi bi-eye-slash me-2"),
                                 html.Span(t("pa.hide_values", lang), id="pa-menu-privacy-label")],
                                id="pa-menu-privacy", className="pa-menu-item", n_clicks=0),
                    html.Button([html.I(className="bi bi-person-badge me-2"),
                                 html.Span(t("pa.switch_demo", lang), id="pa-menu-demo-label")],
                                id="pa-menu-demo", className="pa-menu-item", n_clicks=0),
                    html.Div(className="pa-menu-sep"),
                    html.Button([html.I(className="bi bi-trash me-2"),
                                 t("pa.clear_data", lang)],
                                id="pa-menu-clear", className="pa-menu-item pa-menu-danger",
                                n_clicks=0),
                ], className="p-1"), id="pa-actions-popover", target="pa-actions-btn",
                    trigger="legacy", placement="bottom-end"),
            ], className="header-dropdown-wrapper pa-actions"),
        ], className="header-right"),
    ], className="sticky-header"),
    
    # ── Nothing to show ──
    # Switching to the real account when nothing has been synced used to
    # leave the demo portfolio on screen with the banner gone, so the demo
    # holdings read as the user's own. Say there is no data and offer the
    # one action that fixes it.
    html.Div([
        html.Div([
            html.I(className="bi bi-inbox pa-empty-icon"),
            html.H4(t("pa.no_data_title", lang), className="pa-empty-title"),
            html.P(t("pa.no_data_body", lang), className="pa-empty-body"),
            dbc.Button([html.I(className="bi bi-arrow-repeat me-2"),
                        t("pa.no_data_sync", lang)],
                       id="pa-empty-sync-btn", color="primary", n_clicks=0),
            html.Div(
                html.Button(t("pa.no_data_demo", lang), id="pa-empty-demo-btn",
                            className="pa-empty-link", n_clicks=0),
                className="mt-3"),
        ], className="pa-empty-inner"),
    ], id="pa-no-data", className="pa-empty", style={"display": "none"}),

    # ── The dashboard itself ──
    # Hidden as a block by show_dashboard_or_empty_state when the real
    # account has no data behind it.
    html.Div([

        # Unified Top Summary Card (donut + hero + metrics in one card)
        dbc.Row([
            # Donut Chart Card
            dbc.Col([
                dbc.Card([
                    dbc.CardBody([
                        # Not `sensitive`: privacy mode keeps the donut visible and
                        # blurs only its € center annotation (style.css).
                        dcc.Graph(id="holdings-donut-chart",
                                  config={"displayModeBar": False},
                                  style={"height": "260px"}),
                    ], className="py-0 px-0"),
                ], className="card-modern h-100"),
            ], md=3, className="mb-3"),
        
            # Portfolio Summary + Metrics
            dbc.Col([
                dbc.Card([
                    dbc.CardBody([
                        dbc.Row([
                            dbc.Col([
                                html.Div([
                                    html.Div(t("pa.portfolio_value", lang), className="text-muted small"),
                                    html.Div(id="portfolio-total-value", className="fs-2 fw-bold portfolio-hero-value sensitive sensitive-strong",
                                             children="--"),
                                    html.Div(id="portfolio-total-change", className="fs-6 sensitive", children=""),
                                ], className="py-1"),
                            ], md=4, className="mb-2"),
                            dbc.Col([
                                dbc.Row([
                                    dbc.Col([
                                        create_metric_card(t("pa.invested", lang), "metric-invested"),
                                    ], width=4, className="mb-2"),
                                    dbc.Col([
                                        create_metric_card(t("pa.profit_loss", lang), "metric-profit", "metric-profit-pct"),
                                    ], width=4, className="mb-2"),
                                    dbc.Col([
                                        create_metric_card(t("pa.cash", lang), "metric-cash"),
                                    ], width=4, className="mb-2"),
                                ]),
                                dbc.Row([
                                    # Main value is a percentage (stays readable in
                                    # privacy mode); the absolute € subtitle blurs.
                                    dbc.Col([
                                        create_metric_card(t("pa.1m_return", lang), "metric-1m-return", "metric-1m-abs",
                                                           value_sensitive=False, subtitle_sensitive=True),
                                    ], width=3),
                                    dbc.Col([
                                        create_metric_card(t("pa.3m_return", lang), "metric-3m-return", "metric-3m-abs",
                                                           value_sensitive=False, subtitle_sensitive=True),
                                    ], width=3),
                                    dbc.Col([
                                        create_metric_card(t("pa.ytd_return", lang), "metric-ytd-return", "metric-ytd-abs",
                                                           value_sensitive=False, subtitle_sensitive=True),
                                    ], width=3),
                                    dbc.Col([
                                        create_metric_card(t("pa.total_return", lang), "metric-total-return", "metric-total-abs",
                                                           value_sensitive=False, subtitle_sensitive=True),
                                    ], width=3),
                                ]),
                            ], md=8, className="mb-2"),
                        ]),
                    ]),
                ], className="card-modern h-100"),
            ], md=9, className="mb-3"),
        ], className="portfolio-top-summary"),
    
        # Charts Row (Value/Drawdown + Performance)
        dbc.Row([
            # Value / Drawdown Chart
            dbc.Col([
                dbc.Card([
                    dbc.CardBody([
                        dbc.Tabs([
                            dbc.Tab(label=t("pa.value", lang), tab_id="tab-value"),
                            dbc.Tab(label=t("pa.drawdown", lang), tab_id="tab-drawdown"),
                            dbc.Tab(label=t("pa.performance", lang), tab_id="tab-performance"),
                        ], id="chart-tabs", active_tab="tab-value", className="mb-2"),

                        # The series labels live at the right end of each line on
                        # a desktop. On a phone that gutter is a third of the
                        # chart, so they move here instead and the plot gets the
                        # width back. Empty (and hidden) above the breakpoint.
                        html.Div(id="chart-legend", className="chart-legend"),

                        # Downloading a daily price series per security is the
                        # slowest stage of a sync by a wide margin, so a sync no
                        # longer does it. This says what the line is drawn from
                        # and offers the download as its own action.
                        html.Div([
                            html.Span(id="history-source", className="history-source"),
                            dbc.Button([
                                html.I(className="bi bi-calendar3 me-1"),
                                t("pa.load_history", lang),
                            ], id="load-history-btn", color="link", size="sm",
                               className="load-history-btn ms-auto",
                               title=t("pa.load_history_hint", lang), n_clicks=0),
                        ], id="history-bar", className="history-bar",
                           style={"display": "none"}),

                        # What the comparison lines are, for anyone seeing
                        # them for the first time.
                        html.Div(t("pa.benchmark_note", lang),
                                 className="chart-benchmark-note"),
                    
                        dcc.Loading([
                            # The figures are built on the server and handed to
                            # the chart by a clientside callback, so the graph
                            # alone never looks busy. The store the server
                            # writes to lives in here instead, and the spinner
                            # covers the chart for as long as that takes.
                            dcc.Store(id="chart-figures-store", storage_type="memory"),
                            dcc.Graph(
                                id="main-portfolio-chart-v2",
                                config=cu.graph_config(
                                    lang,
                                    displayModeBar=False,
                                    displaylogo=False,
                                    scrollZoom=False,
                                    doubleClick="reset",
                                    responsive=True,
                                ),
                                clear_on_unhover=True,
                                style={"height": "430px"},
                                # The chart callback swaps this to "money-axis" on
                                # the value tab; privacy mode then blurs only the €
                                # axis ticks and hover, never the chart itself.
                                className="",
                            ),
                        ], type="circle", color="#6366f1"),
                    ], className="py-2"),
                ], className="card-modern h-100"),
            ], md=12, className="mb-3"),
        ]),

        # Performance Comparison Table
        dbc.Row([
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader([
                        html.I(className="bi bi-bar-chart-line me-2"),
                        t("pa.perf_comparison", lang),
                        dbc.Button(html.I(className="bi bi-info-circle"),
                                   id="cmp-info-btn", color="link", size="sm",
                                   className="mc-info-btn"),
                        dbc.Popover([
                            dbc.PopoverHeader(t("pa.cmp_info_title", lang)),
                            dbc.PopoverBody([
                                html.P(t("pa.cmp_info_1", lang), className="mb-2"),
                                html.P(t("pa.cmp_info_2", lang), className="mb-2"),
                                html.P(t("pa.cmp_info_3", lang), className="mb-0"),
                            ]),
                        ], id="cmp-info-popover", target="cmp-info-btn",
                           trigger="legacy", placement="bottom",
                           className="mc-info-popover"),
                    ], className="card-header-modern d-flex align-items-center"),
                    dbc.CardBody([
                        html.Div(id="comparison-table-container"),
                    ], className="py-2"),
                ], className="card-modern"),
            ], md=12, className="mb-3"),
        ]),

        # Returns Summary + Recent Activity (two-column)
        dbc.Row([
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader([
                        html.I(className="bi bi-bar-chart me-2"),
                        t("pa.returns_summary", lang),
                        # Names the header timeframe the summary is scoped to.
                        dbc.Badge(id="rendite-range-badge", className="ms-auto",
                                  color="light", text_color="secondary"),
                    ], className="card-header-modern d-flex align-items-center"),
                    dbc.CardBody([
                        html.Div(id="rendite-breakdown")
                    ], className="py-2"),
                ], className="card-modern h-100"),
            ], md=5, className="mb-3"),
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader([
                        html.I(className="bi bi-clock-history me-2"),
                        t("pa.recent_activity", lang)
                    ], className="card-header-modern"),
                    dbc.CardBody([
                        html.Div(id="recent-activities-list")
                    ], className="py-2"),
                ], className="card-modern h-100"),
            ], md=7, className="mb-3"),
        ]),

        # Securities Table (full width, sortable)
        dbc.Row([
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader([
                        html.I(className="bi bi-table me-2"),
                        t("pa.securities", lang),
                        dbc.Badge(id="holdings-count", children="0", className="ms-2", color="primary", pill=True),
                        html.Span(id="winners-losers-badge", className="ms-auto"),
                    ], className="card-header-modern d-flex align-items-center"),
                    dbc.CardBody([
                        html.Div(id="securities-table-container", style={"overflowX": "auto"})
                    ], className="py-2"),
                ], className="card-modern"),
            ], md=12, className="mb-3"),
        ]),
    ], id="pa-dashboard"),
    
    # TR Connect Modal
    _create_tr_connect_modal(lang),

    # Clearing stored data is not undoable, so it asks first.
    dbc.Modal([
        dbc.ModalHeader(dbc.ModalTitle(t("pa.clear_data", lang)), close_button=True),
        dbc.ModalBody([
            html.P(t("pa.clear_data_body", lang), className="mb-2"),
            html.P(t("pa.clear_data_keep", lang), className="text-muted small mb-0"),
        ]),
        dbc.ModalFooter([
            dbc.Button(t("pa.cancel", lang), id="clear-data-cancel",
                       color="secondary", outline=True, size="sm", className="me-2"),
            dbc.Button(t("pa.clear_data_confirm", lang), id="clear-data-confirm",
                       color="danger", size="sm"),
        ]),
    ], id="clear-data-modal", is_open=False),

    # Per-security trading history, opened from the securities table
    dbc.Modal([
        dbc.ModalHeader(dbc.ModalTitle(id="sec-history-title"), close_button=True),
        dbc.ModalBody(id="sec-history-body", className="pt-2"),
        dbc.ModalFooter(
            dbc.Button(t("pa.close", lang), id="sec-history-close",
                       color="secondary", outline=True, size="sm"),
        ),
    ], id="sec-history-modal", size="lg", is_open=False, scrollable=True),

    # Hidden stores
    dcc.Store(id="selected-range", data="YTD"),
    dcc.Store(id="securities-sort", data={"col": "value", "asc": False}),
    dcc.Store(id="securities-data", data=[]),
    dcc.Store(id="privacy-mode", data=False),
    # Bumped when the user clears their data, so secure_store.js knows to drop
    # the encrypted vault entry too.
    dcc.Store(id="clear-data-done", data=0),
    # All three chart figures (value/drawdown/performance), built together on
    # data changes; switching tabs just picks one clientside, no round trip.
    # True on a phone-width viewport. A store rather than a matchMedia call
    # inside the chart callback, because Dash only reruns a callback when an
    # input changes and the window is not an input: without this a rotation
    # would leave the chart laid out for the old width.
    dcc.Store(id="narrow-screen", storage_type="memory", data=False),
    dcc.Interval(id="viewport-poll", interval=1000),
    # tr-session-data / tr-auth-step / tr-check-creds-trigger live in the TR
    # connector layout (components/tr_connector.py), defining them here too
    # would duplicate their ids in the rendered tree.
    html.Div(id="comparison-page", style={"display": "none"}),
    
    # Hidden placeholders for removed outputs still referenced by callbacks
    html.Div(id="holdings-list", style={"display": "none"}),
    html.Div(id="top-movers-list", style={"display": "none"}),
    html.Div(id="metric-positions", style={"display": "none"}),
    
], fluid=True, className="portfolio-analysis-page", id="portfolio-analysis-root")


def register_callbacks(app):
    """Register callbacks for the portfolio analysis page."""
    
    # Register TR connector callbacks
    register_tr_callbacks(app)
    
    # ── Clear page-derived table data when the user id resets ──
    # Single-user app: current-user-store holds a constant id, so this is a
    # defensive guard that only clears if the store is ever emptied.
    @app.callback(
        Output("securities-data", "data", allow_duplicate=True),
        Input("current-user-store", "data"),
        State("portfolio-data-store", "data"),
        prevent_initial_call=True,
    )
    def _on_user_change(current_user, portfolio_data):
        """Clear page-derived table data if the user id is cleared."""
        if current_user is None:
            return []           # clear securities table
        return no_update
    
    # (debug clientside callbacks removed)
    
    # ── Mirror real portfolio data into the browser-only backup ──
    # Any time real (non-demo) data lands in the live store, copy it to the
    # localStorage backup so it survives reloads with no server round-trip.
    @app.callback(
        Output("local-portfolio-backup", "data"),
        Input("portfolio-data-store", "data"),
        [State("demo-mode", "data"),
         State("current-user-store", "data")],
        prevent_initial_call=True,
    )
    def mirror_real_portfolio(portfolio_data, demo_mode, current_user):
        """Copy the portfolio into the browser's own store, whole.

        The store carries a lean payload, so the bulk is taken from the
        working copy this process is holding. The browser's copy is the only
        one that lasts: nothing of it is written to this machine.
        """
        uid = auth.current_uid(current_user)
        if demo_mode or not uid or not _is_real_portfolio(portfolio_data):
            return no_update
        whole = _full_portfolio(portfolio_data)
        if not whole or whole.get("data", {}).get("lean"):
            # This process is not holding the bulk, so it cannot complete the
            # payload. Writing what it has would overwrite the browser's copy
            # with a stripped one, and the browser's is the only copy there
            # is. Leave it alone; the worker that has it will do this.
            return no_update
        return _wrap_backup(uid, json.dumps(whole))

    # ── Hydrate the view from the (decrypted) browser backup ──
    # When the encrypted vault restores the backup on load/login, surface it in
    # the live store and exit demo. Guarded so it can't loop with the mirror.
    @app.callback(
        [Output("portfolio-data-store", "data", allow_duplicate=True),
         Output("demo-mode", "data", allow_duplicate=True)],
        Input("local-portfolio-backup", "data"),
        [State("portfolio-data-store", "data"),
         State("demo-mode", "data"),
         State("current-user-store", "data")],
        prevent_initial_call=True,
    )
    def hydrate_from_backup(local_backup, portfolio, demo_mode, current_user):
        uid = auth.current_uid(current_user)
        backup = _backup_for_uid(local_backup, uid)
        if not backup:
            raise PreventUpdate
        # Already showing this user's real data → nothing to do (prevents loops).
        if not demo_mode and _is_real_portfolio(portfolio):
            raise PreventUpdate
        return backup, False

    # NOTE: there used to be a load-initial-data callback here that filled
    # portfolio-data-store with demo JSON on a 500 ms one-shot interval. It
    # raced the vault restore: its response could land AFTER on_vault_settled
    # had already hydrated real data and set demo-mode=False, leaving demo
    # data on screen with the demo banner hidden. on_vault_settled covers
    # every case it handled (locked → demo, restored → real, empty → pytr
    # cache → demo), each together with a consistent demo-mode value, so the
    # racer is gone.

    # Modal: close on successful sync
    @app.callback(
        Output("tr-connect-modal", "is_open"),
        Input("portfolio-data-store", "data"),
        State("tr-connect-modal", "is_open"),
        prevent_initial_call=True,
    )
    def toggle_tr_modal(portfolio_data, is_open):
        # Close TR modal when data loads successfully
        if portfolio_data:
            try:
                data = json.loads(portfolio_data) if isinstance(portfolio_data, str) else portfolio_data
                if data.get("success"):
                    return False
            except:
                pass
        return is_open

    # "Log in" link in demo banner, page-level click handler.
    # Logged out -> open the local login modal. Logged in -> open the TR connect
    # modal so the user can sync real data.
    @app.callback(
        Output("tr-connect-modal", "is_open", allow_duplicate=True),
        Input("demo-login-link", "n_clicks"),
        State("current-user-store", "data"),
        prevent_initial_call=True,
    )
    def handle_demo_login_click(n_clicks, current_user):
        if not n_clicks:
            raise PreventUpdate
        if auth.current_uid(current_user):
            return True
        raise PreventUpdate

    # Logged out: press the sidebar's login button, so the window opens the
    # same way from both places (components/auth_modal.py).
    app.clientside_callback(
        """
        function(n, uid) {
            if (n && !uid) {
                var btn = document.getElementById("open-login-btn");
                if (btn) btn.click();
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output("demo-login-link", "title"),
        Input("demo-login-link", "n_clicks"),
        State("current-user-store", "data"),
        prevent_initial_call=True,
    )
    
    # ── Auto-reset demo mode once the vault has settled ──
    # This is the SINGLE source of truth for demo-mode transitions on auth
    # changes. Everything else only reads demo-mode.
    #
    # Driven by vault-restore-state, which assets/secure_store.js writes AFTER
    # it has attempted to decrypt the browser vault, never by the raw auth
    # transition. When this fires, local-portfolio-backup already holds
    # whatever the vault had for the active user, so deciding demo-vs-real
    # cannot race the async client-side decrypt (the old race intermittently
    # showed demo data on reload even though the vault held a real portfolio).
    @app.callback(
        [Output("demo-mode", "data"),
         Output("portfolio-data-store", "data", allow_duplicate=True),
         Output("tr-encrypted-creds", "data", allow_duplicate=True)],
        Input("vault-restore-state", "data"),
        [State("demo-mode", "data"),
         State("local-portfolio-backup", "data")],
        prevent_initial_call=True,
    )
    def on_vault_settled(restore_state, demo_mode, local_backup):
        """Hydrate the portfolio from local storage and exit demo when data exists.

        The browser-only backup is the durable home for synced data; fall back to
        the local pytr cache from a previous sync. TR credentials already live in
        the browser, so they are left untouched (no_update).
        """
        if not isinstance(restore_state, dict):
            raise PreventUpdate
        uid = restore_state.get("uid")
        # Locked / logged out → demo, and clear any browser-held TR credentials.
        if not uid or restore_state.get("status") == "locked":
            return True, _load_demo_lean(), None

        # Remember the TR reconnect token on the per-user server connection so
        # the connect modal can prefill the phone number and offer a proper
        # reconnect. The restore payload is the one channel that reliably
        # carries vault data to the server (store-written values can arrive
        # stale in later callback dispatches).
        creds = restore_state.get("tr_creds")
        if creds:
            try:
                from components.tr_api import get_connection
                get_connection(uid).set_credentials_from_encrypted(creds)
            except Exception as e:
                _log.warning("Could not restore TR reconnect token: %s", e)

        # Prefer the payload carried in the restore event itself: it is an
        # Input, so it is always current, while the local-portfolio-backup
        # State can be a snapshot taken before the restore was committed.
        backup = (_backup_for_uid(restore_state.get("portfolio"), uid)
                  or _backup_for_uid(local_backup, uid))
        # The server-side cache is the other copy of the same thing, and it
        # is the one a sync writes first, so it can be the newer of the two
        # (or the only one, if the vault is empty or was never written).
        best = _fresher(backup, _held_portfolio(uid))
        if best:
            return False, best, no_update

        # No real data anywhere yet, keep demo mode so the banner stays visible
        return True, _load_demo_lean(), no_update

    # ── Demo mode toggle (manual button) ──
    @app.callback(
        [Output("demo-mode", "data", allow_duplicate=True),
         Output("portfolio-data-store", "data", allow_duplicate=True)],
        Input("demo-toggle-btn", "n_clicks"),
        [State("demo-mode", "data"),
         State("current-user-store", "data"),
         State("local-portfolio-backup", "data")],
        prevent_initial_call=True,
    )
    def toggle_demo_mode(n_clicks, demo_mode, current_user, local_backup):
        if not n_clicks:
            raise PreventUpdate
        new_mode = not demo_mode
        if new_mode:
            return True, _load_demo_lean()
        else:
            uid = auth.current_uid(current_user)
            # Back to real: whichever copy of the real portfolio is newer.
            best = _fresher(_backup_for_uid(local_backup, uid),
                            _held_portfolio(uid))
            # Nothing to switch to. This used to return no_update, which left
            # the demo portfolio on screen with demo mode off and the banner
            # gone: the demo holdings then read as the user's own account.
            return (False, best) if best else (False, NO_DATA)

    # ── The browser hands its copy back ──
    # The durable copy of a portfolio is the browser's; this machine keeps
    # only a working copy in memory, which is empty after a restart and on
    # any worker that has not seen this account. The vault restore already
    # carries the whole thing, so that is the moment to put it back, and it
    # costs no extra request.
    @app.callback(
        Output("vault-seed-dummy", "data"),
        Input("vault-restore-state", "data"),
        prevent_initial_call=True,
    )
    def seed_server_copy(restore_state):
        if not isinstance(restore_state, dict):
            raise PreventUpdate
        uid = restore_state.get("uid")
        wrapped = restore_state.get("portfolio")
        if not uid or not wrapped:
            raise PreventUpdate
        try:
            wrap = json.loads(wrapped) if isinstance(wrapped, str) else wrapped
            payload = wrap.get("portfolio") if isinstance(wrap, dict) else None
            parsed = json.loads(payload) if isinstance(payload, str) else payload
        except Exception:
            raise PreventUpdate
        if not isinstance(parsed, dict) or parsed.get("is_demo"):
            raise PreventUpdate
        from components.tr_api import seed_portfolio
        if not seed_portfolio(uid, parsed):
            raise PreventUpdate
        _log.info("Restored the working copy from the browser")
        return True

    # ── The data is on the server; put it on the page ──
    # Everything else that fills the store depends on a hand-off landing:
    # the sync result reaching the browser, or the encrypted vault decrypting
    # and restoring. Both can fail, and when they do the user is looking at
    # an empty account with their portfolio sitting on the server, with only
    # "sync again" on offer. This asks the server directly whenever the page
    # ends up on the real account with nothing in it.
    @app.callback(
        [Output("portfolio-data-store", "data", allow_duplicate=True),
         Output("demo-mode", "data", allow_duplicate=True)],
        [Input("portfolio-data-store", "data"),
         Input("current-user-store", "data")],
        State("demo-mode", "data"),
        prevent_initial_call=True,
    )
    def restore_from_server(portfolio, current_user, demo_mode):
        # Only when the page has nothing at all. Demo data on screen is a
        # choice the user made, and the demo-mode flag alone is not enough to
        # see that: this callback is triggered by the same store the toggle
        # writes, and reading the flag as State raced it, so switching to
        # demo got undone a beat later.
        if demo_mode or _is_real_portfolio(portfolio) or _is_demo_payload(portfolio):
            raise PreventUpdate
        uid = auth.current_uid(current_user)
        held = _held_portfolio(uid)
        if not held:
            raise PreventUpdate            # genuinely nothing synced
        return held, False

    # ── Dashboard, or an honest empty state ──
    @app.callback(
        [Output("pa-dashboard", "style"),
         Output("pa-no-data", "style")],
        [Input("portfolio-data-store", "data"),
         Input("demo-mode", "data")],
        prevent_initial_call=False,
    )
    def show_dashboard_or_empty_state(portfolio, demo_mode):
        return _dashboard_visibility(portfolio, demo_mode)

    # ── Demo banner visibility ──
    @app.callback(
        [Output("demo-banner", "style"),
         Output("demo-toggle-btn", "title"),
         Output("demo-toggle-icon", "className"),
         Output("demo-login-link", "children"),
         Output("demo-banner-suffix", "children")],
        [Input("demo-mode", "data"),
         Input("current-user-store", "data")],
        State("lang-store", "data"),
        prevent_initial_call=False,
    )
    def update_demo_banner(demo_mode, current_user, lang_data):
        lang = get_lang(lang_data)
        show_demo = demo_mode or not current_user
        uid = auth.current_uid(current_user)

        banner_style = {"display": "block" if show_demo else "none"}
        # Choose link label + suffix based on whether user is logged in
        if uid:
            link_text = t("pa.demo_login_connected", lang)
            suffix_text = t("pa.demo_suffix_connected", lang)
        else:
            link_text = t("pa.demo_login", lang)
            suffix_text = t("pa.demo_suffix", lang)

        if show_demo:
            return (banner_style, t("pa.switch_real", lang), "bi bi-briefcase-fill",
                    link_text, suffix_text)
        return (banner_style, t("pa.switch_demo", lang), "bi bi-person-badge",
                link_text, suffix_text)
    
    # Sync button: if connected → sync; if not logged in → login; if not connected → open TR modal
    @app.callback(
        [Output("portfolio-data-store", "data", allow_duplicate=True),
         Output("sync-tr-data-btn", "children"),
         Output("sync-tr-data-btn", "disabled"),
         Output("tr-connect-modal", "is_open", allow_duplicate=True),
         Output("demo-mode", "data", allow_duplicate=True),
         Output("tr-initial-view", "style", allow_duplicate=True),
         Output("tr-otp-view", "style", allow_duplicate=True),
         Output("tr-syncing-view", "style", allow_duplicate=True),
         Output("tr-connected-view", "style", allow_duplicate=True),
         Output("tr-auth-step", "data", allow_duplicate=True),
         Output("tr-connection-status", "className", allow_duplicate=True),
         Output("tr-status-text", "children", allow_duplicate=True)],
        Input("sync-tr-data-btn", "n_clicks"),
        [State("tr-encrypted-creds", "data"),
         State("tr-connect-modal", "is_open"),
         State("current-user-store", "data"),
         State("lang-store", "data")],
        prevent_initial_call=True,
    )
    def sync_data(n_clicks, encrypted_creds, modal_open, current_user, lang_data):
        if not n_clicks:
            raise PreventUpdate

        uid = auth.current_uid(current_user)

        from components.tr_api import (awaiting_code, reconnect, is_connected,
                                       start_fetch_async)

        # If not connected, try silent reconnect with stored creds. Not while a
        # code is out: the window then opens on the code field.
        if not is_connected(user_id=uid) and encrypted_creds and not awaiting_code(uid):
            reconnect(encrypted_creds, user_id=uid)

        # Still not connected? Open TR Connect modal
        if not is_connected(user_id=uid):
            return (no_update, no_update, False, True, no_update,
                    no_update, no_update, no_update, no_update,
                    no_update, no_update, no_update)

        # Connected, so sync in the background. Waiting for the fetch here
        # held this request open for minutes and Azure's ~230 s gateway limit
        # killed it with a 504 while the backend kept working. Instead the TR
        # modal opens on its syncing view (live progress via the poll) and
        # deliver_sync_result flips the UI when the sync lands.
        start_fetch_async(user_id=uid, flow="refresh")
        return (no_update, no_update, False, True, no_update,
                {"display": "none"}, {"display": "none"},
                {"display": "block"}, {"display": "none"},
                "syncing", "connection-status syncing",
                t("tr.st_syncing", get_lang(lang_data)))
    
    # ── The actions menu ──
    # Each item clicks the real button, which is still in the DOM behind a
    # hidden wrapper rather than removed, so every existing callback keeps
    # working and there is one implementation of each action.
    # The empty state's buttons work the same way: they click the real
    # controls in the header rather than duplicating what those do.
    for _item, _target in (("pa-empty-sync-btn", "sync-tr-data-btn"),
                           ("pa-empty-demo-btn", "demo-toggle-btn")):
        app.clientside_callback(
            """
            function(n) {
                if (!n) { return window.dash_clientside.no_update; }
                const b = document.getElementById("%s");
                if (b) { b.click(); }
                return window.dash_clientside.no_update;
            }
            """ % _target,
            Output(_item, "data-clicked"),
            Input(_item, "n_clicks"),
            prevent_initial_call=True,
        )

    for _item, _target in (("pa-menu-sync", "sync-tr-data-btn"),
                           ("pa-menu-privacy", "toggle-privacy-btn"),
                           ("pa-menu-demo", "demo-toggle-btn")):
        app.clientside_callback(
            """
            function(n) {
                if (!n) { return window.dash_clientside.no_update; }
                const b = document.getElementById("%s");
                if (b) { b.click(); }
                return false;   // close the menu
            }
            """ % _target,
            Output("pa-actions-popover", "is_open", allow_duplicate=True),
            Input(_item, "n_clicks"),
            prevent_initial_call=True,
        )

    # The menu labels track the same state the buttons do, so the menu never
    # offers "Hide values" while they are already hidden.
    @app.callback(
        [Output("pa-menu-privacy-label", "children"),
         Output("pa-menu-demo-label", "children")],
        [Input("privacy-mode", "data"), Input("demo-mode", "data")],
        State("lang-store", "data"),
        prevent_initial_call=False,
    )
    def update_menu_labels(private, demo_mode, lang_data):
        lang = get_lang(lang_data)
        return (t("pa.show" if private else "pa.hide_values", lang),
                t("pa.switch_real" if demo_mode else "pa.switch_demo", lang))

    # ── Clear stored data ──
    @app.callback(
        Output("clear-data-modal", "is_open"),
        [Input("pa-menu-clear", "n_clicks"),
         Input("clear-data-cancel", "n_clicks"),
         Input("clear-data-confirm", "n_clicks")],
        prevent_initial_call=True,
    )
    def toggle_clear_modal(open_click, cancel, confirm):
        return dash.callback_context.triggered_id == "pa-menu-clear"

    @app.callback(
        [Output("portfolio-data-store", "data", allow_duplicate=True),
         Output("demo-mode", "data", allow_duplicate=True),
         Output("local-portfolio-backup", "data", allow_duplicate=True),
         Output("tr-encrypted-creds", "data", allow_duplicate=True),
         Output("clear-data-done", "data")],
        Input("clear-data-confirm", "n_clicks"),
        State("current-user-store", "data"),
        prevent_initial_call=True,
    )
    def clear_stored_data(n_clicks, current_user):
        if not n_clicks:
            raise PreventUpdate
        uid = auth.current_uid(current_user)
        if uid:
            try:
                from components.tr_api import clear_user_data
                clear_user_data(user_id=uid)
            except Exception as exc:
                _log.warning("Could not clear server-side data for %s: %s", uid, exc)
        # Back to demo, with the browser-held copies dropped as well. The
        # vault entry itself is removed clientside (see assets/secure_store.js).
        return _load_demo_lean(), True, None, None, (n_clicks or 0)

    # ── Daily price history: what the chart is drawn from, and the
    #    action that upgrades it. ──
    @app.callback(
        [Output("history-bar", "style"),
         Output("history-source", "children"),
         Output("load-history-btn", "children")],
        [Input("portfolio-data-store", "data"),
         Input("current-user-store", "data")],
        State("lang-store", "data"),
        prevent_initial_call=False,
    )
    def update_history_bar(data_json, current_user, lang_data):
        lang = get_lang(lang_data)
        label = [html.I(className="bi bi-calendar3 me-1"), t("pa.load_history", lang)]
        # Demo data has no prices to fetch, and neither has a visitor who is
        # not logged in, so the whole bar stays out of the way.
        if not auth.current_uid(current_user):
            return {"display": "none"}, "", label
        try:
            data = json.loads(data_json) if isinstance(data_json, str) else data_json
            portfolio = (data or {}).get("data") or {}
        except Exception:
            portfolio = {}
        if not portfolio.get("positions"):
            return {"display": "none"}, "", label
        detailed = bool(portfolio.get("detailedHistory"))
        source = t("pa.history_daily" if detailed else "pa.history_trades", lang)
        return {}, source, label

    @app.callback(
        [Output("load-history-btn", "children", allow_duplicate=True),
         Output("load-history-btn", "disabled"),
         Output("tr-connect-modal", "is_open", allow_duplicate=True),
         Output("tr-initial-view", "style", allow_duplicate=True),
         Output("tr-otp-view", "style", allow_duplicate=True),
         Output("tr-syncing-view", "style", allow_duplicate=True),
         Output("tr-connected-view", "style", allow_duplicate=True),
         Output("tr-auth-step", "data", allow_duplicate=True),
         Output("tr-connection-status", "className", allow_duplicate=True),
         Output("tr-status-text", "children", allow_duplicate=True)],
        Input("load-history-btn", "n_clicks"),
        [State("tr-encrypted-creds", "data"),
         State("current-user-store", "data"),
         State("lang-store", "data")],
        prevent_initial_call=True,
    )
    def load_daily_history(n_clicks, encrypted_creds, current_user, lang_data):
        if not n_clicks:
            raise PreventUpdate
        lang = get_lang(lang_data)
        uid = auth.current_uid(current_user)

        from components.tr_api import reconnect, is_connected, start_fetch_async

        if not is_connected(user_id=uid) and encrypted_creds:
            reconnect(encrypted_creds, user_id=uid)
        if not is_connected(user_id=uid):
            # Same fallback as the sync button: no session, so ask for one.
            return (no_update, False, True, no_update, no_update, no_update,
                    no_update, no_update, no_update, no_update)

        # Identical machinery to a sync, including the progress poll and
        # deliver_sync_result; only the flag and the flow name differ.
        start_fetch_async(user_id=uid, flow="history", detailed_history=True)
        return (
            [dbc.Spinner(size="sm", spinner_class_name="me-2"),
             t("pa.load_history_running", lang)],
            True, True,
            {"display": "none"}, {"display": "none"},
            {"display": "block"}, {"display": "none"},
            "syncing", "connection-status syncing", t("tr.st_daily_prices", lang),
        )

    # Update metrics when data changes
    @app.callback(
        [Output("portfolio-total-value", "children"),
         Output("portfolio-total-change", "children"),
         Output("portfolio-total-change", "className"),
         Output("metric-invested", "children"),
         Output("metric-profit", "children"),
         Output("metric-profit", "className"),
         Output("metric-profit-pct", "children"),
         Output("metric-cash", "children")],
        [Input("portfolio-data-store", "data"),
         Input("asset-class-filter", "value")],
        State("lang-store", "data"),
        prevent_initial_call=False
    )
    def update_metrics(data_json, asset_class, lang_data):
        lang = get_lang(lang_data)
        zero = cu.fmt_eur(0, lang)
        if not data_json:
            return (zero, "", "fs-5", zero, zero, "metric-value sensitive", "", zero)

        try:
            data = json.loads(data_json) if isinstance(data_json, str) else data_json
            if not data.get("success") or not data.get("data"):
                raise ValueError("No data")

            portfolio = data["data"]
            total_value = portfolio.get("totalValue", 0)
            invested = portfolio.get("investedAmount", 0)
            profit = portfolio.get("totalProfit", 0)
            profit_pct = portfolio.get("totalProfitPercent", 0)
            cash = portfolio.get("cash", 0)

            # Format values (locale-aware: de -> "1.234,56 €", en -> "€1,234.56")
            value_str = cu.fmt_eur(total_value, lang)
            invested_str = cu.fmt_eur(invested, lang)
            profit_str = cu.fmt_eur(profit, lang, signed=True)
            profit_pct_str = cu.fmt_pct(profit_pct, lang, signed=True)
            cash_str = cu.fmt_eur(cash, lang)

            # Change styling. The € amount and the % live in separate spans so
            # privacy mode can blur the amount while the % stays readable.
            change_class = "fs-5 text-success" if profit >= 0 else "fs-5 text-danger"
            profit_class = "metric-value text-success sensitive" if profit >= 0 else "metric-value text-danger sensitive"
            change_str = html.Span([
                html.I(className=f"bi bi-{'arrow-up' if profit >= 0 else 'arrow-down'}-right me-1"),
                html.Span(cu.fmt_eur(profit, lang, signed=True), className="sensitive"),
                f" ({cu.fmt_pct(profit_pct, lang, signed=True)})",
            ])

            return (value_str, change_str, change_class, invested_str, profit_str,
                    profit_class, profit_pct_str, cash_str)

        except Exception as e:
            _log.warning("Error updating metrics: %s", e)
            return (zero, "", "fs-5", zero, zero, "metric-value sensitive", "", zero)
    
    # Donut chart for holdings breakdown
    @app.callback(
        Output("holdings-donut-chart", "figure"),
        [Input("portfolio-data-store", "data"),
         Input("asset-class-filter", "value")],
        State("lang-store", "data"),
        prevent_initial_call=False
    )
    def update_donut_chart(data_json, asset_class, lang_data):
        lang = get_lang(lang_data)
        # Dark theme colors matching the image
        colors = ['#f97316', '#eab308', '#22c55e', '#14b8a6', '#06b6d4', '#3b82f6', 
                  '#8b5cf6', '#d946ef', '#ec4899', '#ef4444', '#f59e0b', '#84cc16']
        
        fig = go.Figure()
        
        _empty_layout = dict(
            showlegend=False,
            margin=dict(l=20, r=20, t=20, b=20),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
        )

        if not data_json:
            fig.add_trace(go.Pie(
                values=[1], labels=[t("pa.no_data", lang)], hole=0.7,
                marker=dict(
                    colors=["#374151"],
                    line=dict(width=0, color="rgba(0,0,0,0)"),
                ),
                textinfo="none", hoverinfo="none"
            ))
            fig.update_layout(
                **_empty_layout,
                annotations=[dict(text=t("pa.no_data", lang), x=0.5, y=0.5, showarrow=False,
                                  font=dict(size=14, color="#94a3b8"))]
            )
            return fig

        try:
            data = json.loads(data_json) if isinstance(data_json, str) else data_json
            positions = data.get("data", {}).get("positions", [])
            selected_classes = asset_class if isinstance(asset_class, list) else [asset_class] if asset_class else []
            all_classes = {"etf", "stock", "crypto", "bond", "cash"}
            default_classes = {"etf", "stock", "crypto", "bond"}
            if selected_classes and set(selected_classes) != all_classes and set(selected_classes) != default_classes:
                positions = [p for p in positions if get_position_asset_class(p) in selected_classes]

            if not positions:
                fig.add_trace(go.Pie(values=[1], labels=["Empty"], hole=0.7,
                                     marker=dict(
                                         colors=["#374151"],
                                         line=dict(width=0, color="rgba(0,0,0,0)"),
                                     ), textinfo="none"))
                fig.update_layout(**_empty_layout)
                return fig

            positions = sorted(positions, key=lambda x: x.get("value", 0), reverse=True)
            labels = [p.get("name", "Unknown")[:25] for p in positions]
            values = [p.get("value", 0) for p in positions]
            total = sum(values)
            center_value = cu.fmt_eur(total, lang)

            fig.add_trace(go.Pie(
                values=values, labels=labels, hole=0.7,
                marker=dict(
                    colors=colors[:len(values)],
                    line=dict(width=0, color="rgba(0,0,0,0)"),
                ),
                textinfo="none",
                hoverinfo="none",
            ))

            fig.update_layout(
                showlegend=False,
                margin=dict(l=10, r=10, t=10, b=10),
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                annotations=[
                    dict(text=t("pa.portfolio", lang), x=0.5, y=0.60, showarrow=False,
                         font=dict(size=11, color="#94a3b8")),
                    dict(text=center_value, x=0.5, y=0.49, showarrow=False,
                         font=dict(size=18, color="#f8fafc")),
                    dict(text="", x=0.5, y=0.38, showarrow=False,
                         font=dict(size=12, color="#f8fafc")),
                ]
            )
            return fig

        except Exception as e:
            _log.warning("Donut chart error: %s", e, exc_info=True)
            fig = go.Figure()
            fig.add_trace(go.Pie(values=[1], labels=["Error"], hole=0.7,
                                 marker=dict(
                                     colors=["#374151"],
                                     line=dict(width=0, color="rgba(0,0,0,0)"),
                                 ), textinfo="none"))
            fig.update_layout(**_empty_layout)
            return fig
    
    # Time return metrics
    @app.callback(
        Output("asset-class-filter", "value"),
        [Input("portfolio-data-store", "data"),
         State("asset-class-filter", "value")],
        prevent_initial_call=False
    )
    def update_asset_class_selection(data_json, current_value):
        # Keep current selection, or default to all if nothing selected
        if current_value:
            return current_value
        return ["etf", "stock", "crypto", "bond"]

    # Update header dropdown labels
    @app.callback(
        Output("asset-class-label", "children"),
        Input("asset-class-filter", "value"),
        State("lang-store", "data"),
        prevent_initial_call=False
    )
    def update_asset_class_label(selected, lang_data):
        lang = get_lang(lang_data)
        if not selected:
            return t("pa.none", lang)
        all_types = ["etf", "stock", "crypto", "bond", "cash"]
        default_types = ["etf", "stock", "crypto", "bond"]
        if set(selected) == set(all_types):
            return t("pa.all", lang)
        if set(selected) == set(default_types):
            return t("pa.all_assets", lang)
        if len(selected) == 1:
            names = {"etf": t("pa.etfs", lang), "stock": t("pa.stocks", lang), "crypto": t("pa.crypto", lang), "bond": t("pa.bonds", lang), "cash": t("pa.cash", lang)}
            return names.get(selected[0], selected[0])
        return t("pa.types", lang).replace("{n}", str(len(selected)))

    @app.callback(
        Output("benchmark-label", "children"),
        Input("benchmark-selector", "value"),
        State("lang-store", "data"),
        prevent_initial_call=False
    )
    def update_benchmark_label(selected, lang_data):
        lang = get_lang(lang_data)
        if not selected:
            return t("pa.no_bench", lang)
        if len(selected) == 1:
            return _bench_name(selected[0])
        return t("pa.n_bench", lang).replace("{n}", str(len(selected)))

    # (Timeframe label is now shown inline in pill bar, no callback needed)

    # Update header metadata + freshness
    @app.callback(
        [Output("header-meta", "children"),
         Output("data-freshness", "children")],
        Input("portfolio-data-store", "data"),
        State("lang-store", "data"),
        prevent_initial_call=False
    )
    def update_header_meta(data_json, lang_data):
        lang = get_lang(lang_data)
        if not data_json:
            return t("pa.not_connected", lang), ""
        try:
            data = json.loads(data_json) if isinstance(data_json, str) else data_json
            if not data.get("success"):
                return t("pa.not_connected", lang), ""
            portfolio = data.get("data", {})
            positions = portfolio.get("positions", [])
            asset_classes = len(set(get_position_asset_class(p) for p in positions))
            meta = t("pa.n_holdings", lang).replace("{n}", str(len(positions)))
            
            cached_at = data.get("cached_at", "")
            if cached_at:
                try:
                    sync_time = datetime.fromisoformat(cached_at)
                    freshness = t("pa.synced_date", lang).replace("{date}", cu.fmt_date(sync_time, lang, cu.day_and_month(lang) + ', %H:%M'))
                except Exception:
                    freshness = t("pa.synced", lang)
            else:
                freshness = ""
            return meta, freshness
        except Exception:
            return t("pa.connected", lang), ""

    @app.callback(
        [Output("metric-1m-return", "children"),
         Output("metric-1m-return", "className"),
         Output("metric-1m-abs", "children"),
         Output("metric-3m-return", "children"),
         Output("metric-3m-return", "className"),
         Output("metric-3m-abs", "children"),
         Output("metric-ytd-return", "children"),
         Output("metric-ytd-return", "className"),
         Output("metric-ytd-abs", "children"),
         Output("metric-total-return", "children"),
         Output("metric-total-return", "className"),
         Output("metric-total-abs", "children")],
        Input("portfolio-data-store", "data"),
        State("lang-store", "data"),
        prevent_initial_call=False
    )
    def update_return_metrics(data_json, lang_data):
        lang = get_lang(lang_data)
        default = ("--", "metric-value", "",
                   "--", "metric-value", "",
                   "--", "metric-value", "",
                   "--", "metric-value", "")
        
        if not data_json:
            return default
        
        try:
            data = _full_portfolio(data_json)
            history = data.get("data", {}).get("history", [])
            
            if not history:
                return default
            
            if 'date' not in history[0] or 'value' not in history[0]:
                return default

            # These cards carry their OWN windows (1M/3M/YTD/Total), so they
            # deliberately ignore the header timeframe pills: switching the
            # chart to 1W must not change what "3M Rendite" means. The numbers
            # are the ones of the comparison table.
            windows = window_returns(history)

            result = []
            for name in ("1M", "3M", "YTD", "TOTAL"):
                row = windows[name]
                if row["return"] is None:
                    note = t("pa.needs_prices" if row["missing"] == "prices"
                             else "pa.cmp_na_short", lang)
                    result += ["--", "metric-value", note]
                    continue
                # Percent values stay readable in privacy mode.
                color = "text-success" if row["return"] >= 0 else "text-danger"
                result += [cu.fmt_pct(row["return"], lang, decimals=1, signed=True),
                           f"metric-value {color}",
                           cu.fmt_eur(row["change"], lang, decimals=0, signed=True)]
            return tuple(result)

        except Exception as e:
            _log.warning("Error calculating returns: %s", e)
            return default

    # Returns Summary + Recent Activity + Securities Table
    @app.callback(
        [Output("rendite-breakdown", "children"),
         Output("recent-activities-list", "children"),
         Output("securities-data", "data"),
         Output("holdings-count", "children"),
         Output("winners-losers-badge", "children"),
         Output("rendite-range-badge", "children")],
        [Input("portfolio-data-store", "data"),
         Input("asset-class-filter", "value"),
         # The Returns Summary and the securities P&L follow the header
         # timeframe; both label the window so nobody has to guess.
         Input("selected-range", "data")],
        State("lang-store", "data"),
        prevent_initial_call=False
    )
    def update_rendite_and_lists(data_json, asset_class, selected_range, lang_data):
        lang = get_lang(lang_data)
        rng_label = range_label(selected_range, lang)
        if not data_json:
            return (
                html.Div(t("pa.no_data_synced", lang), className="text-muted text-center py-3"),
                html.Div(t("pa.no_recent_activity", lang), className="text-muted text-center py-3"),
                [],
                "0",
                "",
                rng_label,
            )

        try:
            data = _full_portfolio(data_json)
            if not data.get("success"):
                raise ValueError("No data")

            portfolio = data.get("data", {})
            positions = portfolio.get("positions", [])
            selected_classes = asset_class if isinstance(asset_class, list) else [asset_class] if asset_class else []
            all_classes = {"etf", "stock", "crypto", "bond", "cash"}
            default_classes = {"etf", "stock", "crypto", "bond"}
            if selected_classes and set(selected_classes) != all_classes and set(selected_classes) != default_classes:
                positions = [p for p in positions if get_position_asset_class(p) in selected_classes]
            transactions = portfolio.get("transactions", [])
            history = portfolio.get("history", []) or []

            total_value = float(portfolio.get("totalValue", 0))
            invested = float(portfolio.get("investedAmount", 0))
            cash = float(portfolio.get("cash", 0))
            profit = float(portfolio.get("totalProfit", 0))
            profit_pct = float(portfolio.get("totalProfitPercent", 0))

            # Header timeframe window (None/'max' → whole history).
            end_dt = datetime.now()
            if history:
                try:
                    end_dt = datetime.strptime(history[-1]["date"], "%Y-%m-%d")
                except Exception:
                    pass
            rng_start = range_start_date(selected_range, end_dt)
            rng_start_str = rng_start.strftime("%Y-%m-%d") if rng_start else None

            no_start_value = False
            # Result over the window, from the portfolio history: value change
            # minus capital added. On 'max' the portfolio totals apply.
            if rng_start_str and history:
                def _hist_at(key, date_str):
                    val = None
                    for row in history:
                        if row.get("date", "") <= date_str:
                            val = row.get(key)
                        else:
                            break
                    if val is None:
                        val = history[0].get(key)
                    return float(val or 0)

                v_start = _hist_at("value", rng_start_str)
                i_start = _hist_at("invested", rng_start_str)
                v_now = float(history[-1].get("value", total_value) or 0)
                i_now = float(history[-1].get("invested", invested) or 0)
                profit = (v_now - v_start) - (i_now - i_start)
                start_row = next((row for row in reversed(history)
                                  if row.get("date", "") <= rng_start_str), history[0])
                no_start_value = bool(start_row.get("stale"))

            def fmt_eur(val):
                return cu.fmt_eur(val, lang, signed=val != 0)

            def fmt_pct(val):
                return cu.fmt_pct(val, lang, signed=val != 0)

            dividends = 0.0
            interest = 0.0
            fees = 0.0
            taxes = 0.0
            
            # Track dividends per ISIN for the securities table
            dividends_per_isin = {}

            for txn in transactions:
                # Only transactions inside the selected window count toward
                # the Returns Summary (and the per-position dividends).
                if rng_start_str:
                    ts = str(txn.get("timestamp", ""))[:10]
                    if ts and ts < rng_start_str:
                        continue
                amount = parse_amount(txn.get("amount"))
                kind = activity_kind(txn.get("title"), txn.get("subtitle"))
                if kind == "dividend":
                    dividends += amount
                    isin = txn_isin(txn)
                    if isin:
                        dividends_per_isin[isin] = dividends_per_isin.get(isin, 0) + amount
                elif kind == "interest":
                    interest += amount
                elif kind == "fee":
                    fees -= amount
                elif kind == "tax":
                    taxes -= amount      # a refund lowers them

            # The sales inside the window. Their cost comes from purchases
            # that may lie before it, so the whole list is passed in.
            realized = sum(gain for day, gain in realized_profits(transactions)
                           if not rng_start_str or day >= rng_start_str)

            # The history counts cash, so its change already contains the
            # dividends, interest, sales, fees and taxes listed below. Take
            # them out here, or the net total would count them twice.
            if rng_start_str and history:
                profit -= dividends + interest + realized - fees - taxes
                profit_pct = (profit / v_start * 100) if v_start > 0 else 0.0

            net_sum = profit + dividends + interest + realized - fees - taxes

            def costs_row(key, costs):
                gained = costs < 0
                color = "text-success " if gained else "text-danger " if costs else ""
                return html.Div([
                    html.Div(t(key, lang), className="text-muted small"),
                    html.Div(cu.fmt_eur(-costs if costs else 0, lang, signed=gained),
                             className=f"fw-semibold {color}sensitive"),
                ], className="d-flex justify-content-between mb-2")

            def result_or_dash(content, value, base):
                """The result, or a dash when its starting value is unknown."""
                if no_start_value:
                    return html.Div("-", className=f"{base} text-muted",
                                    title=t("pa.needs_prices", lang))
                return html.Div(content, className=f"{base} "
                                + ("text-success" if value >= 0 else "text-danger"))

            rendite_rows = html.Div([
                html.Div([
                    html.Div(t("pa.portfolio_value", lang), className="text-muted small"),
                    html.Div(cu.fmt_eur(total_value, lang), className="fw-semibold sensitive"),
                ], className="d-flex justify-content-between mb-2"),
                html.Div([
                    html.Div(t("pa.invested", lang), className="text-muted small"),
                    html.Div(cu.fmt_eur(invested, lang), className="fw-semibold sensitive"),
                ], className="d-flex justify-content-between mb-2"),
                html.Div([
                    html.Div(t("pa.cash", lang), className="text-muted small"),
                    html.Div(cu.fmt_eur(cash, lang), className="fw-semibold sensitive"),
                ], className="d-flex justify-content-between mb-2"),
                html.Hr(className="my-2"),
                html.Div([
                    html.Div(t("pa.price_gains", lang), className="text-muted small"),
                    result_or_dash([
                        html.Span(fmt_eur(profit), className="sensitive"),
                        f" ({fmt_pct(profit_pct)})",
                    ], profit, "fw-semibold"),
                ], className="d-flex justify-content-between mb-2"),
                html.Div([
                    html.Div(t("pa.dividends", lang), className="text-muted small"),
                    html.Div(fmt_eur(dividends), className="fw-semibold text-success sensitive" if dividends >= 0 else "fw-semibold text-danger sensitive"),
                ], className="d-flex justify-content-between mb-2"),
                html.Div([
                    html.Div(t("pa.interest", lang), className="text-muted small"),
                    html.Div(fmt_eur(interest), className="fw-semibold text-success sensitive" if interest >= 0 else "fw-semibold text-danger sensitive"),
                ], className="d-flex justify-content-between mb-2"),
                html.Div([
                    html.Div(t("pa.realized_pl", lang), className="text-muted small"),
                    html.Div(fmt_eur(realized), className="fw-semibold text-success sensitive" if realized >= 0 else "fw-semibold text-danger sensitive"),
                ], className="d-flex justify-content-between mb-2"),
                costs_row("pa.fees", fees),
                costs_row("pa.taxes", taxes),
                html.Hr(className="my-2"),
                html.Div([
                    html.Div(t("pa.net_total", lang), className="text-muted small fw-semibold"),
                    result_or_dash(fmt_eur(net_sum), net_sum, "fw-bold sensitive"),
                ], className="d-flex justify-content-between"),
            ])

            # Recent activities with English labels
            def parse_timestamp(ts):
                if not ts:
                    return None
                try:
                    return datetime.fromisoformat(str(ts).replace("+0000", "+00:00")).replace(tzinfo=None)
                except Exception:
                    return None

            recent_items = []
            for txn in sorted(transactions, key=lambda x: x.get("timestamp", ""), reverse=True)[:8]:
                title_raw = txn.get("title") or txn.get("subtitle") or "Activity"
                subtitle_raw = txn.get("subtitle") or ""
                amount = parse_amount(txn.get("amount"))
                ts = parse_timestamp(txn.get("timestamp"))
                date_str = cu.fmt_date(ts, lang, cu.day_and_month(lang) + " %Y, %H:%M") if ts else ""
                amount_str = fmt_eur(amount) if amount else ""
                label, icon, badge_color = classify_activity(title_raw, subtitle_raw, lang)

                recent_items.append(
                    html.Div([
                        html.Div([
                            html.I(className=f"bi {icon} me-2", style={"color": "#6b7280"}),
                            html.Div([
                                html.Div(title_raw, className="fw-medium small", title=title_raw),
                                html.Div(date_str, className="text-muted small"),
                            ]),
                        ], className="recent-activity-main d-flex align-items-center"),
                        html.Div([
                            dbc.Badge(label, color=badge_color, className="recent-activity-badge me-2"),
                            html.Div(amount_str, className="recent-activity-amount small fw-semibold text-end sensitive"),
                        ], className="recent-activity-meta d-flex align-items-center"),
                    ], className="recent-activity-row d-flex justify-content-between align-items-center py-2 border-bottom")
                )

            recent_list = html.Div(recent_items) if recent_items else html.Div(t("pa.no_recent_activity", lang), className="text-muted text-center py-3")

            # Build securities data for the HTML table. P&L follows the header
            # timeframe: price-based over the window, all-time on 'max'.
            pos_histories = portfolio.get("positionHistories", {}) or {}
            by_isin = {}
            for txn in transactions:
                by_isin.setdefault(txn_isin(txn), []).append(txn)
            sec_rows = []
            winners = 0
            losers = 0
            for pos in sorted(positions, key=lambda x: x.get("value", 0), reverse=True):
                value = float(pos.get("value", 0))
                invested_pos = float(pos.get("invested", 0))
                allocation = (value / total_value * 100) if total_value > 0 else 0
                pos_isin = pos.get("isin", "")
                pos_dividends = dividends_per_isin.get(pos_isin, 0)
                qty = float(pos.get("quantity", 0))
                avg_buy = float(pos.get("averageBuyIn", 0))

                if rng_start is not None:
                    ph = pos_histories.get(pos_isin) or {}
                    points = ph.get("history") or []
                    trades = _position_trades(pos, by_isin.get(pos_isin, []),
                                              {p["date"]: p["price"] for p in points})
                    profit_pos, profit_pct_pos = position_range_pl(
                        points, qty, rng_start, trades, ph.get("staleSpans"))
                else:
                    profit_pos = float(pos.get("profit", value - invested_pos))
                    profit_pct_pos = (profit_pos / invested_pos * 100) if invested_pos > 0 else 0

                if profit_pos is not None and profit_pos > 0:
                    winners += 1
                elif profit_pos is not None and profit_pos < 0:
                    losers += 1

                sec_rows.append({
                    "name": pos.get("name", "Unknown"),
                    "isin": pos_isin,
                    "type": get_position_asset_class(pos).upper(),
                    "qty": round(qty, 4),
                    "avg_buy": round(avg_buy, 2),
                    "value": round(value, 2),
                    "profit": round(profit_pos, 2) if profit_pos is not None else None,
                    "profit_pct": round(profit_pct_pos, 2) if profit_pct_pos is not None else None,
                    "dividends": round(pos_dividends, 2) if pos_dividends else 0,
                    "allocation": round(allocation, 1),
                })

            wl_badge = html.Span([
                html.Span(f"\u2191{winners}", style={"color": "#10b981", "fontWeight": "600", "fontSize": "0.8rem"}),
                html.Span(" / ", style={"color": "#9ca3af", "fontSize": "0.8rem"}),
                html.Span(f"\u2193{losers}", style={"color": "#ef4444", "fontWeight": "600", "fontSize": "0.8rem"}),
            ])

            return rendite_rows, recent_list, sec_rows, str(len(positions)), wl_badge, rng_label

        except Exception:
            return (
                html.Div(t("pa.no_data_synced", lang), className="text-muted text-center py-3"),
                html.Div(t("pa.no_recent_activity", lang), className="text-muted text-center py-3"),
                [],
                "0",
                "",
                rng_label,
            )

    # ── Securities HTML table with real <img> logos ──────────────────────
    _SEC_COL_IDS = [
        ("name",       "left"),
        ("type",       "left"),
        ("qty",        "right"),
        ("avg_buy",    "right"),
        ("value",      "right"),
        ("profit",     "right"),
        ("profit_pct", "right"),
        ("dividends",  "right"),
        ("allocation", "right"),
    ]
    _SEC_COL_KEYS = {
        "name": "pa.name", "type": "pa.type", "qty": "pa.shares",
        "avg_buy": "pa.avg_price", "value": "pa.value", "profit": "pa.pl",
        "profit_pct": "pa.pl_pct", "dividends": "pa.div", "allocation": "pa.alloc",
    }

    # Preload available logos (file path lookup, done once at import time is fine
    # because the callback re-checks every render anyway).
    _LOGOS_DIR = Path(__file__).resolve().parent.parent / "assets" / "logos"

    def _fmt_eur(v, lang="de"):
        if v is None or v == 0:
            return "-"
        return cu.fmt_eur(v, lang)

    def _fmt_pct(v, lang="de", decimals=2):
        if v is None:
            return "-"
        return cu.fmt_pct(v, lang, decimals=decimals)

    def _build_securities_html(rows, sort_col="value", sort_asc=False, lang="en",
                               rng_label=None):
        """Build an html.Table with inline <img> logos and clickable sort headers."""
        # Sort
        rows = sorted(rows, key=lambda r: r.get(sort_col, 0) or 0,
                       reverse=not sort_asc)

        # Header
        header_cells = []
        for col_id, align in _SEC_COL_IDS:
            col_label = t(_SEC_COL_KEYS.get(col_id, col_id), lang)
            # The P&L columns follow the header timeframe, say so.
            if rng_label and col_id in ("profit", "profit_pct", "dividends"):
                col_label = f"{col_label} ({rng_label})"
            arrow = ""
            if col_id == sort_col:
                arrow = " ↑" if sort_asc else " ↓"
            header_cells.append(
                html.Th(
                    html.A(f"{col_label}{arrow}", id={"type": "sec-sort", "col": col_id},
                           href="#", className="sec-sort-link",
                           style={"textAlign": align}),
                    style={"textAlign": align},
                    className="sec-th",
                )
            )
        # Trailing details column (not sortable)
        header_cells.append(html.Th("", className="sec-th"))
        thead = html.Thead(html.Tr(header_cells))

        # Rows
        body_rows = []
        for r in rows:
            isin = r.get("isin", "")
            name = r.get("name", "?")
            profit = r.get("profit")
            profit_pct = r.get("profit_pct")
            pnl_color = "#6b7280" if profit is None else (
                "#10b981" if profit >= 0 else "#ef4444")

            # Logo: check local file
            logo_el = None
            for ext in ("svg", "png"):
                lf = _LOGOS_DIR / f"{isin}.{ext}"
                if lf.exists() and lf.stat().st_size > 50:
                    logo_el = html.Img(src=f"/assets/logos/{isin}.{ext}",
                                       className="sec-logo")
                    break
            if logo_el is None:
                # Colored initials fallback
                words = name.split()
                initials = (words[0][0] + words[1][0]).upper() if len(words) >= 2 else name[:2].upper()
                logo_el = html.Span(initials, className="sec-initials")

            # Privacy mode blurs the absolute amounts (quantity, € value,
            # € profit, € dividends). Per-unit buy price and the percentage
            # columns stay readable so the table remains scannable.
            # On a phone the row becomes a small block (assets/style_mobile.css).
            # The sec-c-* classes give each figure its place in it, and
            # data-label names the ones whose column heading is out of sight.
            def label(key):
                return {"data-label": t(key, lang)}

            dividends = r.get("dividends") or 0
            cells = [
                html.Td(html.Div([logo_el, html.Span(name, className="sec-name-text")],
                                  className="sec-name-cell"), className="sec-c-name"),
                html.Td(r.get("type", ""), className="sec-type sec-c-type"),
                html.Td(cu.fmt_num(r['qty'], lang, 4) if r.get("qty") else "-",
                        className="text-end sensitive sec-c-qty"),
                html.Td(_fmt_eur(r.get("avg_buy"), lang), className="text-end sec-c-avg"),
                html.Td(_fmt_eur(r.get("value"), lang), className="text-end sensitive sec-c-value"),
                html.Td(_fmt_eur(profit, lang), className="text-end sensitive sec-c-profit",
                        style={"color": pnl_color}),
                html.Td(_fmt_pct(profit_pct, lang), className="text-end sec-c-pct",
                        style={"color": pnl_color}),
                html.Td(_fmt_eur(dividends, lang) if dividends else "-",
                        className="text-end sec-c-div " + ("sensitive" if dividends else "is-empty"),
                        style={"color": "#10b981"} if dividends > 0 else {}, **label("pa.div")),
                html.Td(_fmt_pct(r.get("allocation"), lang, 1), className="text-end sec-c-alloc",
                        **label("pa.alloc")),
                html.Td(
                    html.Button(
                        html.I(className="bi bi-clock-history"),
                        id={"type": "sec-detail", "isin": isin},
                        className="sec-detail-btn",
                        title=t("pa.trade_history", lang),
                        **{"aria-label": t("pa.trade_history", lang)},
                    ) if isin else "",
                    className="text-end sec-c-more",
                ),
            ]
            body_rows.append(html.Tr(cells, className="sec-row"))

        tbody = html.Tbody(body_rows)
        return html.Table([thead, tbody], className="sec-table")

    @app.callback(
        Output("securities-table-container", "children"),
        Input("securities-data", "data"),
        Input("securities-sort", "data"),
        [State("lang-store", "data"),
         # State is enough: a range change refreshes securities-data, which
         # re-fires this render with the current range already selected.
         State("selected-range", "data")],
    )
    def render_securities_table(sec_data, sort_state, lang_data, selected_range):
        lang = get_lang(lang_data)
        if not sec_data:
            return html.Div(t("pa.no_securities", lang), className="text-muted text-center py-3")
        col = sort_state.get("col", "value") if sort_state else "value"
        asc = sort_state.get("asc", False) if sort_state else False
        return _build_securities_html(sec_data, col, asc, lang=lang,
                                      rng_label=range_label(selected_range, lang))

    # Sort click handler (pattern-matching callback)
    @app.callback(
        Output("securities-sort", "data"),
        Input({"type": "sec-sort", "col": dash.ALL}, "n_clicks"),
        State("securities-sort", "data"),
        prevent_initial_call=True,
    )
    def handle_sort_click(n_clicks_list, current_sort):
        if not ctx.triggered_id or not any(n_clicks_list):
            raise PreventUpdate
        clicked_col = ctx.triggered_id["col"]
        current_col = current_sort.get("col", "value") if current_sort else "value"
        current_asc = current_sort.get("asc", False) if current_sort else False
        if clicked_col == current_col:
            new_asc = not current_asc
        else:
            new_asc = False  # default desc for new column
        return {"col": clicked_col, "asc": new_asc}

    # ── Per-security trading history modal ───────────────────────────────
    _TRADE_SUBTITLES_BUY = {"Kauforder", "Sparplan ausgeführt", "Limit-Buy-Order",
                            "Bonusaktien", "Tausch"}
    _TRADE_SUBTITLES_SELL = {"Verkaufsorder", "Limit-Sell-Order", "Stop-Sell-Order"}

    @app.callback(
        [Output("sec-history-modal", "is_open"),
         Output("sec-history-title", "children"),
         Output("sec-history-body", "children")],
        [Input({"type": "sec-detail", "isin": dash.ALL}, "n_clicks"),
         Input("sec-history-close", "n_clicks")],
        [State("portfolio-data-store", "data"),
         State("lang-store", "data")],
        prevent_initial_call=True,
    )
    def toggle_security_history(detail_clicks, close_clicks, data_json, lang_data):
        trig = ctx.triggered_id
        if trig == "sec-history-close":
            return False, no_update, no_update
        # Table re-renders recreate the buttons and re-fire this input with
        # reset n_clicks; only a real click (a positive value) may open.
        if not isinstance(trig, dict) or not ctx.triggered or \
                not ctx.triggered[0].get("value"):
            raise PreventUpdate

        from components.portfolio_history import extract_isin_from_icon

        lang = get_lang(lang_data)
        isin = trig.get("isin", "")
        try:
            data = _full_portfolio(data_json)
        except Exception:
            data = {}
        portfolio = (data or {}).get("data", {}) or {}
        transactions = portfolio.get("transactions", []) or []
        name = next((p.get("name") for p in portfolio.get("positions", [])
                     if p.get("isin") == isin), isin)
        title = f"{name} · {t('pa.trade_history', lang)}"

        def _num(v):
            try:
                return float(v or 0)
            except (TypeError, ValueError):
                return 0.0

        matching = [txn for txn in transactions
                    if extract_isin_from_icon(txn.get("icon", ""),
                                              txn.get("title")) == isin]
        matching.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        if not matching:
            return True, title, html.Div(t("pa.no_trades", lang),
                                         className="text-muted text-center py-4")

        bought_sh = sold_sh = bought_eur = sold_eur = 0.0
        rows = []
        for txn in matching:
            subtitle = str(txn.get("subtitle", "") or "")
            amount = _num(txn.get("amount"))
            shares = _num(txn.get("shares"))
            label, icon, badge_color = classify_activity(
                txn.get("title", ""), subtitle, lang)
            price = abs(amount) / shares if shares > 0 else None
            if subtitle in _TRADE_SUBTITLES_BUY and shares > 0:
                bought_sh += shares
                bought_eur += abs(amount)
            elif subtitle in _TRADE_SUBTITLES_SELL and shares > 0:
                sold_sh += shares
                sold_eur += abs(amount)
            try:
                ts = datetime.fromisoformat(
                    str(txn.get("timestamp", "")).replace("+0000", "+00:00")
                ).replace(tzinfo=None)
                date_str = cu.fmt_date(ts, lang, cu.day_and_month(lang) + " %Y, %H:%M")
            except Exception:
                date_str = str(txn.get("timestamp", ""))[:10]
            rows.append(html.Tr([
                html.Td(date_str, className="text-nowrap"),
                html.Td(dbc.Badge([html.I(className=f"bi {icon} me-1"), label],
                                  color=badge_color, className="sec-history-badge")),
                html.Td(cu.fmt_num(shares, lang, 4) if shares > 0 else "-",
                        className="text-end sensitive"),
                html.Td(cu.fmt_eur(price, lang) if price else "-",
                        className="text-end"),
                html.Td(cu.fmt_eur(amount, lang, signed=amount != 0),
                        className="text-end sensitive fw-semibold",
                        style={"color": "#10b981" if amount > 0 else "#374151"}),
            ]))

        header = html.Thead(html.Tr([
            html.Th(t("pa.date", lang)),
            html.Th(t("pa.type", lang)),
            html.Th(t("pa.shares", lang), className="text-end"),
            html.Th(t("pa.price", lang), className="text-end"),
            html.Th(t("pa.amount", lang), className="text-end"),
        ]))
        summary = None
        if bought_sh or sold_sh:
            summary = html.Div([
                html.Span([
                    html.I(className="bi bi-cart-plus me-1"),
                    f"{t('pa.trades_bought', lang)}: ",
                    html.Span(f"{cu.fmt_num(bought_sh, lang, 4)}"
                              f" ({cu.fmt_eur(bought_eur, lang)})",
                              className="sensitive"),
                ], className="me-4 small text-muted"),
                html.Span([
                    html.I(className="bi bi-cart-dash me-1"),
                    f"{t('pa.trades_sold', lang)}: ",
                    html.Span(f"{cu.fmt_num(sold_sh, lang, 4)}"
                              f" ({cu.fmt_eur(sold_eur, lang)})",
                              className="sensitive"),
                ], className="small text-muted"),
            ], className="mb-2")
        body = html.Div(([summary] if summary is not None else []) + [
            html.Div(html.Table([header, html.Tbody(rows)],
                                className="sec-history-table"),
                     style={"overflowX": "auto"}),
        ])
        return True, title, body


    @app.callback(
        [Output("selected-range", "data")] +
        [Output(f"{tid}", "className") for tid in _TF_IDS],
        [Input(f"{tid}", "n_clicks") for tid in _TF_IDS],
        prevent_initial_call=False,
    )
    def update_range(*n_clicks):
        triggered = ctx.triggered_id
        # Default to YTD
        selected_idx = 2  # ytd
        if triggered and triggered in _TF_IDS:
            selected_idx = _TF_IDS.index(triggered)
        value = _TF_VALS[selected_idx]
        classes = ["tf-pill active" if i == selected_idx else "tf-pill" for i in range(len(_TF_IDS))]
        return (value, *classes)
    
    def build_portfolio_chart(data_json, chart_type, selected_range, benchmarks, include_benchmarks, asset_class=None, use_deposits=False, lang="en"):
        # No route guard here: pages stay mounted across navigation, so an
        # empty figure produced while another page is visible would stick when
        # the user comes back. The figure cache makes off-page builds cheap.
        fig = go.Figure()
        selected_range = (selected_range or "max").lower()
        benchmarks = benchmarks or []
        cache_key = None
        
        # Check if asset filter is active (not all assets selected)
        all_classes = {"etf", "stock", "crypto", "bond", "cash"}
        default_classes = {"etf", "stock", "crypto", "bond"}
        selected_classes = set(asset_class) if asset_class else set()
        asset_filter_active = selected_classes and selected_classes != all_classes and selected_classes != default_classes
        
        if not data_json:
            fig.update_layout(
                height=320,
                margin=dict(l=40, r=20, t=20, b=40),
                plot_bgcolor="white",
                paper_bgcolor="white",
                annotations=[{
                    "text": t("pa.chart_empty", lang),
                    "xref": "paper", "yref": "paper",
                    "x": 0.5, "y": 0.5, "showarrow": False,
                    "font": {"size": 14, "color": "#9ca3af"}
                }],
                xaxis=dict(showgrid=False, showticklabels=False),
                yaxis=dict(showgrid=False, showticklabels=False),
            )
            return fig
        
        try:
            data = json.loads(data_json) if isinstance(data_json, str) else data_json

            cached_at = data.get("cached_at") or ""
            # Include asset filter in cache key
            asset_filter_str = ",".join(sorted(selected_classes)) if selected_classes else "all"
            cache_key = "|".join([
                str(cached_at),
                str(chart_type),
                str(selected_range),
                "1" if include_benchmarks else "0",
                ",".join(map(str, benchmarks)),
                asset_filter_str,
                "deposits" if use_deposits else "trades",
                lang,
                # Without this, a chart drawn before the index prices had
                # loaded would stay without them until the next sync.
                data_version(),
            ])

            cached_fig = _fig_cache_get(cache_key)
            if cached_fig is not None:
                return go.Figure(cached_fig)

            # Ensure Plotly does not keep an old zoom/range when data changes.
            # Use stable uirevision so reload doesn't force redraw spam.
            fig.update_layout(uirevision=cache_key)

            history = data.get("data", {}).get("history", [])
            transactions = data.get("data", {}).get("transactions", [])
            positions = data.get("data", {}).get("positions", [])
            position_histories = data.get("data", {}).get("positionHistories", {})
            cached_series = data.get("data", {}).get("cachedSeries", {})
            
            # Determine if we should use cached series (when no filter active)
            use_cached = bool(cached_series and cached_series.get('dates') and not asset_filter_active)
            
            # If asset filter is active and we have position histories, build filtered history
            if asset_filter_active and position_histories:
                history = build_filtered_history(positions, position_histories, selected_classes, transactions)
                use_cached = False  # Must recalculate for filtered data
            
            if not history:
                fig.update_layout(
                    height=320,
                    margin=dict(l=40, r=20, t=20, b=40),
                    plot_bgcolor="white",
                    paper_bgcolor="white",
                    annotations=[{
                        "text": t("pa.chart_no_hist", lang),
                        "xref": "paper", "yref": "paper",
                        "x": 0.5, "y": 0.5, "showarrow": False,
                        "font": {"size": 14, "color": "#9ca3af"}
                    }],
                    xaxis=dict(showgrid=False, showticklabels=False),
                    yaxis=dict(showgrid=False, showticklabels=False),
                )
                return fig
            
            # Use cached series if available (much faster - no recalculation)
            if use_cached:
                # Build dataframe from cached series
                df = pd.DataFrame({
                    'date': pd.to_datetime(cached_series['dates']),
                    'value': cached_series['values'],
                    'invested': cached_series['invested'],
                })
                # Always recalculate TWR and drawdown from value/invested
                # to pick up formula fixes without requiring a re-sync.
                from components.performance_calc import calculate_twr_series as _calc_twr, calculate_drawdown_series as _calc_dd
                _vals = df['value'].tolist()
                _inv = df['invested'].tolist()
                df['twr'] = _calc_twr(_vals, _inv)
                df['drawdown'] = _calc_dd(_vals, twr_series=df['twr'].tolist())
            else:
                # Recalculate from raw history (when filter is active)
                df = pd.DataFrame(history)
                df['date'] = pd.to_datetime(df['date'])
                df = df.sort_values('date')
                
                # Resample to daily frequency to fill in missing days
                df = df.set_index('date')
                full_date_range = pd.date_range(start=df.index.min(), end=df.index.max(), freq='D')
                df = df.reindex(full_date_range).ffill().reset_index().rename(columns={'index': 'date'})
            
            # Filter by range - use portfolio history's last date for stable ranges
            end_date = df['date'].max().to_pydatetime()
            if selected_range == "1w":
                start_date = end_date - timedelta(days=7)
            elif selected_range == "1m":
                start_date = end_date - timedelta(days=30)
            elif selected_range == "3m":
                start_date = end_date - timedelta(days=90)
            elif selected_range == "6m":
                start_date = end_date - timedelta(days=180)
            elif selected_range == "ytd":
                start_date = datetime(end_date.year, 1, 1)
            elif selected_range == "1y":
                start_date = end_date - timedelta(days=365)
            elif selected_range == "3y":
                start_date = end_date - timedelta(days=365*3)
            elif selected_range == "5y":
                start_date = end_date - timedelta(days=365*5)
            else:
                start_date = df['date'].min()

            df = df[(df['date'] >= start_date) & (df['date'] <= end_date)]
            
            if len(df) == 0:
                fig.update_layout(
                    height=320,
                    margin=dict(l=40, r=20, t=20, b=40),
                    plot_bgcolor="white",
                    paper_bgcolor="white",
                    annotations=[{
                        "text": t("pa.chart_no_range", lang),
                        "xref": "paper", "yref": "paper",
                        "x": 0.5, "y": 0.5, "showarrow": False,
                        "font": {"size": 14, "color": "#9ca3af"}
                    }],
                    xaxis=dict(showgrid=False, showticklabels=False),
                    yaxis=dict(showgrid=False, showticklabels=False),
                )
                return fig
            
            # Calculate based on chart type
            # Now we have real portfolio values from market price calculations
            
            # Import performance calculation module for consistent TWR calculations
            from components.performance_calc import calculate_twr_series, rebase_twr_series

            def _calculate_twr_series_df(df):
                """Calculate TWR series for a dataframe using the performance_calc module."""
                values = df['value'].tolist()
                invested = df['invested'].tolist() if 'invested' in df.columns else values
                twr = calculate_twr_series(values, invested)
                return pd.Series(twr, index=df.index)

            def _series_to_number_list(series):
                # Convert pandas/numpy series to JSON-friendly python floats.
                # Replace NaN/inf with None so Plotly can handle gaps.
                vals = []
                for v in series.tolist() if hasattr(series, "tolist") else list(series):
                    try:
                        if v is None:
                            vals.append(None)
                            continue
                        fv = float(v)
                        if not math.isfinite(fv):
                            vals.append(None)
                        else:
                            vals.append(fv)
                    except Exception:
                        vals.append(None)
                return vals

            # Use ISO date strings to keep JSON simple and avoid dtype encodings
            x_dates = df['date'].dt.strftime('%Y-%m-%d').tolist()

            def _make_hover_meta(name, unit, n):
                return [[name, unit] for _ in range(n)]

            def _money_hover(name, lang_):
                """Hover row for a currency series, in the user's number format."""
                money = cu.plotly_money(lang_)
                return "<b>" + name + "</b>  " + money + "<extra></extra>"

            def _collect_end_labels(figure):
                """(name, colour, last value) for every visible named line."""
                entries = []
                for tr in figure.data:
                    name = getattr(tr, "name", None)
                    if not name or getattr(tr, "showlegend", None) is False:
                        continue
                    if getattr(tr, "visible", True) == "legendonly":
                        continue
                    ys = [v for v in (tr.y or []) if v is not None]
                    if not ys:
                        continue
                    line = getattr(tr, "line", None)
                    entries.append((name, getattr(line, "color", None) or "#64748b", ys[-1]))
                return entries

            def _add_end_labels(figure, entries):
                """Label each line at its right end instead of using a legend.

                Entries are (text, colour, y). Labels are pushed apart so that
                close-together series stay readable."""
                if not entries:
                    return
                entries = sorted(entries, key=lambda e: e[2], reverse=True)
                ys = [e[2] for e in entries]
                span = (max(ys) - min(ys)) or 1.0
                min_gap = span * 0.085
                placed = []
                for text, color, y in entries:
                    pos = y
                    if placed and placed[-1] - pos < min_gap:
                        pos = placed[-1] - min_gap
                    placed.append(pos)
                    figure.add_annotation(
                        xref="paper", x=1.005, y=pos, yref="y",
                        text=text, showarrow=False, xanchor="left", yanchor="middle",
                        font=dict(size=11, color=color, family="Inter, sans-serif"),
                        align="left",
                    )
            
            # Get actual portfolio data
            portfolio = data.get("data", {})
            total_invested = portfolio.get("investedAmount", df['invested'].iloc[-1] if 'invested' in df.columns else df['value'].iloc[-1])
            current_total = portfolio.get("totalValue", df['value'].iloc[-1])
            
            if chart_type == "tab-value":
                # Absolute portfolio value over time
                y_data = df['value']
                y_title = t("pa.yaxis_value", lang)
                fill_color = "rgba(99, 102, 241, 0.12)"
            elif chart_type == "tab-performance":
                # Time-Weighted Return (TWR) - use cached if available, else calculate
                if use_cached and 'twr' in df.columns:
                    # IMPORTANT: Rebase TWR to start from 0% at beginning of filtered range
                    # The cached TWR is cumulative from portfolio inception, but when
                    # showing a subset (e.g., 1y), we need to rebase so it starts at 0%
                    y_data = pd.Series(rebase_twr_series(df['twr']), index=df.index)
                else:
                    y_data = _calculate_twr_series_df(df)
                y_title = t("pa.yaxis_return", lang)
                fill_color = None  # We'll handle fill separately for positive/negative
            else:  # drawdown
                # Drawdown from TWR equity curve (excludes deposit effects)
                if use_cached and 'drawdown' in df.columns:
                    y_data = df['drawdown']
                else:
                    # Calculate TWR first, then drawdown from TWR equity
                    from components.performance_calc import calculate_drawdown_series
                    twr_for_dd = _calculate_twr_series_df(df).tolist()
                    dd_list = calculate_drawdown_series(df['value'].tolist(), twr_series=twr_for_dd)
                    y_data = pd.Series(dd_list, index=df.index)
                y_title = t("pa.yaxis_drawdown", lang)
                fill_color = "rgba(239, 68, 68, 0.14)"
            
            # Portfolio line
            if chart_type == "tab-value":
                portfolio_hover = "<b>" + t("pa.portfolio", lang) + "</b><br>%{x|%d %b %Y}<br>" + cu.plotly_money(lang, spec=",.2f") + "<extra></extra>"
                
                # Invisible baseline trace at the min value of all visible series
                # so fill='tonexty' doesn't go all the way to zero
                all_values = list(y_data)
                if 'invested' in df.columns:
                    all_values += list(df['invested'])
                y_min = min(v for v in all_values if v is not None and v > 0) * 0.98 if all_values else 0
                fig.add_trace(go.Scatter(
                    x=x_dates,
                    y=[y_min] * len(x_dates),
                    mode='lines',
                    line=dict(width=0),
                    showlegend=False,
                    hoverinfo='skip',
                ))
                fig.add_trace(go.Scatter(
                    x=x_dates,
                    y=_series_to_number_list(y_data),
                    mode='lines',
                    name=t("pa.portfolio", lang),
                    line=dict(color=_PORTFOLIO_COLOR, width=2.4),
                    fill='tonexty',
                    fillcolor="rgba(74, 58, 167, 0.09)",
                    customdata=_make_hover_meta(t("pa.portfolio", lang), "currency", len(x_dates)),
                    hovertemplate=_money_hover(t("pa.portfolio", lang), lang),
                ))
                _last_port = _series_to_number_list(y_data)[-1]
                if _last_port is not None:
                    fig.add_trace(go.Scatter(
                        x=[x_dates[-1]], y=[_last_port], mode="markers",
                        marker=dict(color=_PORTFOLIO_COLOR, size=7, line=dict(color="#fff", width=2)),
                        showlegend=False, hoverinfo="skip",
                    ))

                # Added capital is a step function (money lands in discrete
                # deposits), drawn as a quiet slate reference line.
                if 'invested' in df.columns:
                    fig.add_trace(go.Scatter(
                        x=x_dates,
                        y=_series_to_number_list(df['invested']),
                        mode='lines',
                        name=t("pa.added_capital", lang),
                        line=dict(color='#94a3b8', width=1.4, shape='hv'),
                        customdata=_make_hover_meta(t("pa.added_capital", lang), "currency", len(x_dates)),
                        hovertemplate=_money_hover(t("pa.added_capital", lang), lang),
                    ))
            elif chart_type == "tab-performance":
                # Performance chart with green above 0% and red below 0% (Parqet style)
                portfolio_hover = "<b>" + t("pa.portfolio", lang) + "</b><br>%{x|%d %b %Y}<br>%{y:,.2f}" + cu.pct_suffix(lang) + "<extra></extra>"
                y_values = _series_to_number_list(y_data)
                
                # Create positive and negative series for fill
                y_positive = [max(0, v) if v is not None else None for v in y_values]
                y_negative = [min(0, v) if v is not None else None for v in y_values]
                
                # Green fill for positive returns
                fig.add_trace(go.Scatter(
                    x=x_dates,
                    y=y_positive,
                    mode='lines',
                    name='Portfolio',
                    line=dict(color='#10b981', width=0),
                    fill='tozeroy',
                    fillcolor='rgba(16, 185, 129, 0.16)',
                    hoverinfo='skip',
                    showlegend=False,
                ))
                
                # Red fill for negative returns
                fig.add_trace(go.Scatter(
                    x=x_dates,
                    y=y_negative,
                    mode='lines',
                    name='Portfolio (negative)',
                    line=dict(color='#ef4444', width=0),
                    fill='tozeroy',
                    fillcolor='rgba(239, 68, 68, 0.16)',
                    hoverinfo='skip',
                    showlegend=False,
                ))
                
                # Main portfolio line on top
                fig.add_trace(go.Scatter(
                    x=x_dates,
                    y=y_values,
                    mode='lines',
                    name=t("pa.portfolio", lang),
                    # Same violet as on the value tab so the portfolio keeps one
                    # identity; the green/red fills still show above/below zero.
                    line=dict(color=_PORTFOLIO_COLOR, width=2.4),
                    customdata=_make_hover_meta(t("pa.portfolio", lang), "percent", len(x_dates)),
                    hovertemplate="<b>" + t("pa.portfolio", lang) + "</b>  %{y:,.2f}" + cu.pct_suffix(lang) + "<extra></extra>",
                ))
            else:
                # Drawdown chart
                portfolio_hover = "<b>" + t("pa.portfolio", lang) + "</b><br>%{x|%d %b %Y}<br>%{y:,.2f}" + cu.pct_suffix(lang) + "<extra></extra>"
                fig.add_trace(go.Scatter(
                    x=x_dates,
                    y=_series_to_number_list(y_data),
                    mode='lines',
                    name=t("pa.portfolio", lang),
                    line=dict(color='#e34948', width=2.4),
                    fill='tozeroy' if fill_color else None,
                    fillcolor="rgba(227, 73, 72, 0.10)" if fill_color else None,
                    customdata=_make_hover_meta(t("pa.portfolio", lang), "percent", len(x_dates)),
                    hovertemplate="<b>" + t("pa.portfolio", lang) + "</b>  %{y:,.2f}" + cu.pct_suffix(lang) + "<extra></extra>",
                ))
            
            if include_benchmarks and chart_type in ["tab-performance", "tab-value"]:
                # Add benchmarks (value + performance)
                benchmark_colors = _BENCHMARK_COLORS
                bench_simulations = {}
                if benchmarks and transactions:
                    try:
                        from components.benchmark_data import get_benchmark_simulation
                        bench_simulations = get_benchmark_simulation(
                            history, transactions, symbols=benchmarks, use_deposits=use_deposits
                        )
                    except Exception:
                        bench_simulations = {}
                    if any(b not in bench_simulations for b in benchmarks):
                        # Without prices for one of them the chart is not
                        # final, so the next visit builds it again.
                        cache_key = None

                for bench in (benchmarks or []):
                    sim_data = bench_simulations.get(bench)
                    if sim_data:
                        sim_df = pd.DataFrame(sim_data)
                        sim_df['date'] = pd.to_datetime(sim_df['date']).dt.tz_localize(None)

                        # Filter to same date range (ensure timezone-naive comparison)
                        start_ts = pd.Timestamp(start_date).tz_localize(None) if pd.Timestamp(start_date).tz is not None else pd.Timestamp(start_date)
                        end_ts = pd.Timestamp(end_date).tz_localize(None) if pd.Timestamp(end_date).tz is not None else pd.Timestamp(end_date)
                        sim_df = sim_df[(sim_df['date'] >= start_ts) & (sim_df['date'] <= end_ts)]
                        if len(sim_df) == 0:
                            continue

                        if chart_type == "tab-performance":
                            # Use same TWR calculation as portfolio - starts at 0%
                            bench_y = _calculate_twr_series_df(sim_df)
                            hovertemplate = f"<b>{_bench_name(bench)}</b>  %{{y:,.2f}}{cu.pct_suffix(lang)}<extra></extra>"
                        else:
                            bench_y = sim_df['value']
                            hovertemplate = _money_hover(_bench_name(bench), lang)

                        fig.add_trace(go.Scatter(
                            x=sim_df['date'].dt.strftime('%Y-%m-%d').tolist(),
                            y=_series_to_number_list(bench_y),
                            mode='lines',
                            name=_bench_name(bench),
                            line=dict(color=benchmark_colors.get(bench, "#888"), width=1.6),
                            customdata=_make_hover_meta(
                                _bench_name(bench),
                                "percent" if chart_type == "tab-performance" else "currency",
                                len(sim_df),
                            ),
                            hovertemplate=hovertemplate,
                        ))
                    else:
                        # Fallback: if simulation isn't available, use normalized
                        # index data. Only meaningful on the performance tab,
                        # scaling an index onto absolute € values without the
                        # DCA simulation just draws an arbitrary line (in demo
                        # mode it pinned five flat lines to the x-axis).
                        if chart_type == "tab-value":
                            continue
                        bench_data = fetch_benchmark_data(
                            bench,
                            start_date.strftime("%Y-%m-%d"),
                            end_date.strftime("%Y-%m-%d"),
                        )
                        if bench_data is None or len(bench_data) == 0:
                            continue

                        first_bench = bench_data['Close'].iloc[0]
                        if chart_type == "tab-performance":
                            bench_y = (bench_data['Close'] / first_bench - 1) * 100
                        else:
                            first_port = df['invested'].iloc[0] if 'invested' in df.columns else df['value'].iloc[0]
                            bench_y = bench_data['Close'] / first_bench * first_port

                        fig.add_trace(go.Scatter(
                            x=pd.to_datetime(bench_data['Date']).dt.strftime('%Y-%m-%d').tolist(),
                            y=_series_to_number_list(bench_y),
                            mode='lines',
                            name=_bench_name(bench),
                            line=dict(color=benchmark_colors.get(bench, "#888"), width=1.6),
                            customdata=_make_hover_meta(
                                _bench_name(bench),
                                "percent" if chart_type == "tab-performance" else "currency",
                                len(bench_data),
                            ),
                            hovertemplate=(
                                f"<b>{_bench_name(bench)}</b>  %{{y:,.2f}}{cu.pct_suffix(lang)}<extra></extra>"
                                if chart_type == "tab-performance"
                                else _money_hover(_bench_name(bench), lang)
                            ),
                        ))
            
            money_axis = chart_type == "tab-value"
            fig.update_layout(
                height=None,
                separators=cu.plotly_separators(lang),
                margin=dict(l=8, r=104, t=12, b=24),
                plot_bgcolor="rgba(0,0,0,0)",
                paper_bgcolor="rgba(0,0,0,0)",
                font=dict(family="Inter, sans-serif", size=11, color="#64748b"),
                showlegend=False,
                xaxis=dict(
                    showgrid=False,
                    tickformat="%b %Y" if selected_range in ["max", "1y", "3y", "5y"] else cu.day_and_month(lang),
                    hoverformat=cu.day_and_month(lang) + " %Y",
                    showline=True,
                    linecolor="rgba(148, 163, 184, 0.35)",
                    ticks="outside",
                    ticklen=4,
                    tickcolor="rgba(148, 163, 184, 0.35)",
                    zeroline=False,
                    showspikes=True,
                    spikecolor="rgba(74, 58, 167, 0.35)",
                    spikethickness=1,
                    spikedash="solid",
                    spikemode="across",
                    spikesnap="cursor",
                ),
                yaxis=dict(
                    showgrid=True,
                    gridcolor="rgba(148, 163, 184, 0.14)",
                    title="",
                    side="left",
                    nticks=5,
                    tickprefix=cu.money_affixes(lang)[0] if money_axis else "",
                    ticksuffix=cu.money_affixes(lang)[1] if money_axis else cu.pct_suffix(lang),
                    zeroline=chart_type == "tab-performance",
                    zerolinecolor="rgba(100, 116, 139, 0.35)",
                    zerolinewidth=1,
                    rangemode="tozero" if chart_type == "tab-performance" else "normal",
                ),
                hovermode="x unified",
                hoverlabel=dict(
                    bgcolor="rgba(255,255,255,0.97)",
                    bordercolor="rgba(148,163,184,0.45)",
                    font=dict(family="Inter, sans-serif", size=12, color="#1e293b"),
                    align="left",
                    namelength=-1,
                ),
                # -1 keeps the unified tooltip visible anywhere over the plot
                hoverdistance=-1,
                spikedistance=-1,
            )
            _add_end_labels(fig, _collect_end_labels(fig))

            # Cache successful figure builds so reloads are instant.
            if cache_key:
                _fig_cache_set(cache_key, fig.to_dict())

            # Optional debug snapshot (disabled by default to avoid disk I/O).
            if _DEBUG_WRITE_COMPARE_SUMMARY:
                try:
                    from components.benchmark_data import CACHE_DIR
                    created_at = datetime.now().isoformat()
                    summary_payload = {
                        "created_at": created_at,
                        "chart_type": chart_type,
                        "selected_range": selected_range,
                        "benchmarks": benchmarks,
                        "data_source": "portfolio_data_store",
                        "history_points": int(len(history) if history else 0),
                        "filtered_points": int(len(df)),
                    }
                    CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    (CACHE_DIR / "last_compare_summary.json").write_text(
                        json.dumps(summary_payload, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                except Exception:
                    pass

            return fig
            
        except Exception as e:
            # Avoid noisy prints; return empty figure.
            return fig



    # Main chart: build ALL THREE tabs' figures whenever the data inputs
    # change. The active tab is deliberately NOT an input, switching tabs is
    # handled clientside from the store, so it never rebuilds or refetches.
    @app.callback(
        Output("chart-figures-store", "data"),
        [Input("portfolio-data-store", "data"),
         Input("selected-range", "data"),
         Input("benchmark-selector", "value"),
         Input("asset-class-filter", "value")],
        State("lang-store", "data"),
        prevent_initial_call=False
    )
    def update_chart_figures(data_json, selected_range, benchmarks, asset_class, lang_data):
        lang = get_lang(lang_data)
        # Use deposits for benchmark simulation if "cash" is included in asset filter
        use_deposits = "cash" in (asset_class or [])
        # Resolved once: the store carries a lean payload and the chart needs
        # the daily history and the pre-computed series behind it.
        full = _full_portfolio(data_json)
        t0 = time.perf_counter()
        figs = {
            chart_type: build_portfolio_chart(
                full,
                chart_type,
                selected_range,
                benchmarks,
                include_benchmarks=True,
                asset_class=asset_class,
                use_deposits=use_deposits,
                lang=lang,
            )
            for chart_type in ("tab-value", "tab-drawdown", "tab-performance")
        }
        _log.info("Portfolio chart figures (%s) built in %.2fs", selected_range,
                  time.perf_counter() - t0)
        return figs

    # The figure the server builds is the desktop one. On a phone it is
    # narrowed here rather than on the server, because this callback already
    # runs on every tab switch and every rebuild, so the adjustment can never
    # be lost to a redraw the way a Plotly.relayout from a loose script can.
    app.clientside_callback(
        """
        function(tab, figs, narrow) {
            const dc = window.dash_clientside;
            if (!figs) { return [dc.no_update, dc.no_update]; }
            const fig = figs[tab];
            if (!fig) { return [dc.no_update, dc.no_update]; }
            if (!narrow) { return [fig, []]; }

            // On a 390px screen the desktop layout spent 104px on the label
            // gutter and 57px on the y tick labels, leaving 171px out of 332
            // for the data itself. The end labels move out of the plot and
            // into HTML chips above it, the y ticks move inside, and the
            // margins collapse to nothing.
            const lay = Object.assign({}, fig.layout);
            const chips = (lay.annotations || []).map(function (a) {
                return {
                    namespace: "dash_html_components", type: "Span",
                    props: {
                        children: a.text, className: "chart-chip",
                        style: {"--chip": (a.font && a.font.color) || "#64748b"},
                    },
                };
            });
            lay.margin = {l: 2, r: 6, t: 8, b: 24, pad: 0, autoexpand: true};
            lay.annotations = [];
            // The y tick labels stay outside. Moving them in with
            // ticklabelposition looks like the obvious win and is a trap:
            // Plotly then registers a 216px left push under x.automargin and
            // the plot ends up narrower than it started. Smaller ticks are
            // what is left, and they cost about 8px of the gutter.
            lay.yaxis = Object.assign({}, lay.yaxis, {
                tickfont: Object.assign({}, lay.yaxis && lay.yaxis.tickfont,
                                        {size: 9}),
            });
            // Drag on a touch screen should scroll the page, not zoom or pan
            // the chart, and there is no modebar to undo a zoom with.
            lay.dragmode = false;
            return [{data: fig.data, layout: lay}, chips];
        }
        """,
        [Output("main-portfolio-chart-v2", "figure"),
         Output("chart-legend", "children")],
        [Input("chart-tabs", "active_tab"),
         Input("chart-figures-store", "data"),
         Input("narrow-screen", "data")],
        prevent_initial_call=True,
    )

    # Clientside and returning no_update while the width band is unchanged,
    # so the poll costs nothing but a matchMedia call per second.
    app.clientside_callback(
        """
        function(_n, current) {
            const narrow = window.matchMedia("(max-width: 768px)").matches;
            return narrow === Boolean(current)
                ? window.dash_clientside.no_update : narrow;
        }
        """,
        Output("narrow-screen", "data"),
        Input("viewport-poll", "n_intervals"),
        State("narrow-screen", "data"),
        prevent_initial_call=False,
    )

    # The value tab shows absolute € on the y-axis; privacy mode blurs those
    # ticks (style.css) via this marker class. Performance/drawdown are %.
    app.clientside_callback(
        "function(tab){ return tab === 'tab-value' ? 'money-axis' : ''; }",
        Output("main-portfolio-chart-v2", "className"),
        Input("chart-tabs", "active_tab"),
        prevent_initial_call=False,
    )

    # Privacy mode toggle (clientside so it reacts instantly)
    app.clientside_callback(
        """
        function(n_clicks, is_private) {
            const current = Boolean(is_private);
            const next = n_clicks ? !current : current;

            const icon = next
                ? {type: 'I', namespace: 'dash_html_components', props: {className: 'bi bi-eye me-2'}}
                : {type: 'I', namespace: 'dash_html_components', props: {className: 'bi bi-eye-slash me-2'}};

            const label = next ? 'Show Values' : 'Hide Values';
            const cls = next ? 'portfolio-analysis-page privacy-on' : 'portfolio-analysis-page';
            // Modals render in a portal on <body>, outside the page wrapper;
            // mirror the class there so .sensitive blurs inside them too.
            document.body.classList.toggle('privacy-on', next);

            return [next, [icon, label], cls];
        }
        """,
        [Output("privacy-mode", "data"),
         Output("toggle-privacy-btn", "children"),
         Output("portfolio-analysis-root", "className")],
        Input("toggle-privacy-btn", "n_clicks"),
        State("privacy-mode", "data"),
        prevent_initial_call=False,
    )
    
    # Comparison table
    @app.callback(
        Output("comparison-table-container", "children"),
        [Input("portfolio-data-store", "data"),
         Input("benchmark-selector", "value")],
        State("lang-store", "data"),
        prevent_initial_call=False
    )
    def update_comparison_table(data_json, benchmarks, lang_data):
        # No route guard: pages stay mounted, so an empty div rendered while
        # another page is visible would still be there on the way back.
        lang = get_lang(lang_data)
        if not data_json:
            return html.Div(t("pa.chart_empty", lang), className="text-muted text-center py-3")

        try:
            data = _full_portfolio(data_json)
            history = data.get("data", {}).get("history", [])
            if not history:
                return html.Div(t("pa.chart_no_hist", lang), className="text-muted text-center py-3")

            windows = window_returns(history)
            first_date = windows["TOTAL"]["start"]
            last_date = pd.Timestamp(max(row["date"] for row in history))

            rows = [{
                "asset": t("pa.your_portfolio", lang),
                "is_portfolio": True,
                "values": {name: row["return"] for name, row in windows.items()},
                "missing": {name: row["missing"] for name, row in windows.items()},
            }]

            # One fetch per benchmark, deep enough for the longest column.
            fetch_start = (last_date - timedelta(days=365 * 11)).strftime("%Y-%m-%d")
            fetch_end = last_date.strftime("%Y-%m-%d")

            last_closes = {}
            for bench in (benchmarks or []):
                bench_data = fetch_benchmark_data(bench, fetch_start, fetch_end)
                if bench_data is None or len(bench_data) == 0:
                    continue
                bdf = bench_data.copy()
                bdf['Date'] = pd.to_datetime(bdf['Date'])
                bdf = bdf.sort_values('Date')
                last_closes[bench] = bdf['Date'].iloc[-1]
                current_bench = bdf['Close'].iloc[-1]

                ytd_base = bdf['Close'].iloc[year_start_index(bdf['Date'], last_date.year)]
                ytd_b = (current_bench - ytd_base) / ytd_base * 100 if ytd_base > 0 else None

                # "Total" is the same window as the portfolio's own history, so
                # the two Total cells answer the same question.
                since_inception = bdf[bdf['Date'] >= first_date]
                total_b = None
                if len(since_inception) > 0:
                    base = since_inception['Close'].iloc[0]
                    total_b = (current_bench - base) / base * 100 if base > 0 else None

                rows.append({
                    "asset": _bench_name(bench),
                    "is_portfolio": False,
                    "values": {
                        "1D": bench_trailing_return(bdf, 1),
                        "1W": bench_trailing_return(bdf, 7),
                        "1M": bench_trailing_return(bdf, 30),
                        "3M": bench_trailing_return(bdf, 90),
                        "YTD": ytd_b,
                        "1Y": bench_trailing_return(bdf, 365),
                        "2Y": bench_trailing_return(bdf, 365 * 2),
                        "3Y": bench_trailing_return(bdf, 365 * 3),
                        "5Y": bench_trailing_return(bdf, 365 * 5),
                        "10Y": bench_trailing_return(bdf, 365 * 10),
                        "TOTAL": total_b,
                    },
                })

            periods = ["1D", "1W", "1M", "3M", "YTD", "1Y", "2Y", "3Y", "5Y", "10Y", "TOTAL"]
            headers = {p_: (t("pa.total", lang).upper() if p_ == "TOTAL" else p_) for p_ in periods}

            # Colour scale: hue by sign, intensity by size relative to the
            # largest absolute move in the same column, so a column of small
            # daily moves is still readable.
            scale_by_period = {}
            for p_ in periods:
                magnitudes = [abs(r["values"][p_]) for r in rows if r["values"].get(p_) is not None]
                scale_by_period[p_] = max(magnitudes) if magnitudes else 1.0

            def cell(value, period, missing=None):
                if value is None or not math.isfinite(value):
                    why = "pa.needs_prices" if missing == "prices" else "pa.cmp_na"
                    return html.Td("-", className="pcmp-na", title=t(why, lang))
                scale = scale_by_period.get(period) or 1.0
                weight = min(1.0, abs(value) / scale) if scale > 0 else 0.0
                if abs(value) < 0.05:
                    color, bg = "#64748b", "transparent"
                elif value > 0:
                    color = "#047857"
                    bg = f"rgba(5, 150, 105, {0.05 + 0.13 * weight:.3f})"
                else:
                    color = "#b91c1c"
                    bg = f"rgba(220, 38, 38, {0.05 + 0.13 * weight:.3f})"
                return html.Td(
                    cu.fmt_pct(value, lang, 1, signed=True),
                    className="pcmp-num",
                    style={"color": color, "backgroundColor": bg},
                )

            # The hint sits outside the scrolling wrapper: inside it, it
            # travelled sideways with the table and left the screen.
            table = html.Div([
                html.Div(
                    html.Table([
                        html.Thead(html.Tr(
                            [html.Th(t("pa.cmp_asset", lang), className="pcmp-asset-head")]
                            + [html.Th(headers[p_], className="pcmp-head") for p_ in periods]
                        )),
                        html.Tbody([
                            html.Tr(
                                [html.Td(r["asset"], className="pcmp-asset")]
                                + [cell(r["values"].get(p_), p_, r.get("missing", {}).get(p_))
                                   for p_ in periods],
                                className="pcmp-row-portfolio" if r["is_portfolio"] else "",
                            ) for r in rows
                        ]),
                    ], className="pcmp-table"),
                    className="pcmp-wrap"),
                html.P(t("pa.cmp_hint", lang), className="pcmp-hint"),
                html.P(t("pa.cmp_no_prices", lang), className="pcmp-hint pcmp-hint-prices")
                if any(row["missing"] == "prices" for row in windows.values()) else None,
                calculation_details(data, windows, last_date, last_closes, lang),
            ])

            return table

        except Exception as e:
            _log.warning("Error creating table: %s", e)
            return html.Div(f"Error: {str(e)}", className="text-danger text-center py-3")
