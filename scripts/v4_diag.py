"""Diagnostics for doc/v4_report.md sections 4 and 6.2 (reproducible; read only, no Holdout).

Part A: paired stationary-bootstrap CI of daily-Sharpe differences (E0, E1, donchian_v21).
Part B: implicit slippage at L15 for donchian_v21 (standard error, month-cluster bootstrap CI)
        and for the whole Donchian grid of configs/v2_1h.yaml (family statistics).

Usage: python scripts/v4_diag.py [--n-boot 2000] [--mean-block 20] [--seed 42]

Only the Train and Validation splits are used. This script reuses the committed v4 code
(weights, execution prices, portfolio runner); it does not change any config or frozen file.
"""
from __future__ import annotations

import argparse
import itertools
import math
from typing import Any

import numpy as np
import pandas as pd

from crypto_bt import risk, validation, v4
from crypto_bt.strategies import donchian

V4_CONFIG = "configs/v4.yaml"
MIN_TRADES_FAMILY = 30


def _prepare(base_cfg: dict[str, Any], split: str, l1h: dict, l15: dict) -> dict[str, dict[str, Any]]:
    return v4._prepare_v4_split(base_cfg, split, l1h, l15)


def _donchian_weights(prepared: dict[str, dict[str, Any]], **params: Any) -> dict[str, pd.Series]:
    return {
        sym: donchian.signals(item["warmup_df"], **params).astype("float64").loc[item["split_df"].index]
        for sym, item in prepared.items()
    }


def _daily(res: dict[str, Any]) -> pd.Series:
    return validation.daily_returns(res["portfolio_equity"])


def _sharpe(r: np.ndarray) -> float:
    return float(np.mean(r) / np.std(r, ddof=1) * math.sqrt(365.0))


def paired_sharpe_diff(a: np.ndarray, b: np.ndarray, n_boot: int, mean_block: float, seed: int) -> dict[str, float]:
    """Paired stationary bootstrap of Sharpe(a) - Sharpe(b) on the same resampled days."""
    n = len(a)
    rng = np.random.default_rng(seed)
    diffs = np.empty(n_boot)
    for k in range(n_boot):
        idx = risk.stationary_bootstrap_path_indices(n, n, mean_block, rng)
        diffs[k] = _sharpe(a[idx]) - _sharpe(b[idx])
    return {
        "diff": _sharpe(a) - _sharpe(b),
        "lo": float(np.percentile(diffs, 2.5)),
        "hi": float(np.percentile(diffs, 97.5)),
        "p_pos": float(np.mean(diffs > 0.0)),
    }


def adverse_per_trade(
    symbol_trades: dict[str, list[dict[str, Any]]], prepared: dict[str, dict[str, Any]]
) -> pd.DataFrame:
    """One row per trade: adverse move (exec price vs 1h open) in bps, same sign rule as v4.implicit_slippage."""
    rows: list[dict[str, Any]] = []
    for sym, trades in symbol_trades.items():
        open_1h = prepared[sym]["split_df"]["open"].to_numpy(dtype=np.float64)
        index = prepared[sym]["split_df"].index
        for t in trades:
            i = int(t["index"])
            o1h, px = float(open_1h[i]), float(t["price"])
            if not (o1h > 0.0 and px > 0.0):
                continue
            rel = (px - o1h) / o1h
            side, direction = t.get("side"), t.get("direction")
            if side == "buy" or (side == "rebalance" and direction == "up"):
                sgn = 1.0
            elif side == "sell" or (side == "rebalance" and direction == "down"):
                sgn = -1.0
            else:
                continue
            rows.append({"sym": sym, "month": index[i].strftime("%Y-%m"), "buy": sgn > 0, "bps": sgn * rel * 1e4})
    return pd.DataFrame(rows)


def month_cluster_ci(df: pd.DataFrame, n_boot: int, seed: int) -> tuple[float, float]:
    """95% CI of the mean adverse bps, resampling whole calendar months (all coins together)."""
    groups = [g["bps"].to_numpy() for _, g in df.groupby("month")]
    rng = np.random.default_rng(seed)
    m = len(groups)
    means = np.empty(n_boot)
    for k in range(n_boot):
        pick = rng.integers(0, m, size=m)
        allv = np.concatenate([groups[j] for j in pick])
        means[k] = allv.mean()
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--n-boot", type=int, default=2000)
    ap.add_argument("--mean-block", type=float, default=20.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--part", choices=["A", "B", "both"], default="both")
    ap.add_argument("--split", choices=["train", "validation", "both"], default="both")
    args = ap.parse_args()

    v4_cfg = v4.load_v4_config(V4_CONFIG)
    base_cfg = v4.load_base_config(v4_cfg, V4_CONFIG)
    symbols = list(base_cfg["market"]["symbols"])
    l1h = v4._load_interval_symbols(base_cfg, "1h")
    l15 = v4._load_interval_symbols(base_cfg, "15m")
    band = float(v4_cfg["band"])
    base_params = {"n_entry": 720, "n_exit": 336, "band": 0.0}
    grid = base_cfg["strategies"]["donchian"]

    print("# v4_diag: Sharpe-difference bootstrap and implicit slippage\n")
    print(f"paired stationary bootstrap: mean block {args.mean_block:g}, {args.n_boot} draws, seed {args.seed}\n")

    # ---------------- Part A ----------------
    splits = ("train", "validation") if args.split == "both" else (args.split,)
    if args.part in ("A", "both"):
        print("## A. Sharpe differences (L0, fee 1x, daily Sharpe x sqrt(365))\n")
        print("| Split | Days | Comparison | Difference | 95% CI | P(diff > 0) |")
        print("|---|---:|---|---:|---|---:|")
    for split in (splits if args.part in ("A", "both") else ()):
        prep = _prepare(base_cfg, split, l1h, l15)
        exec_l0 = {s: v4.exec_open(prep[s]["split_15m"], prep[s]["split_df"], "L0") for s in symbols}
        ens = v4._precompute_ensemble_split_weights(v4._validate_v4_cfg_dict(v4_cfg), prep, ["E0", "E1"])
        runs = {
            cid: v4.run_portfolio(base_cfg, prep, ens[cid], band=band, exec_open_map=exec_l0)
            for cid in ("E0", "E1")
        }
        runs["donchian_v21"] = v4.run_portfolio(
            base_cfg, prep, _donchian_weights(prep, **base_params), band=0.0, exec_open_map=exec_l0
        )
        dr = {cid: _daily(r) for cid, r in runs.items()}
        common = dr["E0"].index.intersection(dr["E1"].index).intersection(dr["donchian_v21"].index)
        arr = {cid: s.loc[common].to_numpy(dtype=np.float64) for cid, s in dr.items()}
        for lab, a, b in (("E0 - donchian_v21", "E0", "donchian_v21"),
                          ("E1 - donchian_v21", "E1", "donchian_v21"),
                          ("E1 - E0", "E1", "E0")):
            r = paired_sharpe_diff(arr[a], arr[b], args.n_boot, args.mean_block, args.seed)
            print(f"| {split} | {len(common)} | {lab} | {r['diff']:+.2f} | [{r['lo']:+.2f}, {r['hi']:+.2f}] | {r['p_pos']:.2f} |")
    print()

    # ---------------- Part B ----------------
    if args.part in ("B", "both"):
        print("## B. Implicit slippage at L15 (adverse > 0 means worse than the 1h open)\n")
    for split in (splits if args.part in ("B", "both") else ()):
        prep = _prepare(base_cfg, split, l1h, l15)
        exec_l15 = {s: v4.exec_open(prep[s]["split_15m"], prep[s]["split_df"], "L15") for s in symbols}

        res = v4.run_portfolio(
            base_cfg, prep, _donchian_weights(prep, **base_params), band=0.0, exec_open_map=exec_l15
        )
        df = adverse_per_trade(res["symbol_trades"], prep)
        n = len(df)
        mean = float(df["bps"].mean())
        sd = float(df["bps"].std(ddof=1))
        se = sd / math.sqrt(n)
        lo, hi = month_cluster_ci(df, args.n_boot, args.seed)
        print(f"**donchian_v21, {split}**: {n} trades "
              f"(buy {int(df['buy'].sum())}, sell {int((~df['buy']).sum())}), "
              f"mean {mean:+.1f} bps, sd {sd:.0f} bps, SE {se:.1f} bps ({mean / se:.1f} SE), "
              f"month-cluster 95% CI [{lo:+.1f}, {hi:+.1f}] bps\n")

        rows = []
        for n_entry, n_exit, b in itertools.product(grid["n_entry"], grid["n_exit"], grid["band"]):
            if n_exit >= n_entry:
                continue
            w = _donchian_weights(prep, n_entry=n_entry, n_exit=n_exit, band=b)
            r = v4.run_portfolio(base_cfg, prep, w, band=0.0, exec_open_map=exec_l15)
            d = adverse_per_trade(r["symbol_trades"], prep)
            rows.append({"cfg": (n_entry, n_exit, b), "n": len(d), "mean": float(d["bps"].mean()) if len(d) else np.nan})
        fdf = pd.DataFrame(rows)
        enough = fdf[fdf["n"] >= MIN_TRADES_FAMILY].copy()
        enough["rank_adverse"] = enough["mean"].rank(ascending=False, method="min")
        me = enough[enough["cfg"] == (720, 336, 0.0)]
        rank = int(me["rank_adverse"].iloc[0]) if len(me) else -1
        print(f"Donchian grid, {split}: {len(fdf)} valid configs, {len(enough)} with >= {MIN_TRADES_FAMILY} trades; "
              f"median adverse {enough['mean'].median():+.1f} bps, "
              f"share positive (adverse) {100 * (enough['mean'] > 0).mean():.0f}%, "
              f"donchian_v21 rank {rank}/{len(enough)} by most adverse\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
