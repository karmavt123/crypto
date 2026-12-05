"""Combine independent per-symbol equity curves into a portfolio curve."""

from __future__ import annotations

import pandas as pd


def combine(equities: dict[str, pd.Series], initial: float) -> pd.Series:
    """Combine per-symbol equity Series without rebalancing.

    Uses the union of all dates. For each symbol, dates before its first
    observation are filled with ``initial`` (idle cash) and dates after its last
    observation are forward-filled. Returns the sum across all symbols.
    """
    if not equities:
        return pd.Series(dtype="float64", name="equity")

    indices = [s.index for s in equities.values()]
    union_index = indices[0]
    for idx in indices[1:]:
        union_index = union_index.union(idx)
    union_index = union_index.sort_values()

    total = pd.Series(0.0, index=union_index, dtype="float64", name="equity")
    init_val = float(initial)
    for eq in equities.values():
        aligned = eq.astype("float64").reindex(union_index).ffill().fillna(init_val)
        total = total + aligned

    total.index.name = union_index.name
    return total
