"""Daily exchange rates against the euro.

A price from last year has to be converted with last year's rate. Converting
it with today's rate takes the currency's own movement out of the result: a
US share that stood still while the dollar lost 11 % looked unchanged.

Rates are kept as Yahoo quotes them, in units of the foreign currency for one
euro ("1 € = 1.17 USD"), because that is also how the page shows them.
"""

import json
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional

import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

FX_CACHE_FILE = Path.home() / ".pytr" / "fx_cache.json"

# Quoted in hundredths of the currency: (main currency, divisor).
_MINOR_UNITS = {"GBp": ("GBP", 100.0), "GBX": ("GBP", 100.0),
                "ILA": ("ILS", 100.0), "ZAc": ("ZAR", 100.0)}
_ALIASES = {"CNH": "CNY"}

# A rate may be this old: weekends and holidays have none of their own.
MAX_RATE_AGE = timedelta(days=7)
_RETRY_SECONDS = 3600

_rates: Dict[str, pd.Series] = {}
_loaded = False
_asked: Dict[str, tuple] = {}      # currency -> (time of last request, first day)
_lock = threading.RLock()


def main_currency(currency: str) -> tuple:
    """("GBP", 100.0) for pence, (currency, 1.0) for everything else."""
    main, divisor = _MINOR_UNITS.get(currency, (currency, 1.0))
    return _ALIASES.get(main, main), divisor


def _load():
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        stored = json.loads(FX_CACHE_FILE.read_text(encoding="utf-8"))
        for currency, days in stored.items():
            _rates[currency] = pd.Series(
                list(days.values()), index=pd.to_datetime(list(days)), dtype=float).sort_index()
    except FileNotFoundError:
        pass
    except Exception as exc:
        log.warning("Exchange rate cache could not be read: %s", exc)


def _save():
    try:
        FX_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        FX_CACHE_FILE.write_text(json.dumps({
            currency: {d.strftime("%Y-%m-%d"): float(v) for d, v in series.items()}
            for currency, series in _rates.items()}), encoding="utf-8")
    except Exception as exc:
        log.warning("Exchange rate cache could not be written: %s", exc)


def _download(currency: str, start, end) -> Optional[pd.Series]:
    """Units of *currency* for one euro, per day."""
    for symbol, inverted in ((f"EUR{currency}=X", False), (f"{currency}EUR=X", True)):
        try:
            frame = yf.Ticker(symbol).history(start=start, end=end)
        except Exception as exc:
            log.debug("No exchange rates from %s: %s", symbol, exc)
            continue
        if frame is None or len(frame) == 0 or "Close" not in frame:
            continue
        days = pd.DatetimeIndex(frame.index)
        if days.tz is not None:
            days = days.tz_localize(None)
        series = pd.Series(pd.to_numeric(frame["Close"], errors="coerce").to_numpy(dtype=float),
                           index=days.normalize()).dropna()
        series = series[series > 0]
        if len(series):
            return (1 / series if inverted else series).sort_index()
    return None


def rates(currency: str, start=None, end=None, fetch: bool = True) -> Optional[pd.Series]:
    """Daily units of *currency* per euro that cover *start* to *end*.

    With ``fetch`` off only the rates already held are returned. Returns None
    when there are none.
    """
    currency, _ = main_currency(currency)
    today = pd.Timestamp(datetime.now().date())
    start = pd.Timestamp(start if start is not None else today).normalize()
    end = min(pd.Timestamp(end if end is not None else today).normalize(), today)
    with _lock:
        _load()
        held = _rates.get(currency)
        covered = (held is not None and len(held) > 0
                   and held.index[0] <= start and held.index[-1] >= end - timedelta(days=1))
        asked_at, asked_from = _asked.get(currency, (0.0, today + timedelta(days=1)))
        just_asked = time.time() - asked_at < _RETRY_SECONDS and asked_from <= start
        if fetch and not covered and not just_asked:
            first = start - timedelta(days=10)
            if held is not None and len(held):
                first = min(first, held.index[0])
            _asked[currency] = (time.time(), start)
            fresh = _download(currency, first, today + timedelta(days=1))
            if fresh is not None:
                # Today's rate still moves, so it is never stored as final.
                fresh = fresh[fresh.index < today]
            if fresh is not None and len(fresh):
                if held is not None:
                    fresh = pd.concat([held, fresh])
                    fresh = fresh[~fresh.index.duplicated(keep="last")].sort_index()
                held = _rates[currency] = fresh
                _save()
        return held if held is not None and len(held) else None


def rate_on(currency: str, day, fetch: bool = False) -> Optional[tuple]:
    """(units per euro, day of that rate) in effect on *day*, or None."""
    day = pd.Timestamp(day).normalize()
    series = rates(currency, day, day, fetch=fetch)
    if series is None:
        return None
    position = series.index.searchsorted(day, side="right") - 1
    if position < 0 or day - series.index[position] > MAX_RATE_AGE:
        return None
    return float(series.iloc[position]), series.index[position]


def to_eur(prices: pd.Series, currency: str) -> Optional[pd.Series]:
    """Convert a daily price series with the rate of each day.

    Days without a rate are dropped. They are never converted with a rate
    from another time. None when there is no rate at all.
    """
    if currency == "EUR" or len(prices) == 0:
        return prices
    main, divisor = main_currency(currency)
    if main == "EUR":
        return prices / divisor
    series = rates(main, prices.index[0], prices.index[-1])
    if series is None:
        return None
    on_day = series.reindex(prices.index, method="ffill", tolerance=MAX_RATE_AGE)
    return (prices / divisor / on_day).dropna()
