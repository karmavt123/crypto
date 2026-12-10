"""R5 (SPEC 19.5): replay the kill-switch (SPEC 19.3, crypto_bt.killswitch) on rolling 1-year windows.

Read only: Train + Validation ("trainval"), never the Holdout. Diagnostic, not evidence and not for
choosing a strategy (SPEC 17.2): the thresholds below are fitted on the very same days they are replayed on.

For each candidate (donchian_v21, sma_v21) and each window (start every 30 days, length 365 days, fresh
capital 1000 USDT per coin, costs 2x = 10 bp fee + 20 bp slippage per side, i.e. the stress costs of SPEC 19.3):
  * baseline path without the switch, and which tiers it would have triggered;
  * replay with the switch under three variants (exits fill at the next open; no re-entry after a latch).

Usage: python scripts/r5_killswitch_sim.py [--signals donchian_v21,sma_v21] [--part 0/1] [--json out.json]
       python scripts/r5_killswitch_sim.py --tier2   # T1b: tier-2 limit on the bot's hourly measure
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from typing import Any

import numpy as np
import pandas as pd

from crypto_bt import engine_frac, risk, validation
from crypto_bt.killswitch import KillSwitchConfig, replay_with_switch, run_series

RISK_CONFIG = "configs/risk_overlays.yaml"
COST_MULT = 2.0
WINDOW_DAYS = 365
STEP_DAYS = 30
FORWARD_DAYS = 90
FLOOR_SWEEP = (0.90, 0.85, 0.80, 0.75, 0.70, 0.60)  # tier-3 floor as a share of the initial capital
SIM_FLOOR = 0.60
OFF = 0.9999  # "tier disabled"
SEED = 42
N_BOOT = 2000


def _mdd(eq: np.ndarray) -> float:
    peak = np.maximum.accumulate(eq)
    return float(np.min(eq / peak - 1.0))


def build(risk_cfg: dict, base_cfg: dict, sig_entry: dict) -> dict[str, Any]:
    loaded = risk._load_all_symbols(base_cfg, None)
    prepared = risk._prepare_split_data(base_cfg, "trainval", loaded)
    w_split = risk._compute_split_weights_for_signal(risk_cfg, base_cfg, prepared, sig_entry, None)
    symbols = list(base_cfg["market"]["symbols"])
    union = prepared[symbols[0]]["split_df"].index
    for s in symbols[1:]:
        union = union.union(prepared[s]["split_df"].index)
    union = union.sort_values()
    coins: dict[str, dict[str, Any]] = {}
    for s in symbols:
        df = prepared[s]["split_df"]
        pos = union.get_indexer(df.index)
        assert (pos >= 0).all()
        w_full = np.zeros(len(union))
        w_full[pos] = w_split[s].to_numpy(dtype=np.float64)
        coins[s] = {
            "pos": pos,
            "open": df["open"].to_numpy(dtype=np.float64),
            "close": df["close"].to_numpy(dtype=np.float64),
            "w": w_full,
        }
    return {"prepared": prepared, "union": union, "coins": coins, "symbols": symbols, "w_split": w_split}


def make_runner(base_cfg: dict, data: dict[str, Any], lo: int, hi: int, cost_mult: float):
    """Return ``run(weights_by_symbol) -> portfolio equity`` on union bars ``[lo, hi)``."""
    fee = float(base_cfg["costs"]["fee_per_side"]) * cost_mult
    slip = float(base_cfg["costs"]["slippage_per_side"]) * cost_mult
    initial = float(base_cfg["capital"]["initial_usdt"])
    n = hi - lo
    sel: dict[str, Any] = {}
    for s, c in data["coins"].items():
        pos = c["pos"]
        a = int(np.searchsorted(pos, lo, side="left"))
        b = int(np.searchsorted(pos, hi, side="left"))
        sel[s] = (a, b, pos[a:b] - lo) if b > a else None

    def run(weights: dict[str, np.ndarray]) -> np.ndarray:
        total = np.zeros(n)
        for s, c in data["coins"].items():
            if sel[s] is None:
                total += initial
                continue
            a, b, p = sel[s]
            eq, _, _ = engine_frac.run_weights(
                c["open"][a:b], c["close"][a:b], weights[s][p], fee=fee, slippage=slip, initial=initial, band=0.0
            )
            col = np.full(n, initial)
            col[p] = eq
            if p[0] > 0:
                col[: p[0]] = initial
            total += col
        return total

    return run


def first_events(events: list[tuple[Any, str]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for ts, k in events:
        out.setdefault(k, ts)
    return out


def simulate_signal(
    base_cfg: dict, data: dict[str, Any], thr: dict[str, float], part: tuple[int, int], limit: int | None = None
) -> list[dict[str, Any]]:
    union = data["union"]
    initial_port = float(base_cfg["capital"]["initial_usdt"]) * len(data["symbols"])
    bars_day = 24
    win, step, fwd = WINDOW_DAYS * bars_day, STEP_DAYS * bars_day, FORWARD_DAYS * bars_day
    starts = list(range(0, len(union) - win + 1, step))
    k, m = part
    starts = [s for i, s in enumerate(starts) if i % m == k]
    if limit is not None:
        starts = starts[:limit]
    rows: list[dict[str, Any]] = []
    for lo in starts:
        hi = lo + win
        idx = union[lo:hi]
        run = make_runner(base_cfg, data, lo, hi, COST_MULT)
        w0 = {s: c["w"][lo:hi].copy() for s, c in data["coins"].items()}
        eq0 = run(w0)
        row: dict[str, Any] = {
            "start": idx[0].strftime("%Y-%m-%d"),
            "ret_base": float(eq0[-1] / initial_port - 1.0),
            "mdd_base": _mdd(np.concatenate([[initial_port], eq0])),
            "trough_base": float(min(initial_port, float(np.min(eq0))) / initial_port - 1.0),  # worst equity vs capital
        }
        # which tiers the baseline path would trigger (exact up to the first trigger of each tier)
        full_cfg = KillSwitchConfig(thr["warn"], thr["stop_new"], thr["daily"], floor_equity=SIM_FLOOR * initial_port)
        res0 = run_series(full_cfg, initial_port, idx, eq0)
        fe = first_events(res0["events"])
        row["n_day_halt_base"] = int(sum(1 for _, k_ in res0["events"] if k_ == "day_halt"))
        row["warn"] = "warn" in fe
        row["stop_new"] = "stop_new" in fe
        # tier 3 alone at several floors (replay only when the baseline path touches the floor; otherwise identical)
        row["sweep"] = {}
        for f in FLOOR_SWEEP:
            cfg_f = KillSwitchConfig(OFF, OFF, OFF, floor_equity=f * initial_port)
            hit = any(k_ == "hard_stop" for _, k_ in run_series(cfg_f, initial_port, idx, eq0)["events"])
            if hit:
                rep_f = replay_with_switch(cfg_f, initial_port, idx, w0, run)
                eqf = rep_f["equity"]
            else:
                eqf = eq0
            row["sweep"][f"{int(round(f * 100))}"] = {
                "hit": bool(hit),
                "ret": float(eqf[-1] / initial_port - 1.0),
                "mdd": _mdd(np.concatenate([[initial_port], eqf])),
            }
        # what happens next on the baseline path, after tier 1b / tier 3 (cost or benefit of cutting)
        for name in ("stop_new", "hard_stop"):
            t = next((i for i, (ts, k_) in enumerate(res0["events"]) if k_ == name), None)
            if t is None:
                row[f"fwd_{name}"] = None
            else:
                i0 = int(idx.get_loc(res0["events"][t][0]))
                i1 = min(i0 + fwd, len(eq0) - 1)
                row[f"fwd_{name}"] = float(eq0[i1] / eq0[i0] - 1.0) if i1 > i0 else None
        # replays
        variants = {
            "T2": KillSwitchConfig(OFF, OFF, thr["daily"], floor_equity=None),
            "T2flat": KillSwitchConfig(OFF, OFF, thr["daily"], floor_equity=None, flatten_on_day_halt=True),
            "T1b+T2": KillSwitchConfig(thr["warn"], thr["stop_new"], thr["daily"], floor_equity=None),
            "T1b+T2+T3": full_cfg,
        }
        for name, cfg in variants.items():
            rep = replay_with_switch(cfg, initial_port, idx, w0, run)
            eq = rep["equity"]
            ev = rep["events"]
            row[name] = {
                "ret": float(eq[-1] / initial_port - 1.0),
                "mdd": _mdd(np.concatenate([[initial_port], eq])),
                "n_day_halt": int(sum(1 for _, k_ in ev if k_ == "day_halt")),
                "stop_new": any(k_ == "stop_new" for _, k_ in ev),
                "hard_stop": any(k_ == "hard_stop" for _, k_ in ev),
                "iters": int(rep["iterations"]),
            }
        rows.append(row)
    return rows


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    out: dict[str, Any] = {
        "n_windows": n,
        "warn_share": float(np.mean([r["warn"] for r in rows])),
        "stop_new_share": float(np.mean([r["stop_new"] for r in rows])),
        "day_halt_mean_per_window": float(np.mean([r["n_day_halt_base"] for r in rows])),
        "sweep": {},
        "ret_base_median": float(np.median([r["ret_base"] for r in rows])),
        "mdd_base_median": float(np.median([r["mdd_base"] for r in rows])),
        "mdd_base_worst": float(np.min([r["mdd_base"] for r in rows])),
        "trough_base_worst": float(np.min([r["trough_base"] for r in rows])),
        "trough_base_p05": float(np.quantile([r["trough_base"] for r in rows], 0.05)),
        "variants": {},
    }
    for f in FLOOR_SWEEP:
        key = f"{int(round(f * 100))}"
        hit = np.array([r["sweep"][key]["hit"] for r in rows])
        d_ret = np.array([r["sweep"][key]["ret"] - r["ret_base"] for r in rows])
        d_mdd = np.array([r["sweep"][key]["mdd"] - r["mdd_base"] for r in rows])
        out["sweep"][key] = {
            "share_hit": float(hit.mean()),
            "n_hit": int(hit.sum()),
            "d_ret_mean_hit": float(d_ret[hit].mean()) if hit.any() else None,
            "d_ret_median_hit": float(np.median(d_ret[hit])) if hit.any() else None,
            "d_mdd_mean_hit": float(d_mdd[hit].mean()) if hit.any() else None,
            "share_better_ret_hit": float((d_ret[hit] > 0).mean()) if hit.any() else None,
            "ret_median_all": float(np.median([r["sweep"][key]["ret"] for r in rows])),
        }
    for name in ("T2", "T2flat", "T1b+T2", "T1b+T2+T3"):
        d_ret = np.array([r[name]["ret"] - r["ret_base"] for r in rows])
        d_mdd = np.array([r[name]["mdd"] - r["mdd_base"] for r in rows])  # mdd negative: > 0 means shallower
        changed = np.array([abs(d) > 1e-12 for d in d_ret])
        out["variants"][name] = {
            "ret_median": float(np.median([r[name]["ret"] for r in rows])),
            "mdd_median": float(np.median([r[name]["mdd"] for r in rows])),
            "mdd_worst": float(np.min([r[name]["mdd"] for r in rows])),
            "windows_changed": int(changed.sum()),
            "d_ret_mean_changed": float(d_ret[changed].mean()) if changed.any() else None,
            "d_ret_median_changed": float(np.median(d_ret[changed])) if changed.any() else None,
            "d_mdd_mean_changed": float(d_mdd[changed].mean()) if changed.any() else None,
            "share_better_ret_among_changed": float((d_ret[changed] > 0).mean()) if changed.any() else None,
            "share_shallower_mdd_among_changed": float((d_mdd[changed] > 1e-12).mean()) if changed.any() else None,
            "stop_new_share": float(np.mean([r[name]["stop_new"] for r in rows])),
            "hard_stop_share": float(np.mean([r[name]["hard_stop"] for r in rows])),
            "max_iters": int(max(r[name]["iters"] for r in rows)),
        }
    for name in ("stop_new", "hard_stop"):
        vals = [r[f"fwd_{name}"] for r in rows if r.get(f"fwd_{name}") is not None]
        out[f"fwd90_{name}"] = {
            "n": len(vals),
            "mean": float(np.mean(vals)) if vals else None,
            "median": float(np.median(vals)) if vals else None,
            "share_up": float(np.mean([v > 0 for v in vals])) if vals else None,
        }
    return out


def thresholds(risk_cfg: dict, base_cfg: dict, sig_entry: dict, data: dict[str, Any]) -> dict[str, float]:
    """Same recipe as risk.kill_switch_report (pooled Train+Validation, 2x costs, seed 42)."""
    res = risk._run_from_split_weights(base_cfg, data["prepared"], data["w_split"], band=0.0, cost_mult=COST_MULT)
    dr = validation.daily_returns(res["portfolio_equity"]).to_numpy(dtype=np.float64)
    dr = dr[np.isfinite(dr)]
    t = risk.kill_switch_table(dr, seed=SEED, n_boot=N_BOOT)
    return {"warn": -float(t["warn"]), "stop_new": -float(t["stop_new"]), "q99": -float(t["q99"]), "daily": float(t["daily_loss_limit"])}


def daily_worst_loss(index: pd.DatetimeIndex, equity: np.ndarray, initial: float) -> np.ndarray:
    """Worst loss seen at any bar of each UTC day vs the last equity before that day (what KillSwitch.step sees)."""
    g = pd.Series(np.asarray(equity, dtype=np.float64), index=index).groupby(index.floor("D"))
    return (1.0 - g.min() / g.last().shift(1).fillna(initial)).to_numpy()


def tier2_recalibrate(base_cfg: dict, data: dict[str, Any], old: float) -> dict[str, Any]:
    """T1b (SPEC 22.7): tier-2 limit on the bot's own measure, same 0.5% tail as risk.kill_switch_table."""
    initial = float(base_cfg["capital"]["initial_usdt"]) * len(data["symbols"])
    res = risk._run_from_split_weights(base_cfg, data["prepared"], data["w_split"], band=0.0, cost_mult=COST_MULT)
    eq = res["portfolio_equity"]
    loss = daily_worst_loss(eq.index, eq.to_numpy(), initial)
    new = float(np.quantile(loss, 0.995))
    # self-check: the vectorised measure must fire exactly when the real switch fires
    for lim in (old, new):
        ev = run_series(KillSwitchConfig(OFF, OFF, lim), initial, eq.index, eq.to_numpy())["events"]
        assert sum(1 for _, k_ in ev if k_ == "day_halt") == int((loss > lim).sum())
    n = len(loss)
    rng = np.random.default_rng(SEED)
    boot = [
        np.quantile(loss[risk.stationary_bootstrap_path_indices(n, n, risk.DEFAULT_MEAN_BLOCK, rng)], 0.995)
        for _ in range(N_BOOT)
    ]
    # fresh-capital windows, as the bot starts
    union, win = data["union"], WINDOW_DAYS * 24
    win_old, win_new = [], []
    for lo in range(0, len(union) - win + 1, STEP_DAYS * 24):
        hi = lo + win
        run = make_runner(base_cfg, data, lo, hi, COST_MULT)
        wl = daily_worst_loss(union[lo:hi], run({s: c["w"][lo:hi] for s, c in data["coins"].items()}), initial)
        win_old.append(int((wl > old).sum()))
        win_new.append(int((wl > new).sum()))
    return {
        "days": n,
        "close_to_close_limit": old,
        "hourly_limit": new,
        "hourly_limit_ci95": [float(x) for x in np.quantile(boot, [0.025, 0.975])],
        "fires_per_year_old": float((loss > old).sum() * 365.0 / n),
        "fires_per_year_new": float((loss > new).sum() * 365.0 / n),
        "worst_days": [float(x) for x in np.sort(loss)[::-1][:20]],
        "n_windows": len(win_old),
        "window_mean_old": float(np.mean(win_old)),
        "window_mean_new": float(np.mean(win_new)),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--signals", default="donchian_v21,sma_v21")
    ap.add_argument("--part", default="0/1", help="k/m: run every m-th window starting at k (for parallel runs)")
    ap.add_argument("--json", default=None)
    ap.add_argument("--limit", type=int, default=None, help="smoke test: only the first N windows of this part")
    ap.add_argument("--merge", nargs="*", default=None, help="merge JSON files from parallel parts and print the summary")
    ap.add_argument("--tier2", action="store_true", help="T1b: only recalibrate tier 2 on the hourly measure")
    args = ap.parse_args()
    if args.merge:
        merged: dict[str, Any] = {}
        for path in args.merge:
            with open(path, encoding="utf-8") as f:
                part = json.load(f)
            for sid, v in part.items():
                if sid not in merged:
                    merged[sid] = {"thresholds": v["thresholds"], "rows": []}
                merged[sid]["rows"].extend(v["rows"])
        for sid, v in merged.items():
            v["rows"].sort(key=lambda r: r["start"])
            v["summary"] = summarise(v["rows"])
        print(json.dumps({s: v["summary"] | {"thresholds": v["thresholds"]} for s, v in merged.items()}, indent=1))
        return 0
    k, m = (int(x) for x in args.part.split("/"))

    risk_cfg = risk.load_risk_config(RISK_CONFIG)
    base_cfg = risk.load_base_config(risk_cfg, RISK_CONFIG)
    wanted = [s.strip() for s in args.signals.split(",") if s.strip()]
    results: dict[str, Any] = {}
    for sig_entry in risk_cfg["signals"]:
        sid = str(sig_entry["id"])
        if sid not in wanted:
            continue
        data = build(risk_cfg, base_cfg, sig_entry)
        thr = thresholds(risk_cfg, base_cfg, sig_entry, data)
        if args.tier2:
            print(json.dumps({sid: tier2_recalibrate(base_cfg, data, thr["daily"])}, indent=1), flush=True)
            continue
        rows = simulate_signal(base_cfg, data, thr, (k, m), args.limit)
        results[sid] = {"thresholds": thr, "rows": rows, "summary": summarise(rows)}
        print(f"{sid}: thresholds {thr}, windows {len(rows)}", file=sys.stderr)
    if args.tier2:
        return 0
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1, default=str)
    else:
        print(json.dumps({s: v["summary"] | {"thresholds": v["thresholds"]} for s, v in results.items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
