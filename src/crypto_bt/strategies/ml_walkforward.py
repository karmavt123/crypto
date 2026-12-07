"""Walk-forward ML trading strategy (SPEC section 17)."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from crypto_bt import ml


def signals(
    df: pd.DataFrame,
    model: str,
    H: int,
    p_in: float,
    p_out: float,
    min_history_months: int = 12,
) -> pd.Series:
    """Generate 0/1 target positions from expanding-window monthly walk-forward ML probabilities."""
    if model not in ml.VALID_MODELS:
        raise ValueError(f"Unknown model {model!r}; expected one of {ml.VALID_MODELS}")
    if isinstance(H, bool) or not isinstance(H, (int, np.integer)) or int(H) <= 0:
        raise ValueError(f"H must be a positive integer, got {H!r}")
    if (
        isinstance(min_history_months, bool)
        or not isinstance(min_history_months, (int, np.integer))
        or int(min_history_months) <= 0
    ):
        raise ValueError(
            f"min_history_months must be a positive integer, got {min_history_months!r}"
        )
    if isinstance(p_in, bool) or isinstance(p_out, bool):
        raise ValueError("p_in and p_out must be floats, not bool")
    p_in_f = float(p_in)
    p_out_f = float(p_out)
    if not (math.isfinite(p_in_f) and math.isfinite(p_out_f) and 0.0 < p_out_f <= p_in_f < 1.0):
        raise ValueError(
            f"Require 0 < p_out <= p_in < 1, got p_out={p_out!r}, p_in={p_in!r}"
        )

    # Fast return on empty df BEFORE importing sklearn (used by expand_grid / param validation)
    if df.empty:
        return pd.Series(dtype="int64", index=df.index, name="signal")

    proba = ml.walk_forward_proba(
        df,
        model=model,
        H=int(H),
        min_history_months=int(min_history_months),
        cache_dir=ml.default_cache_dir(),
    )
    return ml.positions_from_proba(proba, p_in=p_in_f, p_out=p_out_f)
