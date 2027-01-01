"""
Portfolio History Calculator
Builds accurate historical portfolio values using transaction data and market prices.

This is a SEPARATE step from TR sync - called explicitly via "Recalculate History" button.
"""

import bisect
import json
import os
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
import pandas as pd
import logging

# Instrument names, ISINs and amounts never go into a log line.
from core.log_privacy import anon
from components import fx_rates, price_sources

log = logging.getLogger(__name__)


def recent_daily_dates(end_date, days: int = 7) -> Set:
    """Daily grid points for the last *days* days up to *end_date*.

    The history grid is weekly/monthly plus transaction dates, so without
    these the "previous" point before today can be up to a week old, and a
    1D/1W trailing window (comparison table) silently measures that longer
    span instead."""
    return {end_date - timedelta(days=k) for k in range(days + 1)}

# Cache directory
CACHE_DIR = Path.home() / ".pytr"
# {isin: {date: price in EUR}}. The older price_cache.json holds closes that
# were converted with the exchange rate of the download day and had dividends
# taken out, so it is not read any more.
PRICE_CACHE_FILE = CACHE_DIR / "price_cache_eur.json"
# {isin: {"source", "symbol", "currency"}}: where those closes come from.
# The source "none" means nobody has prices for it. Closes from Trade Republic
# also carry "from" and "until", the days its answer covers, and "others", the
# source of the days it does not have.
PRICE_SOURCE_FILE = CACHE_DIR / "price_sources.json"
PORTFOLIO_HISTORY_CACHE_FILE = CACHE_DIR / "portfolio_history_cache.json"
# {isin: {"symbol", "asked"}}: the Yahoo symbol that delivered prices, or None
# and the day on which nothing was found.
ISIN_SYMBOL_CACHE_FILE = CACHE_DIR / "yahoo_symbols.json"
# After this many days a search that found nothing is repeated.
SEARCH_AGAIN_DAYS = 7
# Several syncs run at the same time and share these files.
_cache_lock = threading.RLock()

# ============================================================================
# TICKER MAPPINGS - See docs/portfolio_valuation.md for full documentation
# ============================================================================

# US stocks MUST use explicit tickers (Yahoo cannot look up US ISINs)
# All US stocks return USD prices - must convert to EUR
US_STOCK_TICKERS = {
    "US0846707026": "BRK-B",       # Berkshire Hathaway
    "US02079K3059": "GOOGL",       # Alphabet Class A
    "US5949181045": "MSFT",        # Microsoft
    "US0378331005": "AAPL",        # Apple
    "US67066G1040": "NVDA",        # NVIDIA
    "US0231351067": "AMZN",        # Amazon
    "US1912161007": "KO",          # Coca-Cola
    "US00724F1012": "ADBE",        # Adobe
    "US88160R1014": "TSLA",        # Tesla
    "US8740391003": "TSM",         # TSMC ADR
    "US5533681012": "MP",          # MP Materials
    "US5949724083": "MSTR",        # MicroStrategy
    "US92922P1066": "WTI",         # W&T Offshore
    "US6974351057": "PANW",        # Palo Alto Networks
    "US5398301094": "LMT",         # Lockheed Martin
    "US30303M1027": "META",        # Meta
    "US5024311095": "LLY",         # Eli Lilly
    "US4781601046": "JNJ",         # Johnson & Johnson
    "US7427181091": "PG",          # Procter & Gamble
    "US0970231058": "BA",          # Boeing
    "US6541061031": "NKE",         # Nike
    "US2546871060": "DIS",         # Walt Disney
    "US0605051046": "BAC",         # Bank of America
    "US46625H1005": "JPM",         # JPMorgan Chase
    "US62914V1061": "NIO",         # NIO
    "US98422D1054": "XPEV",        # XPeng
    "DK0062498333": "NVO",         # Novo Nordisk (ADR, returns USD)
}

# Non-USD foreign stocks that need explicit tickers + currency handling
FOREIGN_STOCK_TICKERS = {
    # Japanese (returns JPY)
    "JP3436100006": ("9984.T", "JPY"),      # SoftBank Tokyo
    # Hong Kong (returns HKD)  
    "CNE100000296": ("1211.HK", "HKD"),     # BYD Hong Kong
    # German (returns EUR)
    "DE000ENER6Y0": ("ENR.DE", "EUR"),      # Siemens Energy
    "DE0007030009": ("RHM.DE", "EUR"),      # Rheinmetall
    "DE0005810055": ("DBK.DE", "EUR"),      # Deutsche Bank
    "DE0007164600": ("SAP.DE", "EUR"),      # SAP SE
    "DE000A1EWWW0": ("ADS.DE", "EUR"),      # Adidas
    "DE0007236101": ("SIE.DE", "EUR"),      # Siemens
    "DE0008404005": ("ALV.DE", "EUR"),      # Allianz
    "DE0007100000": ("MBG.DE", "EUR"),      # Mercedes-Benz
    "DE0005557508": ("DTE.DE", "EUR"),      # Deutsche Telekom
    "DE000BASF111": ("BAS.DE", "EUR"),      # BASF
    "DE0008232125": ("LHA.DE", "EUR"),      # Lufthansa
    # UK (check currency - some are USD, some GBP)
    "JE00B1VS3333": ("PHAG.L", "USD"),      # Physical Silver (WisdomTree)
    # French
    "FR0000121014": ("MC.PA", "EUR"),       # LVMH
    # Danish (returns DKK)
    "DK0010268606": ("NOVO-B.CO", "DKK"),   # Novo Nordisk (Copenhagen)
    # Dutch (returns EUR)
    "NL0010273215": ("ASML.AS", "EUR"),     # ASML
    # UK
    "GB0002374006": ("DGE.L", "GBP"),       # Diageo
}

# Legacy mapping for backward compatibility with existing code
KNOWN_ISIN_MAPPINGS = {
    **US_STOCK_TICKERS,
    **{k: v[0] for k, v in FOREIGN_STOCK_TICKERS.items()},
}


def _load_json_cache(path: Path) -> Dict:
    """Load a JSON cache file."""
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except:
            pass
    return {}


def _save_json_cache(path: Path, data: Dict):
    """Save data to a JSON cache file."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # Written beside and moved into place, so nobody reads half a file.
    beside = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}")
    beside.write_text(json.dumps(data), encoding="utf-8")
    os.replace(beside, path)


# Global mapping for name → ISIN lookups (populated from current positions)
# This handles cases where transactions have different icons/ISINs than current positions
_NAME_TO_ISIN_MAP: Dict[str, str] = {}
_OLD_ISIN_TO_NEW_ISIN: Dict[str, str] = {}


def set_isin_mappings(positions: List[Dict]) -> None:
    """
    Build mappings from position names and old ISINs to current ISINs.
    
    This handles:
    1. Bonds with bondissuer-XXX icons (no ISIN extractable)
    2. ISIN changes from corporate restructuring
    3. Instruments where the transaction icon differs from current position
    """
    global _NAME_TO_ISIN_MAP, _OLD_ISIN_TO_NEW_ISIN
    _NAME_TO_ISIN_MAP = {}
    _OLD_ISIN_TO_NEW_ISIN = {}
    
    for pos in positions:
        isin = pos.get('isin', '')
        name = pos.get('name', '')
        if isin and name:
            # Normalize name for matching (remove extra spaces, lowercase)
            normalized_name = ' '.join(name.lower().split())
            _NAME_TO_ISIN_MAP[normalized_name] = isin
            # Also map the name as-is
            _NAME_TO_ISIN_MAP[name] = isin
    
    log.info(f"Set up ISIN mappings for {len(_NAME_TO_ISIN_MAP)} position names")


def extract_isin_from_icon(icon: str, title: str = None) -> Optional[str]:
    """
    Extract ISIN from transaction icon field like 'logos/IE00B5BMR087/v2'.
    
    Falls back to name-based lookup for:
    - Bonds with 'bondissuer-XXX' icons
    - Any icon that doesn't contain a valid ISIN
    
    Args:
        icon: The icon URL from the transaction
        title: Optional transaction title for name-based lookup
        
    Returns:
        The ISIN, or None if not found
    """
    if not icon:
        return None
    
    # Try to extract ISIN from icon
    match = re.search(r'logos/([A-Z0-9]{12})', icon)
    if match:
        isin = match.group(1)
        # Check if this is an old ISIN that should be mapped to a new one
        if isin in _OLD_ISIN_TO_NEW_ISIN:
            return _OLD_ISIN_TO_NEW_ISIN[isin]
        return isin
    
    # ISIN not in icon - try name-based lookup
    if title:
        # Try exact match first
        if title in _NAME_TO_ISIN_MAP:
            return _NAME_TO_ISIN_MAP[title]
        
        # Try normalized match
        normalized = ' '.join(title.lower().split())
        if normalized in _NAME_TO_ISIN_MAP:
            return _NAME_TO_ISIN_MAP[normalized]
    
    return None


def booking_isin(txn: Dict) -> Optional[str]:
    """The security a booking is about.

    The icon is not enough: bonds and certificates can carry the logo of the
    company behind them, so the purchase of an Apple bond looked like one of
    the Apple share. The details of a booking name the security itself, and
    the sync keeps that as ``instrumentIsin``.
    """
    return txn.get("instrumentIsin") or extract_isin_from_icon(
        txn.get("icon") or "", txn.get("title"))


def is_bond_booking(txn: Dict) -> bool:
    return "bondissuer" in str(txn.get("icon")) or txn.get("instrumentType") == "bond"


# A close counts for the days after it until the next one. Ten days covers the
# longest holidays; anything older is not the price of that day.
MAX_PRICE_AGE = timedelta(days=10)


def stale_spans(prices: Dict[str, float], until: str) -> List[List[str]]:
    """[first day, last day] of every stretch without a price of its own.

    Two days may pass, which is a weekend. From the third on a trading day is
    missing and the value of that day is only the last known one.
    """
    days = sorted(prices)
    end = datetime.strptime(until, "%Y-%m-%d") + timedelta(days=1)
    spans = []
    for day, following in zip(days, days[1:] + [end.strftime("%Y-%m-%d")]):
        first = datetime.strptime(day, "%Y-%m-%d") + timedelta(days=3)
        last = datetime.strptime(following, "%Y-%m-%d") - timedelta(days=1)
        if first <= last:
            spans.append([first.strftime("%Y-%m-%d"), last.strftime("%Y-%m-%d")])
    return spans


def in_spans(day: str, spans: Optional[List[List[str]]]) -> bool:
    """Whether *day* lies in one of the (sorted) spans."""
    at = bisect.bisect_right(spans or [], [day, "9999"]) - 1
    return at >= 0 and day <= spans[at][1]


def price_source(isin: str) -> Optional[Dict]:
    """Where the daily closes of *isin* come from, None when there are none."""
    return _load_json_cache(PRICE_SOURCE_FILE).get(isin)


def _save_price_source(isin: str, **entry):
    with _cache_lock:
        sources = _load_json_cache(PRICE_SOURCE_FILE)
        if sources.get(isin) != entry:
            sources[isin] = entry
            _save_json_cache(PRICE_SOURCE_FILE, sources)


def has_no_market_price(isin: str) -> bool:
    """Whether nobody publishes a daily price we can read."""
    return (price_source(isin) or {}).get("source") == "none"


def _days_ago(day: Optional[str]) -> float:
    return (datetime.now() - datetime.strptime(day, "%Y-%m-%d")).days if day else float("inf")


def last_trade_republic_days(isins) -> Dict[str, str]:
    """{isin: last day with a close}, for those held from Trade Republic."""
    sources, cache = _load_json_cache(PRICE_SOURCE_FILE), _load_json_cache(PRICE_CACHE_FILE)
    return {isin: max(cache[isin]) for isin in isins
            if cache.get(isin)
            and (sources.get(isin) or {}).get("source") == "traderepublic"}


def store_trade_republic_closes(answers: Dict[str, Tuple[pd.Series, str, bool]]) -> List[str]:
    """Keep closes that came from Trade Republic.

    *answers* is {isin: (closes, exchange, whether this is all there is)}. An
    answer with everything replaces what was held, one with the last weeks is
    added to it. Returns the ISINs whose new closes do not continue the held
    ones, after a split for example. For those everything has to be asked for.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    again = []
    with _cache_lock:
        cache = _load_json_cache(PRICE_CACHE_FILE)
        sources = _load_json_cache(PRICE_SOURCE_FILE)
        for isin, (closes, exchange, everything) in answers.items():
            held = cache.get(isin) or {}
            source = sources.get(isin) or {}
            if not everything and not price_sources.fits(closes, held):
                again.append(isin)
                continue
            # Every weekday gets a price, a holiday that of the day before.
            last = min(closes.index[-1] + MAX_PRICE_AGE,
                       pd.Timestamp(today) - timedelta(days=1))
            grid = pd.bdate_range(closes.index[0], max(last, closes.index[-1]))
            daily = closes.reindex(grid.union(closes.index), method="ffill",
                                   tolerance=MAX_PRICE_AGE).dropna()
            fresh = {d.strftime("%Y-%m-%d"): float(v) for d, v in daily.items()}
            first = min(fresh)
            from_tr = source.get("source") == "traderepublic"
            if everything:
                # The days before stay as long as they fit what follows.
                keep = price_sources.fits(closes, held)
                held = {d: v for d, v in held.items() if d < first} if keep else {}
                if not held:
                    source = {}
                elif not from_tr:
                    source = {"others": source}
            cache[isin] = {**held, **fresh}
            sources[isin] = {**source, "source": "traderepublic", "symbol": exchange,
                             "currency": "EUR", "until": today,
                             "from": min(first, source.get("from", first))}
        _save_json_cache(PRICE_CACHE_FILE, cache)
        _save_json_cache(PRICE_SOURCE_FILE, sources)
    return again


# ============================================================================
# SHARES AND SPLITS
# ============================================================================

BUY_SUBTITLES = {'Kauforder', 'Sparplan ausgeführt', 'Limit-Buy-Order',
                 'Spin-off', 'Fusion', 'Tausch'}
SELL_SUBTITLES = {'Verkaufsorder', 'Limit-Sell-Order', 'Stop-Sell-Order'}
# The holding is gone afterwards, whatever number the booking carries.
END_SUBTITLES = {'Wertlos', 'Tilgung'}


def _positive(value) -> float:
    try:
        return abs(float(value or 0))
    except (TypeError, ValueError):
        return 0.0


def share_ledger(transactions: List[Dict], is_bond: bool = False,
                 price_on=None) -> Dict[str, List]:
    """The trades of ONE security, counted in today's shares.

    Market closes are adjusted for splits, so the share counts have to be as
    well: 10 shares before a 10:1 split are 100 of today's shares. Without
    that, the days before a split were worth a tenth of the truth.

    Returns ``trades`` as [date, shares (negative for a sale), amount in EUR],
    ``unknown`` in the same form for trades whose share count is missing
    (shares hold the direction, +1 or -1), ``splits`` as (date, factor) and
    ``ends`` as the dates on which the security expired or was repaid.
    """
    trades, unknown, splits, ends = [], [], [], []
    held = 0.0
    for txn in sorted(transactions, key=lambda x: str(x.get("timestamp") or "")):
        day = str(txn.get("timestamp") or "")[:10]
        subtitle = txn.get("subtitle") or ""
        if not day:
            continue
        shares, amount = _positive(txn.get("shares")), _positive(txn.get("amount"))

        if subtitle in END_SUBTITLES:
            trades.append([day, -held, amount])
            ends.append(day)
            held = 0.0
            continue
        free_shares = subtitle in ("Aktiensplit", "Bonusaktien") and not amount
        if (free_shares or subtitle == "Reverse Split") and shares and held > 0:
            after = held + shares if free_shares else held - shares
            if after > 0:
                factor = after / held
                for trade in trades:
                    trade[1] *= factor
                splits.append((day, factor))
                held = after
            continue

        if subtitle in BUY_SUBTITLES or subtitle in ("Aktiensplit", "Bonusaktien"):
            direction = 1
        elif subtitle in SELL_SUBTITLES:
            direction = -1
        else:
            continue
        if not shares and is_bond:
            # A bond is counted by its nominal value: 970 € at 97 % are 1,000.
            shares = amount / ((price_on(day) if price_on else None) or 1.0)
        if shares:
            trades.append([day, direction * shares, amount])
            held = max(0.0, held + direction * shares)
        elif amount:
            unknown.append([day, direction, amount])
    return {"trades": trades, "unknown": unknown, "splits": splits, "ends": ends}


def fill_missing_shares(ledger: Dict[str, List], quantity: float, price_on) -> List:
    """All trades of a ledger, with the missing share counts worked out.

    Each one is its amount divided by the price of that day. What is held
    today says how many shares are missing in total, so the estimates are
    fitted to that. Before, the gap was spread over the whole past, and shares
    bought yesterday counted from the first day.
    """
    known, unknown = ledger["trades"], ledger["unknown"]
    if not unknown:
        return list(known)
    missing = quantity - sum(trade[1] for trade in known)
    guesses = []
    for day, direction, amount in unknown:
        price = price_on(day)
        guesses.append(direction * amount / price if price else None)
    if any(guess is None for guess in guesses):
        # No price at all: split what is missing by the amounts paid.
        if len({direction for _, direction, _ in unknown}) > 1 or missing * unknown[0][1] <= 0:
            return list(known)
        total = sum(amount for _, _, amount in unknown)
        guesses = [missing * amount / total for _, _, amount in unknown]
    elif len({direction for _, direction, _ in unknown}) == 1 and sum(guesses) * missing > 0:
        fit = missing / sum(guesses)
        # Far apart means something else is missing too, a transfer perhaps.
        if 0.5 <= fit <= 2:
            guesses = [guess * fit for guess in guesses]
    filled = [[day, guess, amount] for (day, _, amount), guess in zip(unknown, guesses)]
    return sorted(known + filled, key=lambda trade: trade[0])


def get_prices_for_dates(isin: str, name: str, dates: List[datetime],
                         cache_only: bool = False) -> Dict[str, float]:
    """Closes in euro for *dates*, as far as anybody has them.

    What is held already counts first. That includes the closes the sync got
    from Trade Republic (see store_trade_republic_closes). Only for days these
    do not cover Yahoo Finance is asked, and CoinGecko for coins Yahoo does
    not have. Foreign prices are converted with the exchange rate of each day.

    ``cache_only`` returns whatever is already on disk and fetches nothing.
    This is what a plain sync uses: downloading a full daily price series per
    security is the slowest thing the sync does, and it is the part the user
    can ask for separately once the portfolio itself is on screen.
    """
    if not dates:
        return {}

    date_strs = sorted({d.strftime("%Y-%m-%d") for d in dates})
    held = _load_json_cache(PRICE_CACHE_FILE).get(isin, {})
    source = price_source(isin) or {}
    from_tr = source.get("source") == "traderepublic"
    result = {d: held[d] for d in date_strs if d in held}
    missing = [d for d in date_strs if d not in held]
    if from_tr:
        # After its last close a security was delisted, nobody has more. The
        # days before the first close and longer gaps are asked for elsewhere,
        # but not in every sync.
        asked = _days_ago(source.get("others_asked")) < 30
        last = max(held, default="")
        missing = [d for d in missing if d > source["until"] or (d < last and not asked)]
    if not missing or cache_only:
        return result

    log.info(f"  Fetching {len(missing)} missing prices ({len(result)} cached)...")
    # A few weeks more on both sides show whether the new prices fit the held.
    start = datetime.strptime(missing[0], "%Y-%m-%d") - timedelta(days=40)
    end = datetime.strptime(missing[-1], "%Y-%m-%d") + timedelta(days=40)
    if from_tr:
        end = datetime.now() + timedelta(days=1)
    found, answered = _closes_from_the_web(isin, held, from_tr, start, end)

    if found is None:
        if answered and from_tr and missing[0] < source["until"]:
            _save_price_source(isin, **{**source, "others_asked": datetime.now().strftime("%Y-%m-%d")})
        elif answered and not held:
            _save_price_source(isin, source="none", symbol="", currency="")
        return result

    closes, origin = found
    if not from_tr and price_sources.fits(closes, held) is False:
        # A split since the last download changes every earlier close. What is
        # stored is on the old basis then, so all of it is fetched again.
        log.info(f"  Stored prices of {anon(name)} are from before a split, fetching again")
        with _cache_lock:
            cache = _load_json_cache(PRICE_CACHE_FILE)
            cache.pop(isin, None)
            _save_json_cache(PRICE_CACHE_FILE, cache)
        return get_prices_for_dates(isin, name, dates)

    today = datetime.now().strftime("%Y-%m-%d")
    new = {}
    for date_str in missing:
        day = pd.Timestamp(date_str)
        at = closes.index.searchsorted(day, side="right") - 1
        if at >= 0 and day - closes.index[at] <= MAX_PRICE_AGE:
            result[date_str] = float(closes.iloc[at])
            # Today has no close yet, so it is not kept as one.
            if date_str < today:
                new[date_str] = result[date_str]
    if from_tr:
        entry = dict(source)
        if missing[0] < source["until"]:
            entry["others_asked"] = today
        if new:
            entry["others"] = origin
        _save_price_source(isin, **entry)
    else:
        _save_price_source(isin, **origin)
    if new:
        with _cache_lock:
            cache = _load_json_cache(PRICE_CACHE_FILE)
            cache[isin] = {**cache.get(isin, {}), **new}
            _save_json_cache(PRICE_CACHE_FILE, cache)
    return result


def _closes_from_the_web(isin: str, held: Dict[str, float], held_is_right: bool, start, end):
    """((closes in euro, where from), True) for the first source that fits.

    (None, True) when everybody answered and nobody has prices, (None, False)
    when somebody did not answer, so that it is worth asking again.
    """
    symbols = _load_json_cache(ISIN_SYMBOL_CACHE_FILE)
    known = symbols.get(isin) or {}
    answered = True
    best = None

    def fitting(closes):
        """None: not usable, otherwise the closes."""
        if closes is None or not len(closes):
            return None
        fit = price_sources.fits(closes, held)
        if fit is False and held_is_right:
            return None
        if fit is not True and price_sources.needs_proof(isin):
            return None
        return closes

    def candidates():
        first = [s for s in (KNOWN_ISIN_MAPPINGS.get(isin), known.get("symbol")) if s]
        yield from dict.fromkeys(first)
        if not first and "symbol" in known and _days_ago(known.get("asked")) < SEARCH_AGAIN_DAYS:
            return
        for symbol in price_sources.yahoo_candidates(isin):
            if symbol not in first:
                yield symbol

    try:
        for symbol in candidates():
            try:
                raw, currency = price_sources.yahoo_closes(symbol, start, end)
                closes = None if raw is None else fx_rates.to_eur(raw, currency)
            except Exception as exc:
                log.warning("Yahoo failed for %s: %s", anon(symbol), type(exc).__name__)
                answered = False
                continue
            if raw is not None and closes is None:
                log.warning(f"No {currency} exchange rates for {anon(symbol)}, prices left out")
                answered = False
                continue
            closes = fitting(closes)
            if closes is None:
                continue
            if best is None or closes.index[0] < best[0].index[0] - timedelta(days=30):
                best = closes, {"source": "yahoo", "symbol": symbol, "currency": currency}
            # Some listings are younger than the security. Look on then.
            if closes.index[0] <= pd.Timestamp(start) + timedelta(days=40):
                break
            if symbol in (KNOWN_ISIN_MAPPINGS.get(isin), known.get("symbol")):
                break
    except Exception:
        answered = False

    if best is None and price_sources.crypto_code(isin):
        closes, coin = price_sources.coingecko_closes(isin, pd.Timestamp(start))
        # The coin is known by its full name here, so it needs no proof.
        if closes is not None and not (
                held_is_right and price_sources.fits(closes, held) is False):
            return (closes, {"source": "coingecko", "symbol": coin, "currency": "EUR"}), True
        if coin:
            answered = False        # out of reach or limited, not "no prices"

    found = best[1]["symbol"] if best else None
    if found != known.get("symbol") if found else answered and not known.get("symbol"):
        with _cache_lock:
            symbols = _load_json_cache(ISIN_SYMBOL_CACHE_FILE)
            symbols[isin] = {"symbol": found, "asked": datetime.now().strftime("%Y-%m-%d")}
            _save_json_cache(ISIN_SYMBOL_CACHE_FILE, symbols)
    return best, answered


# ============================================================================
# TRANSACTION-BASED PRICES (Alternative to Yahoo/CoinGecko)
# ============================================================================

def get_prices_from_transactions(transactions: List[Dict], positions: List[Dict] = None) -> Dict[str, Dict[str, float]]:
    """
    Extract actual execution prices from TR transactions.
    
    This is the SIMPLEST and most ACCURATE way to get prices:
    - Price = amount / shares (actual execution price in EUR)
    - Works for ALL instruments (crypto, bonds, small caps, everything)
    - No external API calls needed
    - Already in EUR
    
    For BONDS: The "quantity" in TR is the nominal value in EUR, so price = 1.0
    
    Args:
        transactions: List of TR transactions
        positions: Optional list of current positions (used to set up name→ISIN mappings)
    
    Returns:
        Dict[isin, Dict[date_str, price_eur]]
    """
    # Set up name→ISIN mappings if positions provided
    if positions:
        set_isin_mappings(positions)
    
    # Build position lookup to identify bonds
    pos_lookup = {p.get('isin', ''): p for p in (positions or [])}
    
    prices: Dict[str, Dict[str, float]] = {}
    
    BUY_SUBTITLES = {'Kauforder', 'Sparplan ausgeführt', 'Limit-Buy-Order', 'Bonusaktien', 'Tausch'}
    SELL_SUBTITLES = {'Verkaufsorder', 'Limit-Sell-Order', 'Stop-Sell-Order'}
    
    for txn in transactions:
        subtitle = txn.get("subtitle", "")
        if subtitle not in BUY_SUBTITLES and subtitle not in SELL_SUBTITLES:
            continue
        
        # The security that was traded
        isin = booking_isin(txn)
        if not isin:
            continue
        
        # Get amount and shares
        amount = abs(float(txn.get("amount", 0) or 0))
        shares = float(txn.get("shares", 0) or 0)
        
        # Check if this is a bond
        is_bond = is_bond_booking(txn) or pos_lookup.get(isin, {}).get('instrumentType') == 'bond'
        
        if is_bond:
            # For bonds: quantity = nominal value in EUR, so price = 1.0
            price = 1.0
        elif shares <= 0 or amount <= 0:
            continue
        else:
            # Calculate price per share
            price = amount / shares
        
        # Get date
        timestamp = txn.get("timestamp", "")
        if not timestamp:
            continue
        try:
            date = datetime.fromisoformat(timestamp.replace("+0000", "+00:00")).replace(tzinfo=None)
            date_str = date.strftime("%Y-%m-%d")
        except:
            continue
        
        # Store price (if multiple transactions on same day, average them)
        if isin not in prices:
            prices[isin] = {}
        
        if date_str in prices[isin]:
            # Average with existing price for that day
            prices[isin][date_str] = (prices[isin][date_str] + price) / 2
        else:
            prices[isin][date_str] = price
    
    log.info(f"Extracted transaction prices for {len(prices)} instruments")
    return prices


def interpolate_prices(
    known_prices: Dict[str, float], 
    target_dates: List[str]
) -> Dict[str, float]:
    """
    Fill in missing dates using last-known-price (forward fill).
    
    Args:
        known_prices: {date_str: price} from transactions
        target_dates: List of date strings we need prices for
        
    Returns:
        {date_str: price} for all target_dates where we have data
    """
    if not known_prices:
        return {}
    
    result = {}
    sorted_known = sorted(known_prices.keys())
    first_known = sorted_known[0]
    
    last_price = None
    for date_str in sorted(target_dates):
        # Only start returning prices from first transaction onwards
        if date_str < first_known:
            continue
        
        # If we have an exact match, use it
        if date_str in known_prices:
            last_price = known_prices[date_str]
            result[date_str] = last_price
        elif last_price is not None:
            # Forward fill with last known price
            result[date_str] = last_price
    
    return result


def build_portfolio_history_from_transactions(
    transactions: List[Dict],
    positions: List[Dict],
    progress_callback=None,
    return_position_histories: bool = False
) -> List[Dict]:
    """
    Build portfolio history using ONLY TR transaction data.
    
    This is the PRIMARY approach - simplest and most robust:
    1. Extract execution prices from all buy/sell transactions
    2. Track holdings and invested amounts at each date
    3. Calculate value = sum(holdings × last_known_price)
    
    Advantages:
    - 100% accuracy for transaction prices (exact execution price in EUR)
    - Works for ALL instruments (crypto, bonds, small caps, everything)
    - No external API dependencies
    - Already in EUR - no currency conversion needed
    
    Args:
        transactions: List of transaction dicts from TR
        positions: List of current position dicts (for metadata)
        progress_callback: Optional callback(step, total, message)
        return_position_histories: If True, return (history, position_histories) tuple
        
    Returns:
        List of {date, invested, value} dicts
        OR if return_position_histories: Tuple of (history_list, position_histories_dict)
    """
    log.info("Building portfolio history from TR transaction prices (PRIMARY method)...")
    
    if progress_callback:
        progress_callback(0, 100, "Extracting transaction prices...")
    
    # Step 1: Extract all prices from transactions
    isin_prices = get_prices_from_transactions(transactions)
    
    if progress_callback:
        progress_callback(10, 100, "Building holdings timeline...")
    
    # Step 2: Build holdings timeline
    BUY_SUBTITLES = {'Kauforder', 'Sparplan ausgeführt', 'Limit-Buy-Order', 'Bonusaktien', 'Tausch'}
    SELL_SUBTITLES = {'Verkaufsorder', 'Limit-Sell-Order', 'Stop-Sell-Order'}
    
    # Track: {isin: [(date, shares_change, cost_change)]}
    holdings_changes: Dict[str, List[Tuple[datetime, float, float]]] = {}
    all_dates = set()
    
    for txn in transactions:
        subtitle = txn.get("subtitle", "")
        icon = txn.get("icon", "")
        timestamp = txn.get("timestamp", "")
        shares = float(txn.get("shares", 0) or 0)
        amount = abs(float(txn.get("amount", 0) or 0))
        
        if not timestamp or shares <= 0:
            continue
        
        isin = txn.get("instrumentIsin") or extract_isin_from_icon(icon)
        if not isin:
            continue
        
        try:
            date = datetime.fromisoformat(timestamp.replace("+0000", "+00:00")).replace(tzinfo=None)
        except:
            continue
        
        if subtitle in BUY_SUBTITLES:
            holdings_changes.setdefault(isin, []).append((date, shares, amount))
            all_dates.add(date.date())
        elif subtitle in SELL_SUBTITLES:
            holdings_changes.setdefault(isin, []).append((date, -shares, -amount))
            all_dates.add(date.date())
    
    if not holdings_changes:
        log.warning("No holdings changes found")
        return ([], {}) if return_position_histories else []
    
    # Step 3: Generate history dates (weekly + transaction dates + today)
    start_date = min(all_dates)
    end_date = datetime.now().date()
    
    history_dates = set()
    # Add weekly dates for smoother charts
    current = start_date
    while current <= end_date:
        history_dates.add(current)
        current += timedelta(days=7)
    # Add all transaction dates
    history_dates.update(all_dates)
    # Add today plus a daily tail so short trailing windows are real
    history_dates.update(recent_daily_dates(end_date))
    
    sorted_dates = sorted(history_dates)
    date_strs = [d.strftime("%Y-%m-%d") for d in sorted_dates]
    
    if progress_callback:
        progress_callback(30, 100, "Interpolating prices...")
    
    # Step 4: Interpolate prices for all dates
    interpolated_prices: Dict[str, Dict[str, float]] = {}
    for isin, known_prices in isin_prices.items():
        interpolated_prices[isin] = interpolate_prices(known_prices, date_strs)
    
    if progress_callback:
        progress_callback(50, 100, "Calculating portfolio values...")
    
    # Step 5: Calculate holdings, invested, and value at each date
    history = []
    isin_to_name = {p.get("isin", ""): p.get("name", "") for p in positions}
    pos_lookup = {p.get("isin", ""): p for p in positions}
    
    # Track per-position value histories for filtering
    position_value_histories: Dict[str, List[Dict]] = {isin: [] for isin in holdings_changes.keys()}
    
    for i, date in enumerate(sorted_dates):
        date_str = date.strftime("%Y-%m-%d")
        
        total_value = 0.0
        total_invested = 0.0
        
        for isin, changes in holdings_changes.items():
            # Calculate holdings and invested at this date
            holdings = 0.0
            invested = 0.0
            for change_date, shares_change, cost_change in changes:
                if change_date.date() <= date:
                    holdings += shares_change
                    invested += cost_change
            
            # Get price for this date
            price = interpolated_prices.get(isin, {}).get(date_str)
            
            if holdings > 0 and invested > 0:
                total_invested += invested
                
                if price and price > 0:
                    value = holdings * price
                    total_value += value
                    
                    # Track position history
                    position_value_histories[isin].append({
                        'date': date_str,
                        'value': value,
                        'holdings': holdings,
                        'price': price
                    })
                else:
                    # No price - use invested as fallback
                    total_value += invested
                    position_value_histories[isin].append({
                        'date': date_str,
                        'value': invested,
                        'holdings': holdings,
                        'price': invested / holdings if holdings > 0 else 0
                    })
        
        if total_invested > 0:
            history.append({
                "date": date_str,
                "invested": round(total_invested, 2),
                "value": round(total_value, 2)
            })
        
        if progress_callback and i % 50 == 0:
            pct = 50 + int(50 * i / len(sorted_dates))
            progress_callback(pct, 100, f"Processing {date_str}...")
    
    if progress_callback:
        progress_callback(100, 100, "Complete!")
    
    log.info(f"Built transaction-based history: {len(history)} data points")
    if history:
        log.info(f"  First data point: {history[0]['date']}")
        log.info(f"  Last data point:  {history[-1]['date']}")
    
    if return_position_histories:
        # Build position histories in expected format
        position_histories = {}
        for isin, value_history in position_value_histories.items():
            if not value_history:
                continue
            
            pos = pos_lookup.get(isin, {})
            
            # Get current holdings from last entry
            current_holdings = value_history[-1]['holdings'] if value_history else 0
            
            position_histories[isin] = {
                'name': pos.get('name', isin),
                'instrumentType': pos.get('instrumentType', 'unknown'),
                'quantity': current_holdings,
                'history': [{'date': h['date'], 'price': h['price']} for h in value_history],
                'valueHistory': value_history  # Full value history for calculations
            }
        
        log.info(f"Built position histories for {len(position_histories)} instruments")
        return history, position_histories
    
    return history


def build_portfolio_history(
    transactions: List[Dict],
    positions: List[Dict],
    current_total: float,
    cash: float = 0,
    progress_callback=None,
    return_position_histories: bool = False
) -> List[Dict]:
    """
    Build accurate portfolio value history using transaction data and market prices.
    
    This calculates actual portfolio value at each point by:
    1. Tracking when each position was bought/sold and at what quantity
    2. Getting historical prices for each holding at each date
    3. Calculating portfolio value = sum(holdings * prices) at each date
    
    Args:
        transactions: List of transaction dicts from TR
        positions: List of current position dicts
        current_total: Current total portfolio value
        cash: Current cash balance
        progress_callback: Optional callback(step, total, message) for progress updates
        return_position_histories: If True, also return per-position price histories
        
    Returns:
        List of {date, invested, value} dicts
        OR if return_position_histories is True:
        Tuple of (history_list, position_histories_dict)
    """
    log.info("Building portfolio value history from transactions and market prices...")
    
    if progress_callback:
        progress_callback(0, 100, "Analyzing transactions...")
    
    # Buy/sell transaction subtitles (German)
    BUY_SUBTITLES = {'Kauforder', 'Sparplan ausgeführt', 'Limit-Buy-Order', 'Bonusaktien', 'Tausch'}
    SELL_SUBTITLES = {'Verkaufsorder', 'Limit-Sell-Order', 'Stop-Sell-Order'}
    
    # Build position name lookup
    isin_to_name = {p.get("isin", ""): p.get("name", "") for p in positions}
    
    # Track holdings changes: {isin: [(date, quantity_change, cost_basis_change)]}
    holdings_changes: Dict[str, List[Tuple[datetime, float, float]]] = {}
    
    for txn in transactions:
        subtitle = txn.get("subtitle", "")
        icon = txn.get("icon", "")
        amount = txn.get("amount", 0)
        timestamp = txn.get("timestamp", "")
        
        if not timestamp:
            continue
        
        try:
            date = datetime.fromisoformat(timestamp.replace("+0000", "+00:00")).replace(tzinfo=None)
        except:
            continue
        
        isin = txn.get("instrumentIsin") or extract_isin_from_icon(icon)
        if not isin:
            continue
        
        # We need quantity info which isn't in timeline - estimate from amount and avg buy
        # For now, track by cost basis (amount spent)
        if subtitle in BUY_SUBTITLES:
            cost = abs(float(amount)) if amount else 0
            holdings_changes.setdefault(isin, []).append((date, cost, True))
        elif subtitle in SELL_SUBTITLES:
            cost = abs(float(amount)) if amount else 0
            holdings_changes.setdefault(isin, []).append((date, cost, False))
    
    if not holdings_changes:
        log.warning("No holdings changes found in transactions")
        return []
    
    # Get all unique transaction dates
    all_dates = set()
    for changes in holdings_changes.values():
        for date, _, _ in changes:
            all_dates.add(date.date())
    
    if not all_dates:
        return []
    
    # Generate a reasonable set of dates for history (monthly + all transaction dates)
    start_date = min(all_dates)
    end_date = datetime.now().date()
    
    # Monthly dates
    history_dates = set()
    current = start_date.replace(day=1)
    while current <= end_date:
        history_dates.add(current)
        # Move to next month
        if current.month == 12:
            current = current.replace(year=current.year + 1, month=1)
        else:
            current = current.replace(month=current.month + 1)
    
    # Add all transaction dates
    history_dates.update(all_dates)
    # Add today plus a daily tail so short trailing windows are real
    history_dates.update(recent_daily_dates(end_date))
    
    sorted_dates = sorted(history_dates)
    
    if progress_callback:
        progress_callback(10, 100, f"Processing {len(holdings_changes)} instruments...")
    
    # For each ISIN, get prices at all history dates
    isin_prices: Dict[str, Dict[str, float]] = {}
    isins = list(holdings_changes.keys())
    
    for idx, isin in enumerate(isins):
        name = isin_to_name.get(isin, isin)
        
        if progress_callback:
            pct = 10 + int(60 * (idx + 1) / len(isins))
            progress_callback(pct, 100, f"Fetching prices for {name[:30]}...")
        
        # Get prices for all dates we need
        dates_as_dt = [datetime.combine(d, datetime.min.time()) for d in sorted_dates]
        prices = get_prices_for_dates(isin, name, dates_as_dt)
        isin_prices[isin] = prices
        
        if prices:
            log.info(f"Got {len(prices)} prices for {anon(isin)}")
        else:
            log.warning(f"No prices found for {anon(isin)}")
    
    if progress_callback:
        progress_callback(70, 100, "Calculating portfolio values...")
    
    # Build cumulative holdings at each date
    # holdings[isin] = cumulative invested amount at each date
    holdings_at_date: Dict[str, Dict[str, float]] = {isin: {} for isin in holdings_changes}
    
    for isin, changes in holdings_changes.items():
        sorted_changes = sorted(changes, key=lambda x: x[0])
        cumulative = 0.0
        
        for date, amount, is_buy in sorted_changes:
            if is_buy:
                cumulative += amount
            else:
                cumulative = max(0, cumulative - amount)
            holdings_at_date[isin][date.strftime("%Y-%m-%d")] = cumulative
    
    # Now calculate portfolio value at each history date
    # We use RELATIVE price movement to avoid currency issues
    # value_at_date = invested × (price_at_date / first_price_after_purchase)
    history = []
    
    # For each ISIN, find the first price after each purchase to use as baseline
    # This gives us relative performance in the original purchase currency
    
    for date in sorted_dates:
        date_str = date.strftime("%Y-%m-%d")
        total_invested = 0.0
        total_value = 0.0
        
        for isin in holdings_changes.keys():
            # Get cumulative invested at this date (use last known value before date)
            invested = 0.0
            last_change_date = None
            for d in sorted([d for d in holdings_at_date[isin].keys() if d <= date_str]):
                invested = holdings_at_date[isin][d]
                last_change_date = d
            
            if invested <= 0:
                continue
            
            total_invested += invested
            
            # Get prices for this ISIN
            prices = isin_prices.get(isin, {})
            price_at_date = prices.get(date_str)
            
            if price_at_date and last_change_date:
                # Find baseline price (first available price on or after last change)
                baseline_price = None
                for check_date in sorted(prices.keys()):
                    if check_date >= last_change_date:
                        baseline_price = prices[check_date]
                        break
                
                if baseline_price and baseline_price > 0:
                    # Calculate value using relative price movement
                    # This works regardless of currency because it's a ratio
                    growth_factor = price_at_date / baseline_price
                    value_at_date = invested * growth_factor
                    total_value += value_at_date
                else:
                    total_value += invested
            else:
                # No price data - use invested as fallback
                total_value += invested
        
        if total_invested > 0:
            history.append({
                "date": date_str,
                "invested": round(total_invested, 2),
                "value": round(total_value, 2)
            })
    
    if progress_callback:
        progress_callback(100, 100, f"Done! Generated {len(history)} data points.")
    
    log.info(f"Built portfolio history with {len(history)} data points")
    
    if return_position_histories:
        # Build per-position histories for asset class filtering
        # Format: {isin: {history: [{date, price}], quantity, instrumentType, name}}
        position_histories = {}
        
        # Build position lookup for metadata
        pos_lookup = {p.get('isin', ''): p for p in positions}
        
        for isin in holdings_changes.keys():
            pos = pos_lookup.get(isin, {})
            prices = isin_prices.get(isin, {})
            
            # Build price history list
            price_history = []
            for date_str in sorted(prices.keys()):
                price = prices.get(date_str)
                if price and price > 0:
                    price_history.append({
                        'date': date_str,
                        'price': price,
                    })
            
            if price_history:
                position_histories[isin] = {
                    'history': price_history,
                    'quantity': pos.get('quantity', 0),
                    'instrumentType': pos.get('instrumentType', ''),
                    'name': pos.get('name', isin),
                }
                log.info(f"Built position history for {pos.get('name', isin)}: {len(price_history)} points")
        
        return history, position_histories
    
    return history
