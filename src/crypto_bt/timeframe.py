"""Timeframe parsing and annualisation helpers for Binance kline intervals."""

from __future__ import annotations

import re

import pandas as pd

_INTERVAL_RE = re.compile(r"^([1-9]\d*)([mhdw])$")

_SECONDS_PER_DAY = 86400.0
_DAYS_PER_YEAR = 365.0


def interval_timedelta(interval: str) -> pd.Timedelta:
    """Parse a Binance interval string (suffixes m, h, d, w) into a pandas Timedelta."""
    if not isinstance(interval, str):
        raise ValueError(f"Interval must be a string, got {type(interval).__name__}")
    match = _INTERVAL_RE.match(interval.strip())
    if match is None:
        raise ValueError(
            f"Unsupported interval {interval!r}; expected positive integer with suffix m, h, d, or w"
        )
    value = int(match.group(1))
    unit = match.group(2)
    if unit == "m":
        return pd.Timedelta(minutes=value)
    if unit == "h":
        return pd.Timedelta(hours=value)
    if unit == "d":
        return pd.Timedelta(days=value)
    return pd.Timedelta(weeks=value)


def bars_per_day(interval: str) -> float:
    """Return number of bars per 24-hour UTC day for the given interval."""
    td = interval_timedelta(interval)
    return float(_SECONDS_PER_DAY / td.total_seconds())


def periods_per_year(interval: str) -> float:
    """Return number of bars per 365-day year for the given interval."""
    return float(_DAYS_PER_YEAR * bars_per_day(interval))
