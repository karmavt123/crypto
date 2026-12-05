"""Donchian channel breakout strategy."""

from __future__ import annotations

import numpy as np
import pandas as pd


def signals(df: pd.DataFrame, n_entry: int, n_exit: int) -> pd.Series:
    """Stateful Donchian breakout using prior-bar rolling highs and lows.

    upper[t] = max(high[t-n_entry .. t-1]), lower[t] = min(low[t-n_exit .. t-1]).
    Flat -> long when close[t] > upper[t]; long -> flat when close[t] < lower[t];
    NaN windows stay flat.
    """
    if n_entry <= 0 or n_exit <= 0:
        raise ValueError(f"n_entry ({n_entry}) and n_exit ({n_exit}) must be positive")
    if n_exit >= n_entry:
        raise ValueError(f"n_exit ({n_exit}) must be strictly less than n_entry ({n_entry})")

    if df.empty:
        return pd.Series(dtype="int64", index=df.index, name="signal")

    upper = (
        df["high"].astype("float64").rolling(window=n_entry, min_periods=n_entry).max().shift(1)
    )
    lower = (
        df["low"].astype("float64").rolling(window=n_exit, min_periods=n_exit).min().shift(1)
    )

    close_arr = df["close"].to_numpy(dtype=np.float64)
    upper_arr = upper.to_numpy(dtype=np.float64)
    lower_arr = lower.to_numpy(dtype=np.float64)

    n = len(df)
    out = np.zeros(n, dtype=np.int64)
    pos = 0
    for t in range(n):
        u = upper_arr[t]
        lo = lower_arr[t]
        c = close_arr[t]
        if np.isnan(u) or np.isnan(lo) or np.isnan(c):
            pos = 0
        elif pos == 0:
            if c > u:
                pos = 1
        else:
            if c < lo:
                pos = 0
        out[t] = pos

    return pd.Series(out, index=df.index, dtype="int64", name="signal")
