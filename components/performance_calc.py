"""
Performance Calculation Module
Handles Time-Weighted Return (TWR), drawdown, and other performance metrics.

This module provides a clean, reusable API for performance calculations
that can be used across the application (TR sync, chart rendering, etc.)
"""

import pandas as pd
import numpy as np
from typing import Dict, List, Optional
import logging

log = logging.getLogger(__name__)


def calculate_twr_series(
    values: List[float],
    invested: List[float],
) -> List[float]:
    """Calculate Time-Weighted Return series.
    
    TWR chains period returns to exclude the effect of cash flows.
    Uses **start-of-day cash flow** assumption:
        period_return = end_value / (start_value + cash_flow) - 1
    Then chain: cumulative_twr = product(1 + period_return) - 1
    
    This assumes deposits/withdrawals happen at the START of the period,
    which is appropriate for daily portfolio data where the deposit and
    the end-of-day valuation happen on the same calendar day.
    
    Args:
        values: List of portfolio values at each date
        invested: List of invested (cost basis) amounts at each date
        
    Returns:
        List of TWR percentages (same length as inputs), starting at 0%
    """
    if len(values) < 2:
        return [0.0] * len(values)
    
    values = np.array(values, dtype=float)
    invested = np.array(invested, dtype=float)
    
    twr_cumulative = [0.0]  # Always start at 0%
    cumulative_factor = 1.0
    
    for i in range(1, len(values)):
        prev_value = values[i-1]
        curr_value = values[i]
        cash_flow = invested[i] - invested[i-1]  # Change in invested = cash flow
        
        # Skip periods with bad data (zero/negative prev_value)
        if prev_value <= 0 or not np.isfinite(prev_value):
            twr_cumulative.append((cumulative_factor - 1) * 100)
            continue
        
        # Start-of-day cash flow: denominator = prev_value + deposit
        denominator = prev_value + cash_flow
        
        # Guard: if denominator is non-positive, invested data is unreliable
        # (e.g. negative cost basis from TR API quirks, or withdrawal > portfolio).
        # Skip this period (assume 0% return).
        if denominator <= 0 or not np.isfinite(denominator):
            twr_cumulative.append((cumulative_factor - 1) * 100)
            continue
        
        period_return = (curr_value / denominator) - 1
        
        # Clamp to reasonable daily bounds (-50% to +100%)
        period_return = max(-0.50, min(period_return, 1.0))
        
        cumulative_factor *= (1 + period_return)
        twr_cumulative.append((cumulative_factor - 1) * 100)
    
    return twr_cumulative


def rebase_twr_series(twr_values) -> List[float]:
    """Rebase a TWR series to start from 0% at the first value.
    
    This is useful when you have a pre-calculated cumulative TWR series
    but want to show performance relative to a specific starting point
    (e.g., when filtering to show only last 1 year).
    
    Args:
        twr_values: List or Series of cumulative TWR percentages
        
    Returns:
        List of rebased TWR percentages starting at 0%
    """
    # Convert pandas Series to list if needed
    if hasattr(twr_values, 'tolist'):
        twr_values = twr_values.tolist()
    
    if not twr_values or len(twr_values) == 0:
        return []
    
    start_twr = twr_values[0]
    start_factor = 1 + start_twr / 100
    
    if start_factor <= 0:
        # Edge case: starting value implies -100% or worse
        return list(twr_values)
    
    # Rebase: convert from cumulative to relative from start of range
    # If start was at 50% cumulative, and current is 60%, relative is ~6.67%
    # Formula: ((1 + curr/100) / (1 + start/100) - 1) * 100
    return [((1 + t / 100) / start_factor - 1) * 100 for t in twr_values]


# The windows the page reports, in days back from the last value.
WINDOW_DAYS = {"1D": 1, "1W": 7, "1M": 30, "3M": 90, "1Y": 365, "2Y": 365 * 2,
               "3Y": 365 * 3, "5Y": 365 * 5, "10Y": 365 * 10}


def year_start_index(dates, year):
    """Position of the last value before ``year``, the base of a YTD return.

    1 January itself counts as such a value: markets are closed, so a daily
    series repeats the last close of December there. A series that starts
    later in the year uses its first value. None if there is no value at all.
    """
    if not len(dates):
        return None
    before = int((pd.to_datetime(pd.Series(list(dates))) <= pd.Timestamp(year, 1, 1)).sum())
    return max(0, before - 1)


def window_returns(history: List[Dict]) -> Dict[str, Dict]:
    """The portfolio's return over every window, the one source for the page.

    {"1M": {"start", "return", "change", "missing"}, ...}. ``return`` is time
    weighted in percent, ``change`` the gain in euro without money paid in or
    out. Both are None when ``missing`` says why:
      "short"   the history does not reach back that far
      "prices"  the value at the start, or on a day money moved, rests on old
                prices, so the result would be the gain of some other period
    """
    df = pd.DataFrame(history)
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)
    if "invested" not in df.columns:
        df["invested"] = df["value"]
    growth = 1 + np.array(calculate_twr_series(df["value"].tolist(), df["invested"].tolist())) / 100
    gain = (df["value"] - df["invested"]).to_numpy(dtype=float)
    if "stale" in df.columns:
        stale = df["stale"].eq(True).to_numpy()
    else:
        stale = np.zeros(len(df), dtype=bool)
    moved = df["invested"].diff().abs().gt(0.01).to_numpy()
    last = df["date"].iloc[-1]

    def window(start, reaches=True):
        row = {"start": df["date"].iloc[start], "return": None, "change": None, "missing": None}
        days = np.arange(start + 1, len(df))
        if not reaches:
            row["missing"] = "short"
        elif stale[start] or (moved[days] & stale[days - 1]).any():
            row["missing"] = "prices"
        elif growth[start] > 0:
            row["return"] = float((growth[-1] / growth[start] - 1) * 100)
            row["change"] = float(gain[-1] - gain[start])
        return row

    result = {}
    for name, days in WINDOW_DAYS.items():
        target = last - pd.Timedelta(days=days)
        start = max(0, int(df["date"].searchsorted(target, side="right")) - 1)
        result[name] = window(start, target >= df["date"].iloc[0] - pd.Timedelta(days=3))
    result["YTD"] = window(year_start_index(df["date"], last.year))
    result["TOTAL"] = window(0)
    return result


def calculate_drawdown_series(
    values: List[float],
    twr_series: Optional[List[float]] = None,
) -> List[float]:
    """Calculate drawdown series from peak.
    
    If twr_series is provided, drawdown is computed from the TWR equity curve
    (which excludes deposits/withdrawals).  Otherwise falls back to raw values.
    
    Args:
        values: List of portfolio values (used as fallback)
        twr_series: Optional pre-calculated TWR percentages from calculate_twr_series
        
    Returns:
        List of drawdown percentages (always <= 0)
    """
    # Prefer TWR-based drawdown (deposit-independent)
    if twr_series and len(twr_series) >= 2:
        # Convert TWR% to an equity index (start at 1.0)
        equity = np.array([1.0 + t / 100.0 for t in twr_series], dtype=float)
    elif values:
        equity = np.array(values, dtype=float)
    else:
        return []
    
    # Calculate running maximum
    running_max = np.maximum.accumulate(equity)
    running_max = np.where(running_max <= 0, np.nan, running_max)
    
    # Calculate drawdown as percentage
    drawdown = (equity - running_max) / running_max * 100
    drawdown = np.nan_to_num(drawdown, nan=0.0)
    
    return drawdown.tolist()


def calculate_performance_metrics(
    values: List[float],
    invested: List[float],
) -> Dict[str, float]:
    """Calculate key performance metrics for a portfolio.
    
    Args:
        values: List of portfolio values
        invested: List of invested amounts
        
    Returns:
        Dict with metrics: total_return, annualized_return, max_drawdown, volatility
    """
    if len(values) < 2:
        return {
            'total_return': 0.0,
            'annualized_return': 0.0,
            'max_drawdown': 0.0,
            'volatility': 0.0,
        }
    
    values = np.array(values, dtype=float)
    invested = np.array(invested, dtype=float)
    
    # TWR for accurate return calculation
    twr = calculate_twr_series(values.tolist(), invested.tolist())
    final_twr = twr[-1] if twr else 0.0
    
    # Max drawdown (use TWR-based drawdown to exclude deposit effects)
    drawdown = calculate_drawdown_series(values.tolist(), twr_series=twr)
    max_drawdown = min(drawdown) if drawdown else 0.0
    
    # Daily returns for volatility (derive from TWR equity curve, not raw values)
    twr_equity = np.array([1.0 + t / 100.0 for t in twr], dtype=float)
    daily_returns = np.diff(twr_equity) / twr_equity[:-1]
    daily_returns = daily_returns[np.isfinite(daily_returns)]
    volatility = np.std(daily_returns) * np.sqrt(252) * 100 if len(daily_returns) > 1 else 0.0
    
    # Annualized return (assumes 252 trading days per year)
    n_days = len(values) - 1
    if n_days > 0 and final_twr > -100:
        annualized_return = ((1 + final_twr / 100) ** (252 / n_days) - 1) * 100
    else:
        annualized_return = 0.0
    
    return {
        'total_return': final_twr,
        'annualized_return': annualized_return,
        'max_drawdown': max_drawdown,
        'volatility': volatility,
    }


def build_cached_series(history: List[Dict]) -> Dict[str, List]:
    """Build pre-calculated series for caching.
    
    This function is called during TR sync to pre-calculate
    all the series needed for chart rendering.
    
    Args:
        history: List of {date, value, invested} dicts
        
    Returns:
        Dict with dates, values, invested, twr, drawdown lists
    """
    if not history or len(history) < 2:
        return {}
    
    # Sort by date
    sorted_history = sorted(history, key=lambda x: x.get('date', ''))
    
    df = pd.DataFrame(sorted_history)
    df['date'] = pd.to_datetime(df['date'])
    df = df.sort_values('date')
    
    # Fill gaps with daily frequency
    df = df.set_index('date')
    full_date_range = pd.date_range(start=df.index.min(), end=df.index.max(), freq='D')
    df = df.reindex(full_date_range).ffill().reset_index().rename(columns={'index': 'date'})
    
    values = df['value'].tolist()
    invested = df['invested'].tolist() if 'invested' in df.columns else values
    
    # Calculate series
    twr = calculate_twr_series(values, invested)
    drawdown = calculate_drawdown_series(values, twr_series=twr)
    
    return {
        'dates': df['date'].dt.strftime('%Y-%m-%d').tolist(),
        'values': [float(v) if pd.notna(v) else None for v in values],
        'invested': [float(v) if pd.notna(v) else None for v in invested],
        'twr': [float(v) if v is not None else 0.0 for v in twr],
        'drawdown': [float(v) if v is not None else 0.0 for v in drawdown],
    }
