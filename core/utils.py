import numpy as np
from datetime import datetime
import pandas as pd
import re

_scipy_find_peaks = None


# ── Locale-aware number / currency formatting ────────────────────────────
# One entry per interface language, after the number formats Unicode publishes
# for Germany, the US, Spain, France, Italy, the Netherlands, Poland and
# Portugal (CLDR, the same source browsers use):
#   decimal, group   the two separators
#   min_group        digits before the decimal mark from which on they are
#                    grouped (Spanish writes 1234,56 but 12.345,67)
#   before, after    what stands around an amount, "¤" being the currency sign
#   percent          what follows a percentage
#   date             numeric date for strftime, date_picker the same for Dash
#   months           short month names, where %b must not stay English
_NB = "\u00a0"    # no-break space
_NNB = "\u202f"   # narrow no-break space, groups digits in French



def _locale(decimal, group, min_group, before, after, percent, date, date_picker, months=None):
    return {"decimal": decimal, "group": group, "min_group": min_group, "before": before,
            "after": after, "percent": percent, "date": date, "date_picker": date_picker,
            "months": months.split() if months else None}


_LOCALES = {
    "de": _locale(",", ".", 4, "", " ¤", " %", "%d.%m.%Y", "DD.MM.YYYY",
                  "Jan Feb Mär Apr Mai Jun Jul Aug Sep Okt Nov Dez"),
    "en": _locale(".", ",", 4, "¤", "", "%", "%Y-%m-%d", "DD/MM/YYYY"),
    "es": _locale(",", ".", 5, "", _NB + "¤", _NB + "%", "%d/%m/%Y", "DD/MM/YYYY",
                  "ene feb mar abr may jun jul ago sept oct nov dic"),
    "fr": _locale(",", _NNB, 4, "", _NB + "¤", _NB + "%", "%d/%m/%Y", "DD/MM/YYYY",
                  "janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc."),
    "it": _locale(",", ".", 5, "", _NB + "¤", "%", "%d/%m/%Y", "DD/MM/YYYY",
                  "gen feb mar apr mag giu lug ago set ott nov dic"),
    "nl": _locale(",", ".", 4, "¤" + _NB, "", "%", "%d-%m-%Y", "DD-MM-YYYY",
                  "jan feb mrt apr mei jun jul aug sep okt nov dec"),
    "pl": _locale(",", _NB, 5, "", _NB + "¤", "%", "%d.%m.%Y", "DD.MM.YYYY",
                  "sty lut mar kwi maj cze lip sie wrz paź lis gru"),
    "pt": _locale(",", _NB, 5, "", _NB + "¤", "%", "%d/%m/%Y", "DD/MM/YYYY",
                  "jan. fev. mar. abr. mai. jun. jul. ago. set. out. nov. dez."),
}


def _loc(lang):
    return _LOCALES.get(lang, _LOCALES["en"])


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def fmt_num(value, lang="de", decimals=2):
    """Format a bare number with locale separators (no currency symbol)."""
    num = _to_float(value)
    if num is None:
        return str(value)
    loc = _loc(lang)
    s = f"{num:,.{decimals}f}"  # always US-style first: 1,234.56
    whole, _, fraction = s.partition(".")
    grouped = sum(ch.isdigit() for ch in whole) >= loc["min_group"]
    whole = whole.replace(",", loc["group"] if grouped else "")
    return whole + (loc["decimal"] + fraction if fraction else "")


def money_affixes(lang="de", symbol="€"):
    """What stands before and after an amount: ("", " €") or ("€", "")."""
    loc = _loc(lang)
    return loc["before"].replace("¤", symbol), loc["after"].replace("¤", symbol)


def fmt_eur(value, lang="de", decimals=2, signed=False, symbol="€"):
    """Format an amount. de: '1.234,56 €'  en: '€1,234.56'  nl: '€ 1.234,56'."""
    num = _to_float(value)
    if num is None:
        return str(value)
    sign = "-" if num < 0 else "+" if signed else ""
    before, after = money_affixes(lang, symbol)
    body = fmt_num(abs(num), lang, decimals)
    if before.endswith(_NB):  # "€ -5,00": a spaced sign keeps the minus at the number
        return f"{before}{sign}{body}{after}"
    return f"{sign}{before}{body}{after}"


def pct_suffix(lang="de"):
    """What follows a percentage: " %" or "%"."""
    return _loc(lang)["percent"]


def fmt_pct(value, lang="de", decimals=2, signed=False):
    """Format a percentage. de: '12,34 %'  en: '12.34%'."""
    num = _to_float(value)
    if num is None:
        return str(value)
    sign = "+" if signed and num >= 0 else ""
    return f"{sign}{fmt_num(num, lang, decimals)}{pct_suffix(lang)}"


def fmt_date(value, lang="de", pattern=None):
    """strftime with the short month names of the language.

    Without a pattern the date is numeric: 31.12.2026, 31/12/2026, 31-12-2026.
    """
    loc = _loc(lang)
    pattern = pattern or loc["date"]
    if loc["months"]:
        pattern = pattern.replace("%b", loc["months"][value.month - 1])
    return value.strftime(pattern)


def date_picker_format(lang="de"):
    """display_format for a Dash date picker."""
    return _loc(lang)["date_picker"]


def first_day_of_week(lang="de"):
    """First column of a Dash calendar, 0 is Sunday: Monday except in the US and Portugal."""
    return 0 if lang in ("en", "pt") else 1


def plotly_money(lang="de", symbol="€", spec=",.0f"):
    """An amount on the y axis as a Plotly hovertemplate."""
    before, after = money_affixes(lang, symbol)
    return f"{before}%{{y:{spec}}}{after}"


def graph_config(lang="de", **config):
    """dcc.Graph config with the dates of the language on axes and in tooltips.

    English is what Plotly writes by itself.
    """
    if lang in _LOCALES and lang != "en":
        config["locale"] = lang
        config["locales"] = {lang: {"format": {
            "shortMonths": _loc(lang)["months"],
            "month": "%b %Y",
            "dayMonth": day_and_month(lang, "%-d"),
            "dayMonthYear": day_and_month(lang, "%-d") + " %Y",
        }}}
    return config


def day_and_month(lang="de", day="%d"):
    """Date pattern for day and short month: 04. Jan in German, 04 Jan elsewhere."""
    return day + (". %b" if lang == "de" else " %b")


def plotly_separate_thousands(lang="de"):
    """Axis setting: group four digits too, or leave 1234 as the language does."""
    return _loc(lang)["min_group"] == 4


def plotly_separators(lang="de"):
    """Plotly layout.separators string: '<decimal><thousands>'.

    Plotly groups from four digits on in its tooltips. For languages that start
    at five, assets/chart_numbers.js takes the separator out again.
    """
    loc = _loc(lang)
    return loc["decimal"] + loc["group"]


def table_eur_format(lang="de"):
    """Column format for a DataTable that reads like fmt_eur.

    The browser formats the cells, so the table data stays numeric.
    """
    decimal, group = plotly_separators(lang)
    return {"locale": {"decimal": decimal, "group": group, "symbol": list(money_affixes(lang))},
            "nully": "", "prefix": None, "specifier": "$,.2f"}


def _find_peaks(*args, **kwargs):
    global _scipy_find_peaks
    if _scipy_find_peaks is None:
        from scipy.signal import find_peaks as _scipy_find_peaks
    return _scipy_find_peaks(*args, **kwargs)

# Assuming the halving dates are known
halving_dates = [
    datetime(2012, 11, 28),
    datetime(2016, 7, 9),
    datetime(2020, 5, 11),
    datetime(2024, 4, 20),
]

def days_since_last_halving(date):
    for i in range(len(halving_dates) - 1, -1, -1):
        if date >= halving_dates[i]:
            return (date - halving_dates[i]).days
    return None

def rolling_power_law_price(btc_data, Ofst=0, first_row=0):  # '7D' for weekly
        # Initialize a series to store predicted prices
    predicted_prices = pd.Series(index=btc_data.index, dtype=float)
    
    # Every day needs its own fit, so days before first_row can be skipped.
    for i in range(max(2, first_row + 1), len(btc_data) + 1):  # Ensuring at least two data points for regression
        # Current subset of data
        current_data = btc_data.iloc[:i]
        
        # Assuming days as a simple range (adjust if using actual dates or different measures)
        days = np.arange(1, len(current_data) + 1) - Ofst
        prices = current_data['price'].values
        
        # Log-transform for linear regression in log-log space
        log_days = np.log(days[days > 0])  # Ensure days are positive after offset adjustment
        log_prices = np.log(prices[-len(log_days):])  # Match the length after days filtering

        if len(log_days) > 1:  # Need at least two points to fit
            # Linear regression in log-log space to find slope (m) and intercept (log_b)
            slope, intercept = np.polyfit(log_days, log_prices, 1)
            
            # Calculate b and m for the power law equation: y = b * x^m
            m = slope
            b = np.exp(intercept)
            
            # Predict the next value
            next_day_log = np.log(len(current_data) + 1 - Ofst)
            predicted_log_price = intercept + slope * next_day_log
            predicted_price = np.exp(predicted_log_price)
            predicted_prices.iloc[i-1] = predicted_price
        else:
            predicted_prices.iloc[i-1] = np.nan
    
    return predicted_prices

def rolling_power_law_price_windowed(data, window_size=365, first_row=0):
    # Initialize a series to store predicted prices
    predicted_prices = pd.Series(index=data.index, dtype=float)
    
    for i in range(max(window_size - 1, first_row), len(data)):  # Adjust start index based on window size
        # Slice data for the current window
        window_data = data.iloc[i-window_size+1:i+1]
        prices = window_data['price'].replace(0, np.nan).ffill()
        
        if len(prices) < 2:
            continue
        
        days = np.arange(1, len(prices) + 1)
        log_days = np.log(days)
        log_prices = np.log(prices)
        
        try:
            # Fit the log-transformed data
            slope, intercept = np.polyfit(log_days, log_prices, 1)
            # Convert back to get the price prediction for the last day in the window
            predicted_price = np.exp(intercept + slope * log_days[-1])
            predicted_prices.iloc[i] = predicted_price
        except np.linalg.LinAlgError:
            predicted_prices.iloc[i] = np.nan
    
    return predicted_prices

def extract_columns_from_expression(rules):
    # This function uses regular expressions to find all instances of text within parentheses and single quotes
    pattern = re.compile(r"\('([^']+)'")  # Looks for "('...'"
    column_names = set()
    for rule in (r for r in rules if r): 
        matches = pattern.findall(rule)
        for match in matches:
            column_names.add(match)
    return column_names

def find_support(data, window=20):
    """
    Identify simple support levels based on price troughs.
    
    :param data: Pandas Series of prices.
    :param window: Number of periods to consider for finding troughs.
    :return: Pandas Series containing support levels, with the last support value carried forward.
    """
    # Find troughs (support) in the data
    support_indices = _find_peaks(-data, distance=window)[0]
    support_levels = data.iloc[support_indices]
    
    # Create a new Series to hold support levels with forward fill
    support_series = pd.Series(data=np.nan, index=data.index)
    support_series.iloc[support_indices] = support_levels.values
    support_series.ffill(inplace=True)
    
    return support_series

def find_resistance(data, window=20):
    """
    Identify simple resistance levels based on price peaks.
    
    :param data: Pandas Series of prices.
    :param window: Number of periods to consider for finding peaks.
    :return: Pandas Series containing resistance levels, with the last resistance value carried forward.
    """
    # Find peaks (resistance) in the data
    resistance_indices = _find_peaks(data, distance=window)[0]
    resistance_levels = data.iloc[resistance_indices]
    
    # Create a new Series to hold resistance levels with forward fill
    resistance_series = pd.Series(data=np.nan, index=data.index)
    resistance_series.iloc[resistance_indices] = resistance_levels.values
    resistance_series.ffill(inplace=True)
    
    return resistance_series

def volume_spike_detection(volume_data, window=20, threshold=2):
    """
    Detect volume spikes and return a binary series indicating spikes.
    
    :param volume_data: Pandas Series of volume data.
    :param window: Rolling window size to calculate average volume.
    :param threshold: Multiplier to define what constitutes a spike (e.g., 2 times the average).
    :return: Pandas Series with 1 indicating a spike and 0 indicating no spike.
    """
    avg_volume = volume_data.rolling(window=window).mean()
    # Create a binary series where True (1) indicates a spike and False (0) indicates no spike
    spikes_series = (volume_data > (avg_volume * threshold)).astype(int)
    
    return spikes_series

def find_double_top(data, window=20, tolerance=0.05):
    """
    Very basic double top pattern detection.
    :param data: Pandas Series of prices.
    :param window: Number of periods to consider for identifying the pattern.
    :param tolerance: Tolerance for the price difference between the two peaks.
    :return: Indices where a double top might be forming.
    """
    potential_tops = _find_peaks(data, distance=window)[0]
    double_tops = []

    for i in range(len(potential_tops)-1):
        if abs(data[potential_tops[i]] - data[potential_tops[i+1]]) / data[potential_tops[i]] < tolerance:
            double_tops.append(potential_tops[i])

    return double_tops

def fibonacci_retracement(start, end):
    """
    Calculate Fibonacci retracement levels.
    :param start: Start price of the trend.
    :param end: End price of the trend.
    :return: Dictionary with key as Fibonacci level and value as price.
    """
    levels = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1]
    retracements = {level: end - (end - start) * level for level in levels}
    return retracements

def find_head_and_shoulders(data, window=20):
    """
    Basic detection of the Head and Shoulders pattern.
    :param data: Pandas Series of prices.
    :param window: Lookback period for finding peaks.
    :return: Indices where a Head and Shoulders pattern might be forming.
    """
    peaks_indices = _find_peaks(data, distance=window)[0]
    if len(peaks_indices) < 3:
        return []

    # This is a simplified logic and might need refinement
    potential_patterns = []
    for i in range(1, len(peaks_indices) - 1):
        left = peaks_indices[i - 1]
        head = peaks_indices[i]
        right = peaks_indices[i + 1]
        if data[left] < data[head] > data[right] and data[left] < data[right]:
            potential_patterns.append((left, head, right))

    return potential_patterns

def find_inverse_head_and_shoulders(data, window=20):
    """
    Basic detection of the Inverse Head and Shoulders pattern.
    :param data: Pandas Series of prices.
    :param window: Lookback period for finding troughs.
    :return: Indices where an Inverse Head and Shoulders pattern might be forming.
    """
    troughs_indices = _find_peaks(-data, distance=window)[0]
    if len(troughs_indices) < 3:
        return []

    # Simplified logic
    potential_patterns = []
    for i in range(1, len(troughs_indices) - 1):
        left = troughs_indices[i - 1]
        head = troughs_indices[i]
        right = troughs_indices[i + 1]
        if data[left] > data[head] < data[right] and data[left] > data[right]:
            potential_patterns.append((left, head, right))

    return potential_patterns

def find_triple_top(data, window=20, tolerance=0.05):
    """
    Basic detection of the Triple Top pattern.
    :param data: Pandas Series of prices.
    :param window: Lookback period for finding peaks.
    :param tolerance: Tolerance for the price difference between peaks.
    :return: Indices where a Triple Top pattern might be forming.
    """
    peaks_indices = _find_peaks(data, distance=window)[0]
    potential_patterns = []
    # This simplified logic checks for three peaks of similar height
    for i in range(2, len(peaks_indices)):
        if abs(data[peaks_indices[i]] - data[peaks_indices[i-1]]) / data[peaks_indices[i-1]] < tolerance \
                and abs(data[peaks_indices[i-1]] - data[peaks_indices[i-2]]) / data[peaks_indices[i-2]] < tolerance:
            potential_patterns.append((peaks_indices[i-2], peaks_indices[i-1], peaks_indices[i]))

    return potential_patterns

def find_triple_bottom(data, window=20, tolerance=0.05):
    """
    Basic detection of the Triple Bottom pattern.
    :param data: Pandas Series of prices.
    :param window: Lookback period for finding troughs.
    :param tolerance: Tolerance for the price difference between troughs.
    :return: Indices where a Triple Bottom pattern might be forming.
    """
    troughs_indices = _find_peaks(-data, distance=window)[0]
    potential_patterns = []
    # This simplified logic checks for three troughs of similar depth
    for i in range(2, len(troughs_indices)):
        if abs(data[troughs_indices[i]] - data[troughs_indices[i-1]]) / data[troughs_indices[i-1]] < tolerance \
                and abs(data[troughs_indices[i-1]] - data[troughs_indices[i-2]]) / data[troughs_indices[i-2]] < tolerance:
            potential_patterns.append((troughs_indices[i-2], troughs_indices[i-1], troughs_indices[i]))

    return potential_patterns

