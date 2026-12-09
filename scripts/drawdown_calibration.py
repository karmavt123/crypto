"""Drawdown statistics for kill-switch calibration (reference only, SPEC 19 proposal).

Read only. Uses the Train and Validation splits of configs/v2_1h.yaml; never the Holdout.
For each strategy portfolio: realised drawdown and loss stats, stationary-bootstrap
distribution of the max drawdown over 92-day and 365-day windows, and the
Bailey & Lopez de Prado (2015) normal-approximation loss limit (Z*sigma)^2 / (4*mu).
"""
import json
import sys
from pathlib import Path

import numpy as np

from crypto_bt import cli, validation

CFG = cli.load_config("configs/v2_1h.yaml")
ENTRIES = {
    "bh": ("buy_hold", {}),
    "donchian_v21": ("donchian", {"n_entry": 720, "n_exit": 336, "band": 0.0}),
    "sma_v21": ("sma_cross", {"fast": 24, "slow": 1200, "band": 0.01}),
    "rsi_v21": ("rsi_mr", {"period": 24, "buy_th": 25, "sell_th": 50}),
}
HORIZONS = (92, 365)
N_BOOT = 2000
MEAN_BLOCK = 20
Z95 = 1.6448536269514722


def max_drawdown(returns: np.ndarray) -> float:
    eq = np.cumprod(1.0 + returns)
    peak = np.maximum.accumulate(np.concatenate([[1.0], eq]))[1:]
    return float((eq / peak - 1.0).min())


def worst_window_loss(returns: np.ndarray, days: int) -> float:
    eq = np.concatenate([[1.0], np.cumprod(1.0 + returns)])
    if len(eq) <= days:
        return float("nan")
    return float((eq[days:] / eq[:-days] - 1.0).min())


def bl_loss_limit(mu: float, sigma: float) -> float | None:
    # Bailey & Lopez de Prado (2015): 95% max drawdown under iid normal, annual units.
    return None if mu <= 0 else (Z95 * sigma) ** 2 / (4.0 * mu)


def analyse(r: np.ndarray, rng: np.random.Generator) -> dict:
    mu, sigma = float(r.mean() * 365), float(r.std(ddof=1) * np.sqrt(365))
    out = {
        "days": len(r),
        "ann_return_mean": mu,
        "ann_vol": sigma,
        "sharpe": mu / sigma if sigma > 0 else None,
        "realised_mdd": max_drawdown(r),
        "worst_1d": float(r.min()),
        "worst_7d": worst_window_loss(r, 7),
        "worst_30d": worst_window_loss(r, 30),
        "bl95_limit_raw_mu": bl_loss_limit(mu, sigma),
        "bl95_limit_half_mu": bl_loss_limit(mu / 2, sigma),
    }
    for h in HORIZONS:
        mdds = np.array(
            [max_drawdown(r[validation.stationary_bootstrap_indices(len(r), MEAN_BLOCK, rng)[:h]]) for _ in range(N_BOOT)]
        )
        out[f"boot_mdd_{h}d"] = {q: float(np.quantile(mdds, 1 - q)) for q in (0.5, 0.95, 0.99)}
    return out


def main() -> None:
    rng = np.random.default_rng(42)
    result = {}
    for split in ("train", "validation"):
        for eid, (strategy, params) in ENTRIES.items():
            res = cli.backtest(strategy, params, CFG, split)
            r = validation.daily_returns(res["portfolio_equity"]).to_numpy()
            result[f"{split}/{eid}"] = analyse(r, rng)
            print(split, eid, "done", file=sys.stderr)
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
