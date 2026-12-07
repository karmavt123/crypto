"""Trading strategy registry and parameter grid expansion."""

from __future__ import annotations

import itertools

import pandas as pd

from crypto_bt.strategies import buy_hold, donchian, ml_walkforward, rsi_mr, sma_cross

STRATEGIES = {
    "buy_hold": buy_hold.signals,
    "sma_cross": sma_cross.signals,
    "donchian": donchian.signals,
    "rsi_mr": rsi_mr.signals,
    "ml_walkforward": ml_walkforward.signals,
}


def expand_grid(strategy: str, grid_spec: dict[str, list] | None) -> list[dict]:
    """Expand a strategy's parameter grid via cartesian product, skipping invalid configs."""
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy {strategy!r}")
    strategy_fn = STRATEGIES[strategy]
    if not grid_spec:
        return [{}]

    keys = list(grid_spec.keys())
    value_lists = [
        list(v) if isinstance(v, (list, tuple)) else [v] for v in grid_spec.values()
    ]
    empty_df = pd.DataFrame(
        {
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
        }
    )

    valid_configs: list[dict] = []
    for combo in itertools.product(*value_lists):
        params = dict(zip(keys, combo))
        try:
            strategy_fn(empty_df, **params)
        except ValueError:
            continue
        valid_configs.append(params)
    return valid_configs


__all__ = [
    "STRATEGIES",
    "buy_hold",
    "donchian",
    "expand_grid",
    "ml_walkforward",
    "rsi_mr",
    "sma_cross",
]
