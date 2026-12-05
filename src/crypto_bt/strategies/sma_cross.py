"""Simple moving average crossover strategy."""

from __future__ import annotations

import numpy as np
import pandas as pd


def signals(df: pd.DataFrame, fast: int, slow: int, band: float = 0.0) -> pd.Series:
    """Return 1/0 target position from SMA(close, fast) vs SMA(close, slow).

    When ``band == 0.0``, uses the stateless rule ``SMA(fast) > SMA(slow)``
    (warm-up NaN -> 0). When ``band > 0.0``, uses stateful hysteresis:
    flat -> long when ``fast > slow * (1 + band)``;
    long -> flat when ``fast < slow * (1 - band)``;
    warm-up NaN -> 0.
    """
    if fast <= 0 or slow <= 0:
        raise ValueError(f"fast ({fast}) and slow ({slow}) must be positive")
    if fast >= slow:
        raise ValueError(f"fast ({fast}) must be strictly less than slow ({slow})")
    band_f = float(band)
    if not np.isfinite(band_f) or band_f < 0.0:
        raise ValueError(f"band ({band}) must be finite and non-negative")

    if df.empty:
        return pd.Series(dtype="int64", index=df.index, name="signal")

    close = df["close"].astype("float64")
    sma_fast = close.rolling(window=fast, min_periods=fast).mean()
    sma_slow = close.rolling(window=slow, min_periods=slow).mean()

    if band_f == 0.0:
        sig = (sma_fast > sma_slow).fillna(False).astype("int64")
        sig.name = "signal"
        return sig

    fast_arr = sma_fast.to_numpy(dtype=np.float64)
    slow_arr = sma_slow.to_numpy(dtype=np.float64)
    n = len(df)
    out = np.zeros(n, dtype=np.int64)
    pos = 0
    up_mult = 1.0 + band_f
    dn_mult = 1.0 - band_f
    for t in range(n):
        f_val = fast_arr[t]
        s_val = slow_arr[t]
        if np.isnan(f_val) or np.isnan(s_val):
            pos = 0
        elif pos == 0:
            if f_val > s_val * up_mult:
                pos = 1
        else:
            if f_val < s_val * dn_mult:
                pos = 0
        out[t] = pos

    return pd.Series(out, index=df.index, dtype="int64", name="signal")
