"""Simple moving average crossover strategy."""

from __future__ import annotations

import pandas as pd


def signals(df: pd.DataFrame, fast: int, slow: int) -> pd.Series:
    """Return 1 where SMA(close, fast) > SMA(close, slow), else 0 (warm-up NaN -> 0)."""
    if fast <= 0 or slow <= 0:
        raise ValueError(f"fast ({fast}) and slow ({slow}) must be positive")
    if fast >= slow:
        raise ValueError(f"fast ({fast}) must be strictly less than slow ({slow})")

    if df.empty:
        return pd.Series(dtype="int64", index=df.index, name="signal")

    close = df["close"].astype("float64")
    sma_fast = close.rolling(window=fast, min_periods=fast).mean()
    sma_slow = close.rolling(window=slow, min_periods=slow).mean()

    sig = (sma_fast > sma_slow).fillna(False).astype("int64")
    sig.name = "signal"
    return sig
