"""Where daily prices come from, for any security a user may hold.

1. Trade Republic itself. It has daily closes in euro for everything it
   trades, shares, ETFs, bonds, certificates and crypto, also for securities
   that are gone by now, and they are the prices the user sees in the app.
   It reaches back about five years. The request lives in tr_api.py because
   it needs the connection; this module reads the answer.
2. Yahoo Finance for the time before that, or when Trade Republic does not
   answer. Yahoo has no list of ISINs, so a symbol has to be found first, and
   a symbol only counts once it has delivered prices that fit the ones known.
3. CoinGecko for crypto Yahoo does not have. Without an account it only gives
   the last 365 days.
"""

import logging
import math
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import pandas as pd
import requests
import yfinance as yf

from core.log_privacy import anon

log = logging.getLogger(__name__)


# ============================================================================
# TRADE REPUBLIC
# ============================================================================

DAY_MS = 24 * 60 * 60 * 1000

# Lang & Schwarz comes first, it is where Trade Republic trades by default.
_PREFERRED_EXCHANGES = ("LSX", "BHS", "TDG", "B2C", "XETR", "XFRA", "WLD")
# These quote in their own currency.
_FOREIGN_EXCHANGES = {"XNAS", "XNYS", "XLON", "XSWX", "XWAR", "XASE"}


def history_request(isin: str, exchange: str, time_range: str) -> Dict:
    return {"type": "aggregateHistoryLight", "id": f"{isin}.{exchange}",
            "range": time_range, "resolution": DAY_MS}


def range_since(last_day: Optional[str]) -> str:
    """The shortest range that overlaps with what is held up to *last_day*."""
    if last_day:
        gap = (datetime.now() - datetime.strptime(last_day, "%Y-%m-%d")).days
        for days, name in ((20, "1m"), (80, "3m"), (350, "1y")):
            if gap <= days:
                return name
    return "5y"


def exchanges_of(instrument: Optional[Dict], isin: str) -> List[str]:
    """Exchanges to ask for prices of *isin*, the best one first."""
    offered = [e["slug"] for e in (instrument or {}).get("exchanges") or []
               if isinstance(e, dict) and e.get("slug")]
    offered += [str(e) for e in (instrument or {}).get("exchangeIds") or []]
    offered = [e for e in dict.fromkeys(offered) if e not in _FOREIGN_EXCHANGES]
    if not offered:
        return ["BHS" if crypto_code(isin) else "LSX"]
    return sorted(offered, key=lambda e: _PREFERRED_EXCHANGES.index(e)
                  if e in _PREFERRED_EXCHANGES else len(_PREFERRED_EXCHANGES))


def read_history(response: Optional[Dict], is_bond: bool = False) -> Optional[pd.Series]:
    """Closes per day in euro from Trade Republic's answer.

    ``close`` is adjusted for splits only. ``adjValue`` is not used, because
    dividends already count as cash in the portfolio. Today has no close yet.
    """
    closes = {}
    for candle in (response or {}).get("aggregates") or []:
        try:
            day = pd.Timestamp(int(candle["time"]), unit="ms").normalize()
            close = float(candle["close"])
        except (KeyError, TypeError, ValueError):
            continue
        if close > 0:
            closes[day] = close
    series = pd.Series(closes, dtype=float).sort_index()
    if len(series):
        series = series[series.index < pd.Timestamp(datetime.now().date())]
    if not len(series):
        return None
    series = drop_spikes(series)
    # Bonds are quoted in percent of their nominal value.
    if is_bond and series.median() > 10:
        series = series / 100.0
    return series


# ============================================================================
# CRYPTO
# ============================================================================

def crypto_code(isin: str) -> Optional[str]:
    """"LINK" for XF000LINK010. Trade Republic builds these numbers itself:
    XF, zeros to fill up, the short name of the coin, check digits."""
    found = re.match(r"^XF0*(\d?[A-Z]+)\d+$", isin or "")
    return found.group(1) if found and len(isin) == 12 else None


# Every coin Trade Republic offers (as of January 2027), and its CoinGecko name.
COINGECKO_IDS = {
    "BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "XRP": "ripple",
    "LINK": "chainlink", "NEAR": "near", "ADA": "cardano", "ALGO": "algorand",
    "AVAX": "avalanche-2", "FET": "fetch-ai", "XLM": "stellar",
    "HBAR": "hedera-hashgraph", "DOGE": "dogecoin", "QNT": "quant-network",
    "SUI": "sui", "BCH": "bitcoin-cash", "TRX": "tron", "UNI": "uniswap",
    "DOT": "polkadot", "AAVE": "aave", "LTC": "litecoin", "RENDER": "render-token",
    "MATIC": "polygon-ecosystem-token", "ETC": "ethereum-classic", "YFI": "yearn-finance",
    "GRT": "the-graph", "TON": "the-open-network", "LDO": "lido-dao",
    "COMP": "compound-governance-token", "SKY": "sky", "TRUMP": "official-trump",
    "AUDIO": "audius", "BAND": "band-protocol", "ZRX": "0x", "IMX": "immutable-x",
    "CHZ": "chiliz", "SAND": "the-sandbox", "CRV": "curve-dao-token",
    "CTSI": "cartesi", "AXS": "axie-infinity", "OGN": "origin-protocol",
    "SUSHI": "sushi", "UMA": "uma", "KNC": "kyber-network-crystal", "1INCH": "1inch",
    "SNX": "havven", "MELANIA": "melania-meme", "BNT": "bancor",
    "BAT": "basic-attention-token",
}

# Short names are not unique among coins. For these Yahoo's NAME-EUR was
# checked to be the coin meant. Any other has to fit known prices.
_YAHOO_COINS = {
    "BTC", "ETH", "SOL", "XRP", "ADA", "DOT", "LTC", "LINK", "AVAX", "DOGE",
    "BCH", "XLM", "ALGO", "AAVE", "TRX", "ETC", "SAND", "CRV", "SNX", "YFI",
    "SUSHI", "1INCH", "BAT", "ZRX", "AXS", "CHZ", "HBAR", "FET",
}


def coingecko_closes(isin: str, first_day: pd.Timestamp) -> Tuple[Optional[pd.Series], str]:
    """(closes in euro, name of the coin) from CoinGecko, at most 365 days."""
    coin = COINGECKO_IDS.get(crypto_code(isin) or "")
    if not coin:
        return None, ""
    days = min(365, max(2, (datetime.now() - first_day).days + 2))
    try:
        answer = requests.get(
            f"https://api.coingecko.com/api/v3/coins/{coin}/market_chart",
            params={"vs_currency": "eur", "days": days, "interval": "daily"}, timeout=30)
        if answer.status_code != 200:
            log.warning("CoinGecko answered %s for %s", answer.status_code, anon(coin))
            return None, coin
        # The value at midnight UTC is the close of the day before. The last
        # one is the current price.
        closes = {pd.Timestamp(int(ms), unit="ms").normalize() - timedelta(days=1): float(price)
                  for ms, price in (answer.json().get("prices") or [])[:-1] if price}
    except Exception as exc:
        log.warning("CoinGecko failed for %s: %s", anon(coin), type(exc).__name__)
        return None, coin
    return (pd.Series(closes, dtype=float).sort_index() if closes else None), coin


# ============================================================================
# YAHOO FINANCE
# ============================================================================

# OpenFIGI's exchange code -> ending of the Yahoo symbol.
_YAHOO_SUFFIX = {
    "GY": ".DE", "GF": ".F", "GS": ".SG", "NA": ".AS", "FP": ".PA", "IM": ".MI",
    "SM": ".MC", "AV": ".VI", "BB": ".BR", "PL": ".LS", "FH": ".HE", "ID": ".IR",
    "LN": ".L", "SE": ".SW", "SW": ".SW", "DC": ".CO", "SS": ".ST", "NO": ".OL",
    "PW": ".WA", "US": "", "UN": "", "UW": "", "UQ": "", "UR": "", "UA": "",
    "CT": ".TO", "CV": ".V", "HK": ".HK", "JT": ".T", "AT": ".AX", "KS": ".KS",
    "SP": ".SI",
}
_MAX_CANDIDATES = 8


def _search_yahoo(text: str) -> List[str]:
    return [q["symbol"] for q in yf.Search(text, max_results=8, news_count=0).quotes
            if q.get("symbol")]


def _ask_openfigi(isin: str) -> List[str]:
    answer = requests.post("https://api.openfigi.com/v3/mapping",
                           json=[{"idType": "ID_ISIN", "idValue": isin}], timeout=10)
    answer.raise_for_status()
    found = []
    for item in (answer.json() or [{}])[0].get("data") or []:
        ticker, exchange = item.get("ticker"), item.get("exchCode")
        if not ticker or exchange not in _YAHOO_SUFFIX:
            continue
        ticker = ticker.rstrip("/").replace("/", "-")
        if exchange == "HK":
            ticker = ticker.zfill(4)
        found.append(ticker + _YAHOO_SUFFIX[exchange])
    # Listings in euro first, they need no exchange rate.
    euro = (".DE", ".PA", ".AS", ".MI", ".F")
    return sorted(dict.fromkeys(found), key=lambda s: next(
        (i for i, end in enumerate(euro) if s.endswith(end)), len(euro)))


def yahoo_candidates(isin: str):
    """Yields Yahoo symbols for *isin*, the most likely first.

    Raises what the services raise, so that the caller can tell "there is
    none" from "nobody answered".
    """
    coin = crypto_code(isin)
    if coin:
        yield f"{coin}-EUR"
        return
    seen, failed = set(), None
    for source in (_search_yahoo, _ask_openfigi):
        try:
            symbols = source(isin)
        except Exception as exc:
            log.info("Symbol search failed for %s: %s", anon(isin), type(exc).__name__)
            failed = exc
            continue
        for symbol in symbols:
            if symbol not in seen and len(seen) < _MAX_CANDIDATES:
                seen.add(symbol)
                yield symbol
    if failed:
        raise failed


def needs_proof(isin: str) -> bool:
    """Whether a symbol found for *isin* may belong to something else."""
    coin = crypto_code(isin)
    return bool(coin) and coin not in _YAHOO_COINS


def yahoo_closes(symbol: str, start, end) -> Tuple[Optional[pd.Series], str]:
    """(closes per day in the currency of the listing, that currency).

    Adjusted for splits, not for dividends. Dividends arrive as cash in the
    portfolio; taking them out of the old prices as well counted every one of
    them twice.
    """
    ticker = yf.Ticker(symbol)
    frame = ticker.history(start=start, end=end, auto_adjust=False)
    if frame is None or len(frame) == 0:
        return None, ""
    currency = (getattr(ticker, "history_metadata", None) or {}).get("currency")
    currency = currency or (ticker.info or {}).get("currency")
    if not currency:
        # A guessed currency can be wrong by a factor of 100 (pence).
        log.warning("Yahoo names no currency for %s, prices left out", anon(symbol))
        return None, ""
    closes = pd.to_numeric(frame["Close"], errors="coerce").dropna()
    days = pd.DatetimeIndex(closes.index)
    closes.index = (days.tz_localize(None) if days.tz is not None else days).normalize()
    return drop_spikes(closes[closes > 0].sort_index()), currency


def drop_spikes(closes: pd.Series) -> pd.Series:
    """Without closes that jump away by half and are back the next day.

    Yahoo mixes up pence and pounds on single days of some London listings, and
    Trade Republic has a few single days like that as well.
    """
    before, after = closes / closes.shift(1), closes.shift(-1) / closes.shift(1)
    jumps = (before > 1.5) | (before < 1 / 1.5)
    back = (after > 0.8) & (after < 1.25)
    return closes[~(jumps & back)]


def unadjusted_before(closes: Dict[str, float], split_day: str, factor: float) -> Optional[str]:
    """The day before which *closes* still count the shares of before a split.

    Closes are adjusted for splits as a rule, then the split leaves no trace.
    For a few securities Trade Republic does not do that, and the close falls
    by the factor of the split. None when the closes are fine. Small factors
    are left alone, an ordinary day can look like them.
    """
    if 1 / 1.5 < factor < 1.5:
        return None
    middle = datetime.strptime(split_day, "%Y-%m-%d")
    first, last = ((middle + timedelta(days=n)).strftime("%Y-%m-%d") for n in (-14, 7))
    days = [d for d in sorted(closes) if first <= d <= last]
    jumps = [(abs(math.log(closes[a] / closes[b] / factor)), b) for a, b in zip(days, days[1:])]
    if not jumps:
        return None
    distance, day = min(jumps)
    return day if distance < abs(math.log(factor)) / 2 else None


def fits(closes: pd.Series, known: Dict[str, float]) -> Optional[bool]:
    """Whether *closes* are those of the security *known* belongs to.

    None when they have no day in common.
    """
    ratios = [close / known[day.strftime("%Y-%m-%d")] for day, close in closes.items()
              if known.get(day.strftime("%Y-%m-%d"))]
    if not ratios:
        return None
    return bool(0.95 < pd.Series(ratios).median() < 1.05)
