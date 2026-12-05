"""Wilder RSI mean-reversion strategy."""

from __future__ import annotations

import numpy as np
import pandas as pd


def compute_rsi(close: pd.Series, period: int) -> pd.Series:
    """Compute Wilder RSI using EWM(alpha=1/period, adjust=False, min_periods=period)."""
    if period <= 0:
        raise ValueError(f"period ({period}) must be positive")

    if close.empty:
        return pd.Series(dtype="float64", index=close.index, name="rsi")

    close_f = close.astype("float64")
    delta = close_f.diff()
    gains = delta.clip(lower=0.0)
    losses = (-delta).clip(lower=0.0)

    alpha = 1.0 / float(period)
    avg_gain = gains.ewm(alpha=alpha, adjust=False, min_periods=period).mean()
    avg_loss = losses.ewm(alpha=alpha, adjust=False, min_periods=period).mean()

    ag = avg_gain.to_numpy(dtype=np.float64)
    al = avg_loss.to_numpy(dtype=np.float64)
    rsi_arr = np.full(len(close_f), np.nan, dtype=np.float64)

    valid = ~(np.isnan(ag) | np.isnan(al))
    both_zero = valid & (al == 0.0) & (ag == 0.0)
    gain_only = valid & (al == 0.0) & (ag > 0.0)
    normal = valid & (al > 0.0)

    rsi_arr[both_zero] = 50.0
    rsi_arr[gain_only] = 100.0
    rsi_arr[normal] = 100.0 - 100.0 / (1.0 + ag[normal] / al[normal])

    return pd.Series(rsi_arr, index=close.index, dtype="float64", name="rsi")


def signals(df: pd.DataFrame, period: int, buy_th: float, sell_th: float) -> pd.Series:
    """Stateful Wilder RSI mean-reversion signal.

    Flat -> long when RSI < buy_th; long -> flat when RSI > sell_th;
    NaN keeps current state (flat at start).
    """
    if period <= 0:
        raise ValueError(f"period ({period}) must be positive")
    if buy_th >= sell_th:
        raise ValueError(f"buy_th ({buy_th}) must be strictly less than sell_th ({sell_th})")

    if df.empty:
        return pd.Series(dtype="int64", index=df.index, name="signal")

    rsi_vals = compute_rsi(df["close"], period=period).to_numpy(dtype=np.float64)
    n = len(df)
    out = np.zeros(n, dtype=np.int64)
    pos = 0
    for t in range(n):
        r = rsi_vals[t]
        if np.isnan(r):
            pass
        elif pos == 0:
            if r < buy_th:
                pos = 1
        else:
            if r > sell_th:
                pos = 0
        out[t] = pos

    return pd.Series(out, index=df.index, dtype="int64", name="signal")
