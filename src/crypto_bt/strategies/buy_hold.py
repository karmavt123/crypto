"""Buy & hold baseline strategy."""

from __future__ import annotations

import pandas as pd


def signals(df: pd.DataFrame, **params) -> pd.Series:
    """Return target position 1 on every bar."""
    return pd.Series(1, index=df.index, dtype="int64", name="signal")
