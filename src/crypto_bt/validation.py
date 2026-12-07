"""Validation checks, robustness diagnostics, statistical inference, and Spec Section 10 criteria."""

from __future__ import annotations

from collections.abc import Callable
import itertools
import json
import math
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd

from crypto_bt import engine, metrics, portfolio, trials
from crypto_bt.strategies import STRATEGIES

EULER_GAMMA = 0.5772156649
_STD_NORMAL = NormalDist(0.0, 1.0)

DEFAULT_VALIDATION_CFG: dict[str, Any] = {
    "seed": 42,
    "random_runs": 1000,
    "cost_multipliers": [0, 1, 2, 3],
    "param_shift": 0.2,
    "circuit_breaker_thresholds": [0.20, 0.30, 0.40],
    "min_round_trips": 30,
    "min_coins_pass": 3,
    "min_trades_inference": 0,
    "min_trades_select": 0,
    "bootstrap_runs": 2000,
    "bootstrap_mean_block": 20,
    "pbo_blocks": 16,
    "dsr_threshold": 0.95,
    "selection_split": "train",
}

VERDICT_NOTE = (
    "Only the Test split gives the final verdict (Holdout uses the SPEC 8.1.2 gate; "
    "train and validation split results are diagnostic only)."
)


def format_suspicious(flag: Any) -> str:
    """Render the random-walk control flag: None means fewer than 3 runs."""
    if flag is None:
        return "n/a (n<3)"
    return "YES" if flag else "NO"


def sanitize_json(obj: Any) -> Any:
    """Recursively convert numpy types and replace NaN/Inf floats with None."""
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        val = float(obj)
        return val if math.isfinite(val) else None
    if isinstance(obj, np.ndarray):
        return [sanitize_json(x) for x in obj.tolist()]
    if isinstance(obj, dict):
        return {str(k): sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_json(x) for x in obj]
    return obj


def _is_finite_num(val: Any) -> bool:
    if val is None or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except (TypeError, ValueError):
        return False


def _equity_return_and_sharpe(
    eq: np.ndarray,
    initial: float,
    periods_per_year: float = 365.0,
) -> tuple[float | None, float | None]:
    """Compute net total return and annualised Sharpe (sqrt(periods_per_year), ddof=1) from equity array."""
    n = len(eq)
    if n == 0 or initial <= 0.0:
        return None, None

    total_return = float(eq[-1] / initial - 1.0)
    sharpe: float | None = None
    if n >= 3:
        prev = eq[:-1]
        curr = eq[1:]
        with np.errstate(divide="ignore", invalid="ignore"):
            r = np.where(prev != 0.0, curr / prev - 1.0, np.nan)
        r = r[np.isfinite(r)]
        if len(r) >= 2:
            std_r = float(np.std(r, ddof=1))
            if std_r > 0.0 and math.isfinite(std_r):
                val = float(np.sqrt(float(periods_per_year)) * float(np.mean(r)) / std_r)
                if math.isfinite(val):
                    sharpe = val

    return total_return, sharpe


def random_signals(
    signal: np.ndarray,
    n_runs: int,
    rng: Any,
) -> list[np.ndarray]:
    """Generate random signals preserving trade count (1-runs) and exposure (1-count).

    The engine never executes ``signal[-1]``, so permutations operate on ``s = signal[:-1]``:
    run lengths of 1-runs and 0-runs are shuffled separately and rebuilt alternating from
    ``s[0]``, then ``signal[-1]`` is appended unchanged.
    """
    sig = np.asarray(signal, dtype=np.int64)
    if sig.ndim != 1:
        raise ValueError("signal must be a 1D array")
    if n_runs < 0:
        raise ValueError("n_runs must be non-negative")
    if len(sig) > 0 and not np.all((sig == 0) | (sig == 1)):
        raise ValueError("signal must contain only 0 and 1")

    if rng is None or isinstance(rng, (int, np.integer)):
        rng = np.random.default_rng(rng)

    if len(sig) <= 1:
        return [sig.copy() for _ in range(n_runs)]

    s = sig[:-1]
    last = sig[-1]
    if not np.any(s == 1) or not np.any(s == 0):
        return [sig.copy() for _ in range(n_runs)]

    change_idx = np.flatnonzero(s[1:] != s[:-1]) + 1
    starts = np.concatenate(([0], change_idx))
    ends = np.concatenate((change_idx, [len(s)]))
    run_lengths = ends - starts
    run_values = s[starts]
    start_state = int(run_values[0])

    runs_0 = run_lengths[run_values == 0]
    runs_1 = run_lengths[run_values == 1]
    k = len(run_lengths)
    n = len(sig)

    results: list[np.ndarray] = []
    for _ in range(n_runs):
        perm_0 = rng.permutation(runs_0)
        perm_1 = rng.permutation(runs_1)
        new_lengths = np.empty(k, dtype=np.int64)
        if start_state == 0:
            new_lengths[0::2] = perm_0
            new_lengths[1::2] = perm_1
        else:
            new_lengths[0::2] = perm_1
            new_lengths[1::2] = perm_0

        out = np.empty(n, dtype=np.int64)
        out[:-1] = np.repeat(run_values, new_lengths)
        out[-1] = last
        results.append(out)

    return results


def random_baseline(
    open_: np.ndarray,
    close: np.ndarray,
    signal: np.ndarray,
    fee: float,
    slippage: float,
    initial: float,
    n_runs: int,
    rng: Any,
    periods_per_year: float = 365.0,
) -> dict[str, Any]:
    """Run the engine on random signals and compare the strategy against the distribution."""
    strat_eq, _ = engine.run(open_, close, signal, fee=fee, slippage=slippage, initial=initial)
    strat_return, strat_sharpe = _equity_return_and_sharpe(
        strat_eq, initial, periods_per_year=periods_per_year
    )

    rand_sigs = random_signals(signal, n_runs, rng)
    returns_list: list[float] = []
    sharpes_list: list[float] = []

    for rsig in rand_sigs:
        eq, _ = engine.run(open_, close, rsig, fee=fee, slippage=slippage, initial=initial)
        ret, shp = _equity_return_and_sharpe(eq, initial, periods_per_year=periods_per_year)
        if ret is not None and math.isfinite(ret):
            returns_list.append(ret)
        if shp is not None and math.isfinite(shp):
            sharpes_list.append(shp)

    returns_arr = np.asarray(returns_list, dtype=np.float64)
    sharpes_arr = np.asarray(sharpes_list, dtype=np.float64)

    median_return = float(np.median(returns_arr)) if len(returns_arr) > 0 else None
    median_sharpe = float(np.median(sharpes_arr)) if len(sharpes_arr) > 0 else None

    return_percentile = (
        float(np.mean(returns_arr < strat_return))
        if (strat_return is not None and len(returns_arr) > 0)
        else None
    )
    sharpe_percentile = (
        float(np.mean(sharpes_arr < strat_sharpe))
        if (strat_sharpe is not None and len(sharpes_arr) > 0)
        else None
    )

    return {
        "n_runs": int(n_runs),
        "n_valid_sharpe": int(len(sharpes_arr)),
        "strategy_return": strat_return,
        "strategy_sharpe": strat_sharpe,
        "returns": returns_arr,
        "sharpes": sharpes_arr,
        "median_return": median_return,
        "median_sharpe": median_sharpe,
        "return_percentile": return_percentile,
        "sharpe_percentile": sharpe_percentile,
    }


def break_even_multiplier_from_fn(
    return_fn: Callable[[float], float],
    fee: float,
    slippage: float,
    n_iter: int = 60,
) -> dict[str, Any]:
    """Bisect cost multiplier m on (m*fee, m*slippage) where return_fn(m) == 0.

    Upper bound is ``m_max = 0.5 / max(fee, slippage)`` (or ``None`` if both
    fee and slippage are 0). Returns a dict with keys:
      - ``status``: ``"unprofitable_at_zero_cost"`` | ``"break_even"`` | ``"above_max"``
      - ``multiplier``: float for ``"break_even"``, else ``None``
      - ``m_max``: float upper bound, or ``None`` when there are no costs to scale
    """
    fee_f = float(fee)
    slip_f = float(slippage)
    if fee_f < 0.0 or slip_f < 0.0:
        raise ValueError("fee and slippage must be non-negative")

    max_cost = max(fee_f, slip_f)
    m_max: float | None = (0.5 / max_cost) if max_cost > 0.0 else None

    ret_0 = float(return_fn(0.0))
    if not math.isfinite(ret_0) or ret_0 <= 0.0:
        return {
            "status": "unprofitable_at_zero_cost",
            "multiplier": None,
            "m_max": m_max,
        }

    if m_max is None:
        return {
            "status": "above_max",
            "multiplier": None,
            "m_max": None,
        }

    ret_hi = float(return_fn(m_max))
    if math.isfinite(ret_hi) and ret_hi > 0.0:
        return {
            "status": "above_max",
            "multiplier": None,
            "m_max": m_max,
        }

    lo = 0.0
    hi = m_max
    for _ in range(n_iter):
        mid = 0.5 * (lo + hi)
        if float(return_fn(mid)) > 0.0:
            lo = mid
        else:
            hi = mid
    return {
        "status": "break_even",
        "multiplier": float(0.5 * (lo + hi)),
        "m_max": m_max,
    }


def break_even_multiplier(
    open_: np.ndarray,
    close: np.ndarray,
    signal: np.ndarray,
    fee: float,
    slippage: float,
    initial: float,
) -> dict[str, Any]:
    """Bisect cost multiplier m so single-asset net total return equals 0 (60 iterations)."""
    open_arr = np.asarray(open_, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    sig_arr = np.asarray(signal, dtype=np.int64)

    def _net_return(m: float) -> float:
        eq, _ = engine.run(
            open_arr,
            close_arr,
            sig_arr,
            fee=m * float(fee),
            slippage=m * float(slippage),
            initial=float(initial),
        )
        if len(eq) == 0:
            return 0.0
        return float(eq[-1] / float(initial) - 1.0)

    return break_even_multiplier_from_fn(_net_return, fee=fee, slippage=slippage, n_iter=60)


def param_neighbours(
    strategy: str,
    params: dict[str, Any] | None,
    shift: float,
    grid: dict[str, Any] | list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Generate +/-shift single-parameter neighbours (or grid-adjacent neighbours for ml_walkforward)."""
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy {strategy!r}")
    if shift < 0.0:
        raise ValueError("shift must be non-negative")
    if strategy == "buy_hold" or not params:
        return []

    strategy_fn = STRATEGIES[strategy]
    empty_df = pd.DataFrame(
        {
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
        }
    )

    if strategy == "ml_walkforward":
        if grid is None:
            return []
        axes = ("H", "p_in", "p_out")
        seen_ml: set[str] = {json.dumps(params, sort_keys=True, separators=(",", ":"))}
        neighbours_ml: list[dict[str, Any]] = []
        if isinstance(grid, dict):
            models_spec = grid.get("model")
            if models_spec is not None:
                allowed_models = (
                    list(models_spec)
                    if isinstance(models_spec, (list, tuple))
                    else [models_spec]
                )
                if params.get("model") not in allowed_models:
                    return []
            for ax in axes:
                if ax not in params or ax not in grid:
                    continue
                raw_vals = grid[ax]
                vals_list = list(raw_vals) if isinstance(raw_vals, (list, tuple)) else [raw_vals]
                uniq_by_num: dict[float, Any] = {}
                for v in vals_list:
                    if isinstance(v, bool) or not isinstance(
                        v, (int, float, np.integer, np.floating)
                    ):
                        continue
                    uniq_by_num[float(v)] = v
                sorted_nums = sorted(uniq_by_num.keys())
                cur_num = float(params[ax])
                lower = [
                    x
                    for x in sorted_nums
                    if x < cur_num and not math.isclose(x, cur_num, rel_tol=1e-9, abs_tol=1e-12)
                ]
                upper = [
                    x
                    for x in sorted_nums
                    if x > cur_num and not math.isclose(x, cur_num, rel_tol=1e-9, abs_tol=1e-12)
                ]
                adj_vals: list[Any] = []
                if lower:
                    adj_vals.append(uniq_by_num[lower[-1]])
                if upper:
                    adj_vals.append(uniq_by_num[upper[0]])
                for new_val in adj_vals:
                    cand = dict(params)
                    cand[ax] = new_val
                    canon = json.dumps(cand, sort_keys=True, separators=(",", ":"))
                    if canon in seen_ml:
                        continue
                    try:
                        strategy_fn(empty_df, **cand)
                    except ValueError:
                        continue
                    seen_ml.add(canon)
                    neighbours_ml.append(cand)
        else:
            grid_list = [dict(g) for g in grid if isinstance(g, dict)]
            cur_model = params.get("model")
            for ax in axes:
                if ax not in params:
                    continue
                other_axes = [a for a in axes if a != ax]
                cur_num = float(params[ax])
                cand_by_num: dict[float, dict[str, Any]] = {}
                for g in grid_list:
                    if g.get("model") != cur_model or ax not in g:
                        continue
                    match_others = True
                    for oa in other_axes:
                        if oa in params or oa in g:
                            if oa not in params or oa not in g:
                                match_others = False
                                break
                            if not math.isclose(
                                float(g[oa]), float(params[oa]), rel_tol=1e-9, abs_tol=1e-12
                            ):
                                match_others = False
                                break
                    if not match_others:
                        continue
                    extra_ok = True
                    for k in set(params.keys()) & set(g.keys()):
                        if k in axes or k == "model":
                            continue
                        if g[k] != params[k]:
                            extra_ok = False
                            break
                    if not extra_ok:
                        continue
                    v = g[ax]
                    if isinstance(v, bool) or not isinstance(
                        v, (int, float, np.integer, np.floating)
                    ):
                        continue
                    cand_by_num[float(v)] = g
                sorted_nums = sorted(cand_by_num.keys())
                lower = [
                    x
                    for x in sorted_nums
                    if x < cur_num and not math.isclose(x, cur_num, rel_tol=1e-9, abs_tol=1e-12)
                ]
                upper = [
                    x
                    for x in sorted_nums
                    if x > cur_num and not math.isclose(x, cur_num, rel_tol=1e-9, abs_tol=1e-12)
                ]
                targets = ([lower[-1]] if lower else []) + ([upper[0]] if upper else [])
                for target in targets:
                    cand = dict(cand_by_num[target])
                    canon = json.dumps(cand, sort_keys=True, separators=(",", ":"))
                    if canon in seen_ml:
                        continue
                    try:
                        strategy_fn(empty_df, **cand)
                    except ValueError:
                        continue
                    seen_ml.add(canon)
                    neighbours_ml.append(cand)
        return neighbours_ml

    seen: set[str] = {json.dumps(params, sort_keys=True, separators=(",", ":"))}
    neighbours: list[dict[str, Any]] = []

    for key, val in params.items():
        if isinstance(val, bool) or not isinstance(val, (int, float, np.integer, np.floating)):
            continue
        is_int = isinstance(val, (int, np.integer))
        base_num = int(val) if is_int else float(val)

        if is_int:
            typed_candidates: list[int | float] = [
                int(round(base_num * (1.0 - float(shift)))),
                int(round(base_num * (1.0 + float(shift)))),
            ]
        else:
            typed_candidates = [
                round(base_num * (1.0 - float(shift)), 6),
                round(base_num * (1.0 + float(shift)), 6),
            ]

        for new_val in typed_candidates:
            if new_val <= 0 or new_val == base_num:
                continue
            cand = dict(params)
            cand[key] = new_val
            canon = json.dumps(cand, sort_keys=True, separators=(",", ":"))
            if canon in seen:
                continue
            try:
                strategy_fn(empty_df, **cand)
            except ValueError:
                continue
            seen.add(canon)
            neighbours.append(cand)

    return neighbours


def collapsed(
    base_metrics: dict[str, Any],
    neighbour_metrics_list: list[dict[str, Any]],
) -> bool:
    """Return True if parameter neighbours collapse relative to base_metrics.

    Definition (SPEC section 10 v1.1):
    Empty neighbour list -> False. Otherwise collapsed if either:
      (a) strictly more than half of neighbours (``2 * bad > n``) have
          ``total_return <= 0`` or non-finite; OR
      (b) ``base_metrics["sharpe"]`` is finite and ``> 0``, and the median of
          the finite neighbour sharpes is ``< 0.5 * base_sharpe`` (if there are
          no finite neighbour sharpes, rule (b) does not apply).
    """
    if not neighbour_metrics_list:
        return False

    n = len(neighbour_metrics_list)
    bad = sum(
        1
        for nm in neighbour_metrics_list
        if not _is_finite_num(nm.get("total_return")) or float(nm["total_return"]) <= 0.0
    )
    if 2 * bad > n:
        return True

    base_sharpe = base_metrics.get("sharpe")
    if _is_finite_num(base_sharpe) and float(base_sharpe) > 0.0:
        finite_sharpes = [
            float(nm["sharpe"])
            for nm in neighbour_metrics_list
            if _is_finite_num(nm.get("sharpe"))
        ]
        if finite_sharpes and float(np.median(finite_sharpes)) < 0.5 * float(base_sharpe):
            return True

    return False


def coin_contribution(
    symbol_equities: dict[str, pd.Series],
    bh_symbol_equities: dict[str, pd.Series],
    initial: float,
    periods_per_year: float = 365.0,
) -> dict[str, Any]:
    """Compute per-coin PnL, return contribution, and leave-one-out metrics.

    For each coin:
      - ``pnl`` = final equity - ``initial``
      - ``return_contribution`` = ``pnl / (initial * n_coins)`` (fraction on the
        same scale as ``total_return``; sums across coins to portfolio total return)
      - ``best`` = True for the coin with the largest strategy ``pnl``
      - ``leave_one_out`` (computed only when ``n_coins >= 2``, else ``None``):
        combined portfolio ``total_return`` and ``sharpe`` without that coin, for
        both strategy and buy & hold (with ``initial = initial * (n_coins - 1)``).
    """
    symbols = list(symbol_equities.keys())
    n_coins = len(symbols)
    init_val = float(initial)
    if n_coins == 0 or init_val <= 0.0:
        return {
            "per_coin": {},
            "best_coin": None,
            "n_coins": n_coins,
        }

    port_initial = init_val * n_coins
    pnls: dict[str, float] = {}
    for sym in symbols:
        eq = symbol_equities[sym]
        final_eq = float(eq.iloc[-1]) if not eq.empty else init_val
        pnls[sym] = final_eq - init_val

    best_sym = max(symbols, key=lambda s: pnls[s])

    per_coin: dict[str, dict[str, Any]] = {}
    for sym in symbols:
        pnl = pnls[sym]
        ret_contrib = float(pnl / port_initial)

        loo: dict[str, dict[str, float | None]] | None = None
        if n_coins >= 2:
            loo_initial = init_val * (n_coins - 1)
            other_strat = {s: symbol_equities[s] for s in symbols if s != sym}
            loo_strat_eq = portfolio.combine(other_strat, initial=init_val)
            loo_strat_m = metrics.compute(
                loo_strat_eq, [], initial=loo_initial, periods_per_year=periods_per_year
            )

            other_bh = {
                s: bh_symbol_equities[s]
                for s in symbols
                if s != sym and s in bh_symbol_equities
            }
            if other_bh:
                loo_bh_eq = portfolio.combine(other_bh, initial=init_val)
                loo_bh_m = metrics.compute(
                    loo_bh_eq,
                    [],
                    initial=init_val * len(other_bh),
                    periods_per_year=periods_per_year,
                )
                loo_bh = {
                    "total_return": loo_bh_m["total_return"],
                    "sharpe": loo_bh_m["sharpe"],
                }
            else:
                loo_bh = {"total_return": None, "sharpe": None}

            loo = {
                "strategy": {
                    "total_return": loo_strat_m["total_return"],
                    "sharpe": loo_strat_m["sharpe"],
                },
                "buy_hold": loo_bh,
            }

        per_coin[sym] = {
            "pnl": float(pnl),
            "return_contribution": ret_contrib,
            "best": sym == best_sym,
            "leave_one_out": loo,
        }

    return {
        "per_coin": per_coin,
        "best_coin": best_sym,
        "n_coins": n_coins,
    }


def yearly_table(
    equity: pd.Series,
    trades: list[dict[str, Any]],
    initial: float,
) -> list[dict[str, Any]]:
    """Compute per-calendar-year return, within-year max drawdown, and round-trip count.

    Each year's return and drawdown peak are anchored on the previous year's last equity
    (first year anchored on ``initial``), with peak reset at the start of every year.
    """
    if equity.empty:
        return []

    eq = equity.astype("float64")
    idx = eq.index
    if not isinstance(idx, pd.DatetimeIndex):
        idx = pd.to_datetime(idx)
        eq = pd.Series(eq.to_numpy(dtype=np.float64), index=idx, name=eq.name)

    sells_by_year: dict[int, int] = {}
    for trade in trades:
        if trade.get("side") != "sell":
            continue
        if trade.get("date") is not None:
            yr = int(pd.Timestamp(trade["date"]).year)
        elif trade.get("index") is not None:
            t_idx = int(trade["index"])
            if 0 <= t_idx < len(idx):
                yr = int(idx[t_idx].year)
            else:
                continue
        else:
            continue
        sells_by_year[yr] = sells_by_year.get(yr, 0) + 1

    rows: list[dict[str, Any]] = []
    anchor = float(initial)
    for year, grp in eq.groupby(idx.year, sort=True):
        vals = grp.to_numpy(dtype=np.float64)
        year_end = float(vals[-1])
        year_return = float(year_end / anchor - 1.0) if anchor > 0.0 else None

        path = np.concatenate(([anchor], vals))
        running_peak = np.maximum.accumulate(path)
        with np.errstate(divide="ignore", invalid="ignore"):
            dd = np.where(running_peak > 0.0, path / running_peak - 1.0, 0.0)
        max_dd = float(np.min(dd))

        yr_int = int(year)
        rows.append(
            {
                "year": yr_int,
                "return": year_return,
                "max_drawdown": max_dd,
                "num_trades": int(sells_by_year.get(yr_int, 0)),
                "start_equity": float(anchor),
                "end_equity": year_end,
            }
        )
        anchor = year_end

    return rows


def _format_index_date(val: Any) -> str:
    if hasattr(val, "isoformat"):
        return str(val.isoformat())
    return str(val)


def _liquidate_at_bar(
    equity: pd.Series,
    open_arr: np.ndarray,
    close_arr: np.ndarray,
    trades: list[dict[str, Any]],
    bar_idx: int,
    fee: float,
    slippage: float,
) -> float:
    """Compute final cash if an account stops trading at the end of bar ``bar_idx``."""
    last_trade: dict[str, Any] | None = None
    last_idx = -1
    for trade in trades:
        t_idx = int(trade["index"])
        if t_idx <= bar_idx and t_idx >= last_idx:
            last_idx = t_idx
            last_trade = trade

    if last_trade is not None and last_trade.get("side") == "buy":
        qty = float(last_trade["qty"])
        if bar_idx + 1 < len(open_arr):
            raw_price = float(open_arr[bar_idx + 1])
        else:
            raw_price = float(close_arr[bar_idx])
        fill_price = raw_price * (1.0 - float(slippage))
        return float(qty * fill_price * (1.0 - float(fee)))

    return float(equity.iloc[bar_idx])


def circuit_breaker(
    equity: pd.Series,
    open_: np.ndarray | pd.Series,
    close: np.ndarray | pd.Series,
    trades: list[dict[str, Any]],
    fee: float,
    slippage: float,
    threshold: float,
) -> dict[str, Any]:
    """Simulate a drawdown circuit breaker on one asset (reference only).

    Triggers on the first day t where equity[t] / running_peak[t] - 1 <= -threshold.
    If holding a position at t, liquidates at open[t+1] (or close[t] on the last bar)
    with slippage and fee, then stays in cash until the end.
    """
    th = float(threshold)
    if th <= 0.0:
        raise ValueError("threshold must be positive")
    if equity.empty:
        return {
            "threshold": th,
            "triggered": False,
            "trigger_date": None,
            "final_equity_with_breaker": None,
            "final_equity_without": None,
        }

    open_arr = np.asarray(open_, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    eq_arr = equity.to_numpy(dtype=np.float64)
    if not (len(eq_arr) == len(open_arr) == len(close_arr)):
        raise ValueError("equity, open_, and close must have equal length")

    final_without = float(eq_arr[-1])
    running_peak = np.maximum.accumulate(eq_arr)
    with np.errstate(divide="ignore", invalid="ignore"):
        dd = np.where(running_peak > 0.0, eq_arr / running_peak - 1.0, 0.0)

    # Small epsilon avoids IEEE-754 miss on exact thresholds such as 0.8 - 1.0 > -0.2.
    hits = np.flatnonzero(dd <= -th + 1e-12)
    if len(hits) == 0:
        return {
            "threshold": th,
            "triggered": False,
            "trigger_date": None,
            "final_equity_with_breaker": final_without,
            "final_equity_without": final_without,
        }

    t = int(hits[0])
    final_with = _liquidate_at_bar(
        equity=equity,
        open_arr=open_arr,
        close_arr=close_arr,
        trades=trades,
        bar_idx=t,
        fee=fee,
        slippage=slippage,
    )
    return {
        "threshold": th,
        "triggered": True,
        "trigger_date": _format_index_date(equity.index[t]),
        "final_equity_with_breaker": final_with,
        "final_equity_without": final_without,
    }


def portfolio_circuit_breaker(
    portfolio_equity: pd.Series,
    symbol_equities: dict[str, pd.Series],
    symbol_opens: dict[str, np.ndarray | pd.Series],
    symbol_closes: dict[str, np.ndarray | pd.Series],
    symbol_trades: dict[str, list[dict[str, Any]]],
    fee: float,
    slippage: float,
    threshold: float,
    initial: float | None = None,
) -> dict[str, Any]:
    """Simulate a drawdown circuit breaker on the combined portfolio equity.

    Triggers on the first day where combined portfolio drawdown <= -threshold.
    On trigger, every coin holding a position sells at its own next open (or its
    last close if on its final bar); coins in cash (or not yet started) stay in cash.
    """
    th = float(threshold)
    if th <= 0.0:
        raise ValueError("threshold must be positive")
    if portfolio_equity.empty:
        return {
            "threshold": th,
            "triggered": False,
            "trigger_date": None,
            "final_equity_with_breaker": None,
            "final_equity_without": None,
        }

    eq_arr = portfolio_equity.to_numpy(dtype=np.float64)
    final_without = float(eq_arr[-1])
    running_peak = np.maximum.accumulate(eq_arr)
    with np.errstate(divide="ignore", invalid="ignore"):
        dd = np.where(running_peak > 0.0, eq_arr / running_peak - 1.0, 0.0)

    hits = np.flatnonzero(dd <= -th + 1e-12)
    if len(hits) == 0:
        return {
            "threshold": th,
            "triggered": False,
            "trigger_date": None,
            "final_equity_with_breaker": final_without,
            "final_equity_without": final_without,
        }

    t_port = int(hits[0])
    trigger_ts = portfolio_equity.index[t_port]

    total_final = 0.0
    for sym, sym_eq in symbol_equities.items():
        if sym_eq.empty:
            total_final += float(initial) if initial is not None else 0.0
            continue
        if trigger_ts < sym_eq.index[0]:
            total_final += float(initial) if initial is not None else float(sym_eq.iloc[0])
            continue

        t_sym = int(sym_eq.index.searchsorted(trigger_ts, side="right")) - 1
        open_arr = np.asarray(symbol_opens[sym], dtype=np.float64)
        close_arr = np.asarray(symbol_closes[sym], dtype=np.float64)
        total_final += _liquidate_at_bar(
            equity=sym_eq,
            open_arr=open_arr,
            close_arr=close_arr,
            trades=symbol_trades[sym],
            bar_idx=t_sym,
            fee=fee,
            slippage=slippage,
        )

    return {
        "threshold": th,
        "triggered": True,
        "trigger_date": _format_index_date(trigger_ts),
        "final_equity_with_breaker": float(total_final),
        "final_equity_without": final_without,
    }


def _check_c1_c3(m: dict[str, Any], bh_m: dict[str, Any]) -> tuple[bool, bool, bool]:
    tr = m.get("total_return")
    c1 = _is_finite_num(tr) and float(tr) > 0.0

    sharpe = m.get("sharpe")
    bh_sharpe = bh_m.get("sharpe")
    sharpe_better = (
        _is_finite_num(sharpe)
        and _is_finite_num(bh_sharpe)
        and float(sharpe) > float(bh_sharpe)
    )

    calmar = m.get("calmar")
    bh_calmar = bh_m.get("calmar")
    calmar_better = (
        _is_finite_num(calmar)
        and _is_finite_num(bh_calmar)
        and float(calmar) > float(bh_calmar)
    )
    c2 = sharpe_better or calmar_better

    mdd = m.get("max_drawdown")
    bh_mdd = bh_m.get("max_drawdown")
    c3 = _is_finite_num(mdd) and _is_finite_num(bh_mdd) and float(mdd) >= float(bh_mdd)

    return c1, c2, c3


def holdout_gate(
    portfolio: dict[str, Any],
    bh_portfolio: dict[str, Any],
    return_2x_portfolio: float | None,
    coin_contrib: dict[str, Any],
    min_round_trips: int,
    max_coin_share: float = 0.7,
) -> dict[str, Any]:
    """Evaluate SPEC 8.1.2 elimination gate for short Holdout / Forward splits."""
    tr = portfolio.get("total_return")
    h1 = _is_finite_num(tr) and float(tr) > 0.0

    mdd = portfolio.get("max_drawdown")
    bh_mdd = bh_portfolio.get("max_drawdown")
    h2 = _is_finite_num(mdd) and _is_finite_num(bh_mdd) and float(mdd) >= float(bh_mdd)

    h3 = _is_finite_num(return_2x_portfolio) and float(return_2x_portfolio) > 0.0

    per_coin = (coin_contrib or {}).get("per_coin") or {}
    pos_pnls = [
        float(entry["pnl"])
        for entry in per_coin.values()
        if isinstance(entry, dict) and _is_finite_num(entry.get("pnl")) and float(entry["pnl"]) > 0.0
    ]
    pos_sum = float(sum(pos_pnls))
    best_coin_share: float | None = (
        float(max(pos_pnls) / pos_sum) if (pos_pnls and pos_sum > 0.0) else None
    )
    max_share_f = float(max_coin_share)
    h4 = bool(
        h1
        and best_coin_share is not None
        and math.isfinite(best_coin_share)
        and best_coin_share <= max_share_f
    )

    checks = {
        "h1": h1,
        "h2": h2,
        "h3": h3,
        "h4": h4,
    }
    passed = all(checks.values())
    verdict = "not eliminated" if passed else "eliminated"

    nt = portfolio.get("num_trades")
    num_trades = int(nt) if nt is not None else 0
    min_rt = int(min_round_trips)
    low_sample_warning = num_trades < min_rt

    return {
        "checks": checks,
        "passed": passed,
        "verdict": verdict,
        "best_coin_share": best_coin_share,
        "max_coin_share": max_share_f,
        "num_trades": num_trades,
        "min_round_trips": min_rt,
        "low_sample_warning": low_sample_warning,
        "note": "Passing this gate means 'not eliminated yet', not evidence.",
    }


def criteria(
    per_coin: dict[str, dict[str, Any]],
    bh_per_coin: dict[str, dict[str, Any]],
    portfolio: dict[str, Any],
    bh_portfolio: dict[str, Any],
    cfg: dict[str, Any],
    split_name: str | None = None,
    statistics: dict[str, Any] | None = None,
    holdout_gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate Spec Section 10 v1.1 pass criteria per coin and overall.

    Per-coin checks are c1, c2, c3, c5, c6, c7 (with ``num_trades`` and
    ``low_sample_warning`` reported alongside). Portfolio checks are
    c1, c2, c3, c4 where c4 requires portfolio ``num_trades >= min_round_trips``.
    If portfolio c4 fails, the overall verdict is ``"insufficient sample"``.

    Each ``per_coin[sym]`` entry contains:
      - ``metrics`` (or metric fields directly): base x1 metrics dict
      - ``return_2x`` (or ``metrics_2x`` dict): net total return at 2x costs
      - ``collapsed``: bool from parameter sensitivity
      - ``random_baseline``: dict with ``median_return`` and ``median_sharpe``
    """
    val_cfg = cfg.get("validation", cfg) if isinstance(cfg, dict) else {}
    min_round_trips = int(val_cfg.get("min_round_trips", DEFAULT_VALIDATION_CFG["min_round_trips"]))
    min_coins_pass = int(val_cfg.get("min_coins_pass", DEFAULT_VALIDATION_CFG["min_coins_pass"]))
    dsr_threshold = float(val_cfg.get("dsr_threshold", DEFAULT_VALIDATION_CFG["dsr_threshold"]))

    coin_results: dict[str, dict[str, Any]] = {}
    for sym, entry in per_coin.items():
        m = entry["metrics"] if "metrics" in entry else entry
        bh_m = bh_per_coin[sym]

        c1, c2, c3 = _check_c1_c3(m, bh_m)

        nt = m.get("num_trades")
        num_trades = int(nt) if nt is not None else 0
        low_sample_warning = num_trades < min_round_trips

        if "return_2x" in entry:
            ret_2x = entry["return_2x"]
        elif "metrics_2x" in entry and isinstance(entry["metrics_2x"], dict):
            ret_2x = entry["metrics_2x"].get("total_return")
        else:
            ret_2x = None
        c5 = _is_finite_num(ret_2x) and float(ret_2x) > 0.0

        c6 = not bool(entry.get("collapsed", False))

        rb = entry.get("random_baseline") or {}
        med_ret = rb.get("median_return")
        med_sharpe = rb.get("median_sharpe")
        tr = m.get("total_return")
        sharpe = m.get("sharpe")
        c7_ret = _is_finite_num(tr) and _is_finite_num(med_ret) and float(tr) >= float(med_ret)
        c7_shp = (
            _is_finite_num(sharpe)
            and _is_finite_num(med_sharpe)
            and float(sharpe) >= float(med_sharpe)
        )
        c7 = c7_ret and c7_shp

        checks = {
            "c1": c1,
            "c2": c2,
            "c3": c3,
            "c5": c5,
            "c6": c6,
            "c7": c7,
        }
        passed = all(checks.values())
        status = "pass" if passed else "fail"

        coin_results[sym] = {
            "checks": checks,
            "num_trades": num_trades,
            "low_sample_warning": low_sample_warning,
            "status": status,
            "passed": passed,
        }

    port_c1, port_c2, port_c3 = _check_c1_c3(portfolio, bh_portfolio)
    port_nt = portfolio.get("num_trades")
    port_num_trades = int(port_nt) if port_nt is not None else 0
    port_c4 = port_num_trades >= min_round_trips
    port_passed = port_c1 and port_c2 and port_c3 and port_c4

    coins_passing = sum(1 for r in coin_results.values() if r["passed"])
    total_coins = len(coin_results)
    worth_further_study = (coins_passing >= min_coins_pass) and port_passed
    if not port_c4:
        verdict = "insufficient sample"
    elif worth_further_study:
        verdict = "worth further study"
    else:
        verdict = "does not pass"

    if isinstance(statistics, dict) and statistics.get("statistical_tier") is not None:
        stat_tier = str(statistics["statistical_tier"])
    elif isinstance(statistics, dict):
        if statistics.get("excluded_from_inference"):
            stat_tier = "not enough evidence"
        else:
            stat_tier = compute_statistical_tier(
                statistics.get("bootstrap"),
                statistics.get("deflated_sharpe"),
                dsr_threshold=dsr_threshold,
            )
    else:
        stat_tier = "not enough evidence"

    result: dict[str, Any] = {
        "criteria_version": "v1.1",
        "per_coin": coin_results,
        "portfolio": {
            "checks": {"c1": port_c1, "c2": port_c2, "c3": port_c3, "c4": port_c4},
            "num_trades": port_num_trades,
            "passed": port_passed,
        },
        "coins_passing": coins_passing,
        "total_coins": total_coins,
        "min_coins_pass": min_coins_pass,
        "min_round_trips": min_round_trips,
        "worth_further_study": worth_further_study,
        "verdict": verdict,
        "statistical_tier": stat_tier,
        "verdict_note": VERDICT_NOTE,
        "is_final_verdict": (
            split_name in ("test", "holdout")
        ) if split_name is not None else None,
    }
    if split_name == "holdout" and holdout_gate is not None:
        result["holdout_gate"] = holdout_gate
        result["verdict"] = str(holdout_gate["verdict"])
    return result


def ml_criteria(
    criteria_result: dict[str, Any],
    symbol_metrics: dict[str, dict[str, Any]],
    portfolio_metrics: dict[str, Any],
    bh_symbol_metrics: dict[str, dict[str, Any]],
    bh_portfolio_metrics: dict[str, Any],
    statistics: dict[str, Any] | None = None,
    controls: dict[str, Any] | None = None,
    controls_path: str | None = None,
    max_trades_per_coin_year: float = 60.0,
) -> dict[str, Any]:
    """Evaluate SPEC 17.6 ML criteria block (m1, m2, m3, m5) and exposure vs B&H."""
    m1 = bool(criteria_result.get("worth_further_study") is True)

    bc = (statistics or {}).get("baseline_comparison")
    m2: bool | None = bool(bc.get("m2") is True) if isinstance(bc, dict) else None

    m3: bool | str = "not run"
    controls_summary: dict[str, Any] | None = None
    if isinstance(controls, dict):
        shuf = controls.get("shuffle")
        rw = controls.get("random_walk")
        if isinstance(shuf, dict) and shuf.get("m3") is not None:
            m3 = bool(shuf["m3"])
        controls_summary = {
            "timestamp_utc": controls.get("timestamp_utc"),
            "shuffle": (
                {
                    "real_sharpe": shuf.get("real_sharpe"),
                    "p95_sharpe": shuf.get("p95_sharpe"),
                    "n_runs": shuf.get("n_runs"),
                    "n_zero_trade": shuf.get("n_zero_trade"),
                    "m3": shuf.get("m3"),
                }
                if isinstance(shuf, dict)
                else None
            ),
            "random_walk": (
                {
                    "mean_sharpe": rw.get("mean_sharpe"),
                    "std_sharpe": rw.get("std_sharpe"),
                    "n_runs": rw.get("n_runs"),
                    "suspicious": rw.get("suspicious"),
                }
                if isinstance(rw, dict)
                else None
            ),
        }

    max_tpy = float(max_trades_per_coin_year)
    m5_per_coin: dict[str, dict[str, Any]] = {}
    for sym, sm in symbol_metrics.items():
        tpy = sm.get("trades_per_year")
        passed_sym = _is_finite_num(tpy) and float(tpy) <= max_tpy
        m5_per_coin[sym] = {
            "trades_per_year": tpy,
            "max_trades_per_coin_year": max_tpy,
            "passed": passed_sym,
        }
    m5 = bool(m5_per_coin) and all(v["passed"] for v in m5_per_coin.values())

    exposure = {
        "per_coin": {
            sym: {
                "strategy": symbol_metrics[sym].get("exposure"),
                "buy_hold": (bh_symbol_metrics.get(sym) or {}).get("exposure"),
            }
            for sym in symbol_metrics
        },
        "portfolio": {
            "strategy": portfolio_metrics.get("exposure"),
            "buy_hold": bh_portfolio_metrics.get("exposure"),
        },
    }

    all_pass = (m1 is True) and (m2 is True) and (m3 is True) and (m5 is True)
    if all_pass:
        verdict = "worth further study (ML)"
    elif m1 is True and m2 is True and m5 is True and m3 == "not run":
        verdict = "incomplete (m3 not run)"
    else:
        verdict = "does not pass (ML)"

    return {
        "checks": {
            "m1": m1,
            "m2": m2,
            "m3": m3,
            "m5": m5,
        },
        "m5_per_coin": m5_per_coin,
        "max_trades_per_coin_year": max_tpy,
        "exposure": exposure,
        "controls_path": controls_path,
        "controls_summary": controls_summary,
        "passed": all_pass,
        "verdict": verdict,
    }


def daily_returns(equity: pd.Series) -> pd.Series:
    """Resample equity to last observation per UTC day and return simple daily returns.

    Identical to plain ``pct_change`` for 1d UTC data. Non-DatetimeIndex series
    are treated as already daily. NaN and +/-Inf returns are dropped.
    """
    eq = equity.astype("float64")
    if eq.empty:
        return pd.Series(dtype="float64", name=eq.name)
    if isinstance(eq.index, pd.DatetimeIndex):
        if eq.index.tz is None:
            eq = eq.tz_localize("UTC")
        else:
            eq = eq.tz_convert("UTC")
        eq = eq.resample("1D").last().dropna()
    return eq.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan).dropna()


def _daily_returns_series(equity: pd.Series) -> pd.Series:
    """Compute daily simple returns from an equity Series, dropping NaN/Inf."""
    return daily_returns(equity)


def _aligned_daily_returns(
    strat_equity: pd.Series,
    bh_equity: pd.Series,
) -> tuple[np.ndarray, np.ndarray]:
    """Align strategy and buy & hold daily simple returns on common dates."""
    sr = _daily_returns_series(strat_equity)
    br = _daily_returns_series(bh_equity)
    aligned = pd.concat([sr.rename("strat"), br.rename("bh")], axis=1, join="inner").dropna()
    return (
        aligned["strat"].to_numpy(dtype=np.float64),
        aligned["bh"].to_numpy(dtype=np.float64),
    )


def _annualised_sharpe_from_returns(r: np.ndarray) -> float | None:
    if len(r) < 2 or float(np.max(r)) == float(np.min(r)):
        return None
    std_r = float(np.std(r, ddof=1))
    if std_r <= 0.0 or not math.isfinite(std_r):
        return None
    val = float(math.sqrt(365.0) * float(np.mean(r)) / std_r)
    return val if math.isfinite(val) else None


def _ci_percentiles(samples: list[float]) -> tuple[float | None, float | None]:
    if not samples:
        return None, None
    arr = np.asarray(samples, dtype=np.float64)
    lo, hi = np.percentile(arr, [2.5, 97.5])
    lo_f = float(lo) if math.isfinite(float(lo)) else None
    hi_f = float(hi) if math.isfinite(float(hi)) else None
    return lo_f, hi_f


def stationary_bootstrap_indices(
    n: int,
    mean_block: float,
    rng: Any,
) -> np.ndarray:
    """Generate Politis-Romano stationary bootstrap indices of length ``n``.

    Starts at a uniform random index; at each subsequent step jumps to a new
    uniform random index with probability ``1 / mean_block``, otherwise advances
    to the next index wrapping modulo ``n``.
    """
    n_int = int(n)
    mb = float(mean_block)
    if n_int < 0:
        raise ValueError("n must be non-negative")
    if not math.isfinite(mb) or mb < 1.0:
        raise ValueError("mean_block must be finite and >= 1")
    if rng is None or isinstance(rng, (int, np.integer)):
        rng = np.random.default_rng(rng)
    if n_int == 0:
        return np.empty(0, dtype=np.int64)

    p_jump = 1.0 / mb
    jumps = rng.random(n_int) < p_jump
    jumps[0] = True
    rand_idx = rng.integers(0, n_int, size=n_int, dtype=np.int64)

    pos = np.arange(n_int, dtype=np.int64)
    last_jump = np.maximum.accumulate(np.where(jumps, pos, np.int64(0)))
    return (rand_idx[last_jump] + (pos - last_jump)) % n_int


def bootstrap_ci(
    strat_r: np.ndarray | pd.Series,
    bh_r: np.ndarray | pd.Series,
    n_boot: int,
    mean_block: float,
    rng: Any,
) -> dict[str, Any]:
    """Paired stationary bootstrap 95% CIs for Sharpe, total return, and Sharpe diff.

    ``strat_r`` and ``bh_r`` must be aligned on the same dates (equal length).
    Every resample uses the same index sequence for both series; resamples with
    zero standard deviation are skipped for Sharpe metrics without crashing.
    """
    sr = np.asarray(strat_r, dtype=np.float64)
    br = np.asarray(bh_r, dtype=np.float64)
    if sr.ndim != 1 or br.ndim != 1:
        raise ValueError("strat_r and bh_r must be 1D arrays")
    if len(sr) != len(br):
        raise ValueError("strat_r and bh_r must have equal length")

    n_boot_int = int(n_boot)
    if n_boot_int < 0:
        raise ValueError("n_boot must be non-negative")
    mb = float(mean_block)
    if not math.isfinite(mb) or mb < 1.0:
        raise ValueError("mean_block must be finite and >= 1")
    if rng is None or isinstance(rng, (int, np.integer)):
        rng = np.random.default_rng(rng)

    finite_mask = np.isfinite(sr) & np.isfinite(br)
    sr = sr[finite_mask]
    br = br[finite_mask]
    n = len(sr)

    point_sharpe = _annualised_sharpe_from_returns(sr)
    point_bh_sharpe = _annualised_sharpe_from_returns(br)
    point_sharpe_diff = (
        float(point_sharpe - point_bh_sharpe)
        if (point_sharpe is not None and point_bh_sharpe is not None)
        else None
    )
    point_total_return = float(np.prod(1.0 + sr) - 1.0) if n >= 1 else None

    sharpe_samples: list[float] = []
    ret_samples: list[float] = []
    diff_samples: list[float] = []

    sqrt_365 = math.sqrt(365.0)
    if n >= 1:
        for _ in range(n_boot_int):
            idx = stationary_bootstrap_indices(n, mb, rng)
            s_sub = sr[idx]
            b_sub = br[idx]

            ret_val = float(np.prod(1.0 + s_sub) - 1.0)
            if math.isfinite(ret_val):
                ret_samples.append(ret_val)

            if n >= 2 and float(np.max(s_sub)) != float(np.min(s_sub)):
                s_std = float(np.std(s_sub, ddof=1))
                if s_std > 0.0 and math.isfinite(s_std):
                    s_shp = float(sqrt_365 * float(np.mean(s_sub)) / s_std)
                    if math.isfinite(s_shp):
                        sharpe_samples.append(s_shp)
                        if float(np.max(b_sub)) != float(np.min(b_sub)):
                            b_std = float(np.std(b_sub, ddof=1))
                            if b_std > 0.0 and math.isfinite(b_std):
                                b_shp = float(sqrt_365 * float(np.mean(b_sub)) / b_std)
                                if math.isfinite(b_shp):
                                    diff_samples.append(float(s_shp - b_shp))

    sharpe_lo, sharpe_hi = _ci_percentiles(sharpe_samples)
    ret_lo, ret_hi = _ci_percentiles(ret_samples)
    diff_lo, diff_hi = _ci_percentiles(diff_samples)

    return {
        "n_boot": n_boot_int,
        "n_valid": int(len(diff_samples)),
        "mean_block": mb,
        "sharpe": {
            "point": point_sharpe,
            "ci_low": sharpe_lo,
            "ci_high": sharpe_hi,
            "n_valid": int(len(sharpe_samples)),
        },
        "total_return": {
            "point": point_total_return,
            "ci_low": ret_lo,
            "ci_high": ret_hi,
            "n_valid": int(len(ret_samples)),
        },
        "sharpe_diff": {
            "point": point_sharpe_diff,
            "ci_low": diff_lo,
            "ci_high": diff_hi,
            "n_valid": int(len(diff_samples)),
        },
    }


def expected_max_sharpe(n_trials: int, var_sr: float) -> float:
    """Expected maximum Sharpe under zero true Sharpe (Bailey & Lopez de Prado 2014)."""
    n = int(n_trials)
    v = float(var_sr)
    if not math.isfinite(v) or v < 0.0:
        raise ValueError("var_sr must be finite and non-negative")
    if n <= 1 or v == 0.0:
        return 0.0
    z1 = _STD_NORMAL.inv_cdf(1.0 - 1.0 / n)
    z2 = _STD_NORMAL.inv_cdf(1.0 - 1.0 / (n * math.e))
    return float(math.sqrt(v) * ((1.0 - EULER_GAMMA) * z1 + EULER_GAMMA * z2))


def deflated_sharpe(
    returns: np.ndarray | pd.Series,
    n_trials: int,
    var_sr: float | None,
    var_sr_source: str | None = None,
) -> dict[str, Any]:
    """Compute Deflated Sharpe Ratio (Bailey & Lopez de Prado 2014) on daily returns.

    Uses non-annualised daily SR = mean/std (ddof=1), sample skewness, and Pearson
    kurtosis (normal = 3, i.e. ``pandas.Series.kurt() + 3``).
    """
    r = np.asarray(returns, dtype=np.float64)
    if r.ndim != 1:
        raise ValueError("returns must be a 1D array")
    r = r[np.isfinite(r)]
    T = int(len(r))
    n_t = int(n_trials)

    if var_sr is None:
        effective_var_sr: float | None = (1.0 / float(T)) if T >= 1 else None
        effective_source: str | None = var_sr_source or "analytic 1/T"
    else:
        v_f = float(var_sr)
        effective_var_sr = v_f if math.isfinite(v_f) else None
        effective_source = var_sr_source

    sr0: float | None = None
    if effective_var_sr is not None and effective_var_sr >= 0.0:
        sr0 = expected_max_sharpe(n_t, effective_var_sr)

    if T < 3 or float(np.max(r)) == float(np.min(r)):
        return {
            "sr": None,
            "sr0": sr0,
            "dsr": None,
            "n_trials": n_t,
            "var_sr": effective_var_sr,
            "var_sr_source": effective_source,
            "skew": None,
            "kurtosis": None,
            "T": T,
        }

    mean_r = float(np.mean(r))
    std_r = float(np.std(r, ddof=1))
    if std_r <= 0.0 or not math.isfinite(std_r):
        sr: float | None = None
    else:
        sr_val = float(mean_r / std_r)
        sr = sr_val if math.isfinite(sr_val) else None

    s = pd.Series(r, dtype="float64")
    skew_raw = float(s.skew())
    skew: float | None = skew_raw if math.isfinite(skew_raw) else None
    kurt_excess_raw = float(s.kurt())
    kurt: float | None = float(kurt_excess_raw + 3.0) if math.isfinite(kurt_excess_raw) else None

    dsr: float | None = None
    if sr is not None and sr0 is not None and skew is not None and kurt is not None:
        denom_inner = 1.0 - skew * sr + ((kurt - 1.0) / 4.0) * (sr * sr)
        if denom_inner > 0.0 and math.isfinite(denom_inner):
            z = (sr - sr0) * math.sqrt(T - 1) / math.sqrt(denom_inner)
            if math.isfinite(z):
                dsr = float(_STD_NORMAL.cdf(z))

    return {
        "sr": sr,
        "sr0": sr0,
        "dsr": dsr,
        "n_trials": n_t,
        "var_sr": effective_var_sr,
        "var_sr_source": effective_source,
        "skew": skew,
        "kurtosis": kurt,
        "T": T,
    }


def trial_sharpe_variance(
    ledger_entries: list[dict[str, Any]],
    split: str = "train",
    min_trades_inference: int = 0,
) -> tuple[float | None, int]:
    """Sample variance (ddof=1) of ``sharpe_daily`` across distinct configs in a split.

    Deduplicates to the latest entry per distinct ``(strategy, canonical_params)`` first,
    then drops entries whose ``num_trades`` field is present (not None) and strictly less
    than ``min_trades_inference``; nulls in ``sharpe_daily`` are ignored. Returns
    ``(None, count)`` if fewer than 2 valid values exist.
    """
    mt = int(min_trades_inference)
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in ledger_entries:
        if entry.get("split") != split:
            continue
        key = (str(entry["strategy"]), trials.canonical_params(entry.get("params")))
        latest[key] = entry

    vals: list[float] = []
    for entry in latest.values():
        nt = entry.get("num_trades")
        if mt > 0 and nt is not None and int(nt) < mt:
            continue
        sd = entry.get("sharpe_daily")
        if _is_finite_num(sd):
            vals.append(float(sd))

    count = len(vals)
    if count < 2:
        return None, count
    var = float(np.var(np.asarray(vals, dtype=np.float64), ddof=1))
    if not math.isfinite(var):
        return None, count
    return var, count


def project_ledger_stats(
    current_entries: list[dict[str, Any]],
    project_ledger_lists: list[list[dict[str, Any]]],
    selection_split: str = "train",
    min_trades_inference: int = 0,
) -> tuple[int, float | None, int]:
    """Compute deduplicated trial count N and pooled selection-split Sharpe variance across ledgers (Q3, R5)."""
    seen_configs: set[tuple[str, str]] = set()
    for entry in current_entries:
        seen_configs.add((str(entry["strategy"]), trials.canonical_params(entry.get("params"))))
    for ext_entries in project_ledger_lists:
        for entry in ext_entries:
            seen_configs.add((str(entry["strategy"]), trials.canonical_params(entry.get("params"))))

    mt = int(min_trades_inference)
    latest: dict[tuple[str, str], dict[str, Any]] = {}

    for ext_entries in project_ledger_lists:
        ext_split = (
            "train_wf"
            if any(e.get("split") == "train_wf" for e in ext_entries)
            else "train"
        )
        for entry in ext_entries:
            if entry.get("split") != ext_split:
                continue
            key = (str(entry["strategy"]), trials.canonical_params(entry.get("params")))
            latest[key] = entry

    for entry in current_entries:
        if entry.get("split") != selection_split:
            continue
        key = (str(entry["strategy"]), trials.canonical_params(entry.get("params")))
        latest[key] = entry

    vals: list[float] = []
    for entry in latest.values():
        nt = entry.get("num_trades")
        if mt > 0 and nt is not None and int(nt) < mt:
            continue
        sd = entry.get("sharpe_daily")
        if _is_finite_num(sd):
            vals.append(float(sd))

    count = len(vals)
    if count < 2:
        return len(seen_configs), None, count
    var = float(np.var(np.asarray(vals, dtype=np.float64), ddof=1))
    if not math.isfinite(var):
        return len(seen_configs), None, count
    return len(seen_configs), var, count


def baseline_comparison(
    strat_res_1x: dict[str, Any],
    strat_res_2x: dict[str, Any],
    baseline_res_1x: dict[str, Any],
    baseline_res_2x: dict[str, Any],
    baseline_strategy: str,
    baseline_params: dict[str, Any] | None,
    n_boot: int,
    mean_block: float,
    rng: Any,
) -> dict[str, Any]:
    """Compare strategy against a frozen baseline at 1x and 2x costs (Q2, R12)."""
    s1 = strat_res_1x["portfolio_metrics"].get("sharpe")
    b1 = baseline_res_1x["portfolio_metrics"].get("sharpe")
    s2 = strat_res_2x["portfolio_metrics"].get("sharpe")
    b2 = baseline_res_2x["portfolio_metrics"].get("sharpe")

    pass_1x = _is_finite_num(s1) and _is_finite_num(b1) and float(s1) >= float(b1)
    pass_2x = _is_finite_num(s2) and _is_finite_num(b2) and float(s2) >= float(b2)
    m2 = bool(pass_1x and pass_2x)

    strat_r, base_r = _aligned_daily_returns(
        strat_res_1x["portfolio_equity"],
        baseline_res_1x["portfolio_equity"],
    )
    boot = bootstrap_ci(
        strat_r=strat_r,
        bh_r=base_r,
        n_boot=n_boot,
        mean_block=mean_block,
        rng=rng,
    )

    return {
        "baseline_strategy": str(baseline_strategy),
        "baseline_params": dict(baseline_params or {}),
        "strategy_sharpe_1x": s1,
        "baseline_sharpe_1x": b1,
        "strategy_sharpe_2x": s2,
        "baseline_sharpe_2x": b2,
        "pass_1x": pass_1x,
        "pass_2x": pass_2x,
        "m2": m2,
        "sharpe_diff_ci": boot["sharpe_diff"],
        "bootstrap": boot,
    }


def _batch_sharpe_from_sums(
    sums: np.ndarray,
    sqs: np.ndarray,
    n_obs: int,
) -> np.ndarray:
    """Compute non-annualised Sharpe (mean / std, ddof=1) from sums and sum-of-squares."""
    mean = sums / float(n_obs)
    ss = sqs - (sums * sums) / float(n_obs)
    zero_var = (ss <= 0.0) | (ss <= 1e-14 * np.maximum(sqs, 0.0))
    safe_ss = np.where(zero_var, 1.0, ss)
    std = np.sqrt(safe_ss / float(n_obs - 1))
    with np.errstate(divide="ignore", invalid="ignore"):
        sr = np.where(
            zero_var,
            np.where(mean > 0.0, np.inf, np.where(mean < 0.0, -np.inf, 0.0)),
            mean / std,
        )
    return sr


def pbo_cscv(
    returns_matrix: np.ndarray,
    n_blocks: int = 16,
) -> dict[str, Any]:
    """Probability of Backtest Overfitting via CSCV (Bailey et al. 2017)."""
    M = np.asarray(returns_matrix, dtype=np.float64)
    if M.ndim != 2:
        raise ValueError("returns_matrix must be a 2D array (T x K)")

    S = int(n_blocks)
    if S < 2 or S % 2 != 0:
        raise ValueError("n_blocks must be an even integer >= 2")

    _, K = M.shape
    if K < 2:
        return {
            "pbo": None,
            "n_splits": 0,
            "n_configs": int(K),
            "n_blocks": S,
            "median_logit": None,
        }

    M = M[np.all(np.isfinite(M), axis=1)]
    T_avail = int(M.shape[0])
    half = S // 2
    block_len = T_avail // S
    n_half = block_len * half
    if block_len == 0 or n_half < 2:
        return {
            "pbo": None,
            "n_splits": 0,
            "n_configs": int(K),
            "n_blocks": S,
            "median_logit": None,
        }

    T_used = block_len * S
    M_trim = M[T_avail - T_used :, :]
    blocks = M_trim.reshape(S, block_len, K)
    block_sum = blocks.sum(axis=1)
    block_sq = np.einsum("sbk,sbk->sk", blocks, blocks)

    combos = list(itertools.combinations(range(S), half))
    n_splits = len(combos)
    combo_arr = np.asarray(combos, dtype=np.intp)

    logits = np.empty(n_splits, dtype=np.float64)
    batch_size = 2048
    for start in range(0, n_splits, batch_size):
        end = min(start + batch_size, n_splits)
        b_idx = combo_arr[start:end]
        B = end - start

        w_is = np.zeros((B, S), dtype=np.float64)
        w_is[np.arange(B)[:, None], b_idx] = 1.0
        w_oos = 1.0 - w_is

        is_sum = w_is @ block_sum
        is_sq = w_is @ block_sq
        oos_sum = w_oos @ block_sum
        oos_sq = w_oos @ block_sq

        is_sr = _batch_sharpe_from_sums(is_sum, is_sq, n_half)
        oos_sr = _batch_sharpe_from_sums(oos_sum, oos_sq, n_half)

        best_k = np.argmax(is_sr, axis=1)
        best_oos = oos_sr[np.arange(B), best_k][:, None]
        n_less = np.sum(oos_sr < best_oos, axis=1)
        n_equal = np.sum(oos_sr == best_oos, axis=1)
        ranks = n_less + 0.5 * (n_equal + 1.0)
        w = ranks / float(K + 1)
        logits[start:end] = np.log(w / (1.0 - w))

    pbo = float(np.mean(logits <= 0.0))
    median_logit = float(np.median(logits))
    return {
        "pbo": pbo,
        "n_splits": int(n_splits),
        "n_configs": int(K),
        "n_blocks": S,
        "median_logit": median_logit,
    }


def compute_statistical_tier(
    bootstrap_result: dict[str, Any] | None,
    dsr_result: dict[str, Any] | None,
    dsr_threshold: float = 0.95,
) -> str:
    """Spec Section 10 statistical evidence tier (separate from c1-c7 verdict)."""
    diff_ci_low = None
    if isinstance(bootstrap_result, dict):
        sdiff = bootstrap_result.get("sharpe_diff")
        if isinstance(sdiff, dict):
            diff_ci_low = sdiff.get("ci_low")

    dsr_val = dsr_result.get("dsr") if isinstance(dsr_result, dict) else None
    has_evidence = (
        _is_finite_num(diff_ci_low)
        and float(diff_ci_low) > 0.0
        and _is_finite_num(dsr_val)
        and float(dsr_val) >= float(dsr_threshold)
    )
    return "statistical evidence" if has_evidence else "not enough evidence"


def spa_test(
    excess: np.ndarray,
    n_boot: int,
    mean_block: float,
    rng: Any,
    *,
    _boot_indices: np.ndarray | None = None,
) -> dict[str, Any]:
    """Hansen (2005) consistent Superior Predictive Ability (SPA) test.

    Tests H0: max_k E[d_k] <= 0 on a ``(T x K)`` matrix of excess daily returns
    using the studentised statistic with stationary-bootstrap long-run variance
    ``omega_k^2 = Var*(sqrt(T) * d_bar*_k)`` and consistent threshold recentring
    ``g_k = d_bar_k if d_bar_k >= -sqrt((omega_k^2 / T) * 2 * ln(ln(T))) else 0``.
    Columns with zero variance (``omega_k <= 0``) are dropped.
    """
    D = np.asarray(excess, dtype=np.float64)
    if D.ndim != 2:
        raise ValueError("excess must be a 2D array (T x K)")
    n_boot_int = int(n_boot)
    if n_boot_int < 0:
        raise ValueError("n_boot must be non-negative")
    mb = float(mean_block)
    if not math.isfinite(mb) or mb < 1.0:
        raise ValueError("mean_block must be finite and >= 1")
    if rng is None or isinstance(rng, (int, np.integer)):
        rng = np.random.default_rng(rng)

    D = D[np.all(np.isfinite(D), axis=1)]
    T, K = int(D.shape[0]), int(D.shape[1])
    if T < 3 or K < 1 or n_boot_int == 0:
        return {
            "p_value": None,
            "statistic": None,
            "n_configs": K,
            "T": T,
        }

    if _boot_indices is not None:
        boot_indices = np.asarray(_boot_indices, dtype=np.int64)
        B = int(boot_indices.shape[0])
        if B == 0:
            return {
                "p_value": None,
                "statistic": None,
                "n_configs": K,
                "T": T,
            }
    else:
        B = n_boot_int
        boot_indices = np.vstack([stationary_bootstrap_indices(T, mb, rng) for _ in range(B)])

    d_bar = np.mean(D, axis=0)
    d_bar_star = np.empty((B, K), dtype=np.float64)
    for b in range(B):
        d_bar_star[b] = np.mean(D[boot_indices[b]], axis=0)

    sqrt_T = math.sqrt(float(T))
    ddof = 1 if B > 1 else 0
    omega_sq = np.var(sqrt_T * d_bar_star, axis=0, ddof=ddof)
    omega = np.sqrt(np.maximum(omega_sq, 0.0))
    non_const = np.max(D, axis=0) != np.min(D, axis=0)
    valid_mask = non_const & np.isfinite(omega) & (omega > 0.0)

    if not np.any(valid_mask):
        return {
            "p_value": None,
            "statistic": None,
            "n_configs": 0,
            "T": T,
        }

    d_bar_v = d_bar[valid_mask]
    d_bar_star_v = d_bar_star[:, valid_mask]
    omega_v = omega[valid_mask]
    omega_sq_v = omega_sq[valid_mask]
    k_valid = int(np.sum(valid_mask))

    t_obs = sqrt_T * d_bar_v / omega_v
    stat = float(max(0.0, float(np.max(t_obs))))

    log_log_t = math.log(math.log(float(T)))
    thresh = -np.sqrt((omega_sq_v / float(T)) * (2.0 * log_log_t))
    g = np.where(d_bar_v >= thresh, d_bar_v, 0.0)

    boot_t = sqrt_T * (d_bar_star_v - g[None, :]) / omega_v[None, :]
    boot_stat = np.maximum(0.0, np.max(boot_t, axis=1))
    p_value = float(np.mean(boot_stat >= stat))

    return {
        "p_value": p_value,
        "statistic": stat,
        "n_configs": k_valid,
        "T": T,
    }


def holm_bootstrap(
    excess: np.ndarray,
    n_boot: int,
    mean_block: float,
    rng: Any,
    alpha: float = 0.05,
    *,
    _boot_indices: np.ndarray | None = None,
) -> dict[str, Any]:
    """Per-config one-sided centred stationary bootstrap p-values with Holm step-down adjustment."""
    D = np.asarray(excess, dtype=np.float64)
    if D.ndim != 2:
        raise ValueError("excess must be a 2D array (T x K)")
    n_boot_int = int(n_boot)
    if n_boot_int < 0:
        raise ValueError("n_boot must be non-negative")
    mb = float(mean_block)
    if not math.isfinite(mb) or mb < 1.0:
        raise ValueError("mean_block must be finite and >= 1")
    alpha_f = float(alpha)
    if rng is None or isinstance(rng, (int, np.integer)):
        rng = np.random.default_rng(rng)

    D = D[np.all(np.isfinite(D), axis=1)]
    T, K = int(D.shape[0]), int(D.shape[1])
    if T < 1 or K < 1 or n_boot_int == 0:
        return {
            "raw_p_values": [None] * K,
            "adjusted_p_values": [None] * K,
            "n_rejected": 0,
            "alpha": alpha_f,
            "n_configs": K,
            "T": T,
        }

    if _boot_indices is not None:
        boot_indices = np.asarray(_boot_indices, dtype=np.int64)
        B = int(boot_indices.shape[0])
        if B == 0:
            return {
                "raw_p_values": [None] * K,
                "adjusted_p_values": [None] * K,
                "n_rejected": 0,
                "alpha": alpha_f,
                "n_configs": K,
                "T": T,
            }
    else:
        B = n_boot_int
        boot_indices = np.vstack([stationary_bootstrap_indices(T, mb, rng) for _ in range(B)])

    d_bar = np.mean(D, axis=0)
    d_bar_star = np.empty((B, K), dtype=np.float64)
    for b in range(B):
        d_bar_star[b] = np.mean(D[boot_indices[b]], axis=0)

    centred = d_bar_star - d_bar[None, :]
    raw_p = np.mean(centred >= d_bar[None, :], axis=0)

    order = np.argsort(raw_p, kind="mergesort")
    adj_sorted = np.empty(K, dtype=np.float64)
    running_max = 0.0
    for rank_idx, orig_idx in enumerate(order):
        val = float(K - rank_idx) * float(raw_p[orig_idx])
        if val > running_max:
            running_max = val
        adj_sorted[rank_idx] = min(1.0, running_max)

    adj_p = np.empty(K, dtype=np.float64)
    adj_p[order] = adj_sorted

    n_rejected = int(np.sum(adj_p < alpha_f))
    return {
        "raw_p_values": [float(x) for x in raw_p],
        "adjusted_p_values": [float(x) for x in adj_p],
        "n_rejected": n_rejected,
        "alpha": alpha_f,
        "n_configs": K,
        "T": T,
    }


def _build_pbo_result(
    returns_matrix: np.ndarray | None,
    n_blocks: int,
    note: str | None,
    default_note: str,
    n_excluded: int = 0,
) -> dict[str, Any]:
    if returns_matrix is not None:
        pbo_core = pbo_cscv(returns_matrix, n_blocks=n_blocks)
        resolved_note = note
        if pbo_core["pbo"] is None and resolved_note is None:
            if pbo_core["n_configs"] < 2:
                resolved_note = "Fewer than 2 valid grid configurations for PBO."
            else:
                resolved_note = (
                    "Insufficient return rows in trainval split for the configured PBO blocks."
                )
        return {
            **pbo_core,
            "n_excluded": int(n_excluded),
            "diagnostic_only": True,
            "note": resolved_note,
        }
    return {
        "pbo": None,
        "n_splits": 0,
        "n_configs": 0,
        "n_blocks": n_blocks,
        "median_logit": None,
        "n_excluded": int(n_excluded),
        "diagnostic_only": True,
        "note": note or default_note,
    }


def vol_matched_excess(
    strat_returns: np.ndarray,
    bh_returns: np.ndarray,
) -> np.ndarray:
    """Compute excess returns vs volatility-matched buy & hold: r_k - r_bh * (std(r_k) / std(r_bh)).

    Uses sample std (ddof=1) on the aligned return matrix. Falls back to raw excess
    ``r_k - r_bh`` if ``std(r_bh) == 0`` or is not finite (e.g. T < 2).
    """
    # shortcut: vol scaling is estimated once on the full sample, not re-estimated per bootstrap draw
    S = np.asarray(strat_returns, dtype=np.float64)
    bh = np.asarray(bh_returns, dtype=np.float64)
    if S.ndim != 2:
        raise ValueError("strat_returns must be a 2D array (T x K)")
    if bh.ndim != 1 or len(bh) != S.shape[0]:
        raise ValueError("bh_returns must be a 1D array with length matching strat_returns rows")
    if S.shape[0] < 2:
        return S - bh[:, None]
    std_bh = float(np.std(bh, ddof=1))
    if not math.isfinite(std_bh) or std_bh == 0.0:
        return S - bh[:, None]
    std_k = np.std(S, axis=0, ddof=1)
    scale = np.where(np.isfinite(std_k), std_k / std_bh, 1.0)
    return S - bh[:, None] * scale[None, :]


def _build_multiple_testing_result(
    excess_matrix: np.ndarray | None,
    n_boot: int,
    mean_block: float,
    rng: Any,
    n_excluded: int = 0,
    evaluated_idx: int | None = None,
    note: str | None = None,
    default_note: str = "Not applicable (buy_hold or no parameter grids configured).",
    alpha: float = 0.05,
    benchmark: str = "buy_hold_vol_matched",
) -> dict[str, Any]:
    if excess_matrix is None:
        return {
            "spa": {"p_value": None, "statistic": None, "n_configs": 0, "T": 0},
            "holm": {
                "raw_p_values": [],
                "adjusted_p_values": [],
                "n_rejected": 0,
                "alpha": float(alpha),
                "n_configs": 0,
                "T": 0,
            },
            "benchmark": benchmark,
            "n_tested": 0,
            "n_excluded": int(n_excluded),
            "evaluated_in_universe": False,
            "evaluated_survives_holm": None,
            "evaluated_holm_p": None,
            "diagnostic_only": True,
            "note": note or default_note,
        }

    D = np.asarray(excess_matrix, dtype=np.float64)
    if D.ndim != 2:
        raise ValueError("excess_matrix must be a 2D array (T x K)")
    D = D[np.all(np.isfinite(D), axis=1)]
    T, K = int(D.shape[0]), int(D.shape[1])

    if rng is None or isinstance(rng, (int, np.integer)):
        rng = np.random.default_rng(rng)

    n_boot_int = int(n_boot)
    mb = float(mean_block)
    if T >= 1 and K >= 1 and n_boot_int > 0:
        boot_indices = np.vstack([stationary_bootstrap_indices(T, mb, rng) for _ in range(n_boot_int)])
        spa_res = spa_test(D, n_boot=n_boot_int, mean_block=mb, rng=rng, _boot_indices=boot_indices)
        holm_res = holm_bootstrap(
            D,
            n_boot=n_boot_int,
            mean_block=mb,
            rng=rng,
            alpha=alpha,
            _boot_indices=boot_indices,
        )
    else:
        spa_res = spa_test(D, n_boot=n_boot_int, mean_block=mb, rng=rng)
        holm_res = holm_bootstrap(D, n_boot=n_boot_int, mean_block=mb, rng=rng, alpha=alpha)

    evaluated_in_universe = evaluated_idx is not None and 0 <= int(evaluated_idx) < K
    evaluated_holm_p: float | None = None
    evaluated_survives_holm: bool | None = None
    if evaluated_in_universe:
        adj_vals = holm_res.get("adjusted_p_values") or []
        idx_i = int(evaluated_idx)
        if idx_i < len(adj_vals) and _is_finite_num(adj_vals[idx_i]):
            evaluated_holm_p = float(adj_vals[idx_i])
            evaluated_survives_holm = bool(evaluated_holm_p < float(alpha))

    resolved_note = note
    if resolved_note is None and spa_res.get("p_value") is None:
        if K < 1:
            resolved_note = "No eligible grid configurations for multiple-testing adjustment."
        elif T < 3:
            resolved_note = "Insufficient aligned daily return observations (T < 3) for SPA test."
        else:
            resolved_note = "All excess-return series had zero variance; SPA statistic undefined."

    return {
        "spa": spa_res,
        "holm": holm_res,
        "benchmark": benchmark,
        "n_tested": K,
        "n_excluded": int(n_excluded),
        "evaluated_in_universe": bool(evaluated_in_universe),
        "evaluated_survives_holm": evaluated_survives_holm,
        "evaluated_holm_p": evaluated_holm_p,
        "diagnostic_only": True,
        "note": resolved_note,
    }


def statistics_section(
    base_res: dict[str, Any],
    bh_res: dict[str, Any],
    configs_tried: int,
    ledger_entries: list[dict[str, Any]] | None = None,
    pbo_returns_matrix: np.ndarray | None = None,
    pbo_note: str | None = None,
    pbo_pooled_returns_matrix: np.ndarray | None = None,
    pbo_pooled_note: str | None = None,
    cfg: dict[str, Any] | None = None,
    rng: Any = None,
    pbo_n_excluded: int = 0,
    pbo_pooled_n_excluded: int = 0,
    mt_excess_matrix: np.ndarray | None = None,
    mt_n_excluded: int = 0,
    mt_evaluated_idx: int | None = None,
    mt_note: str | None = None,
    mt_rng: Any = None,
    mt_benchmark: str = "buy_hold_vol_matched",
    base_res_2x: dict[str, Any] | None = None,
    baseline_res_1x: dict[str, Any] | None = None,
    baseline_res_2x: dict[str, Any] | None = None,
    baseline_strategy: str | None = None,
    baseline_params: dict[str, Any] | None = None,
    baseline_rng: Any = None,
    project_ledger_lists: list[list[dict[str, Any]]] | None = None,
    project_ledger_names: list[str] | None = None,
) -> dict[str, Any]:
    """Compute statistical inference (bootstrap CIs, DSR, PBO, pooled PBO, SPA/Holm, tier)."""
    val_cfg = {
        **DEFAULT_VALIDATION_CFG,
        **(cfg.get("validation", cfg) if isinstance(cfg, dict) else {}),
    }
    bootstrap_runs = int(val_cfg["bootstrap_runs"])
    bootstrap_mean_block = float(val_cfg["bootstrap_mean_block"])
    pbo_blocks = int(val_cfg["pbo_blocks"])
    dsr_threshold = float(val_cfg["dsr_threshold"])
    min_trades_inf = int(val_cfg.get("min_trades_inference", 0))

    if rng is None:
        rng = np.random.default_rng(int(val_cfg["seed"]))
    elif isinstance(rng, (int, np.integer)):
        rng = np.random.default_rng(int(rng))

    if mt_rng is None:
        mt_rng = np.random.default_rng(int(val_cfg["seed"]) + 1)
    elif isinstance(mt_rng, (int, np.integer)):
        mt_rng = np.random.default_rng(int(mt_rng))

    strat_r, bh_r = _aligned_daily_returns(
        base_res["portfolio_equity"],
        bh_res["portfolio_equity"],
    )

    boot_res = bootstrap_ci(
        strat_r=strat_r,
        bh_r=bh_r,
        n_boot=bootstrap_runs,
        mean_block=bootstrap_mean_block,
        rng=rng,
    )

    T = len(strat_r)
    selection_split = str(val_cfg.get("selection_split") or "train")
    var_sr_ledger, ledger_count = trial_sharpe_variance(
        ledger_entries or [],
        split=selection_split,
        min_trades_inference=min_trades_inf,
    )
    if var_sr_ledger is not None:
        var_sr: float | None = var_sr_ledger
        var_sr_source = f"ledger {selection_split} sweeps"
    else:
        var_sr = (1.0 / float(T)) if T >= 1 else None
        var_sr_source = "analytic 1/T"

    dsr_res = deflated_sharpe(
        returns=strat_r,
        n_trials=int(configs_tried),
        var_sr=var_sr,
        var_sr_source=var_sr_source,
    )
    dsr_res["ledger_train_count"] = int(ledger_count)
    dsr_res["threshold"] = dsr_threshold

    pbo_res = _build_pbo_result(
        pbo_returns_matrix,
        n_blocks=pbo_blocks,
        note=pbo_note,
        default_note="Not applicable (buy_hold or no parameter grid configured).",
        n_excluded=pbo_n_excluded,
    )
    pbo_pooled_res = _build_pbo_result(
        pbo_pooled_returns_matrix,
        n_blocks=pbo_blocks,
        note=pbo_pooled_note,
        default_note="Not applicable (buy_hold or no parameter grids configured).",
        n_excluded=pbo_pooled_n_excluded,
    )
    mt_res = _build_multiple_testing_result(
        mt_excess_matrix,
        n_boot=bootstrap_runs,
        mean_block=bootstrap_mean_block,
        rng=mt_rng,
        n_excluded=mt_n_excluded,
        evaluated_idx=mt_evaluated_idx,
        note=mt_note,
        benchmark=mt_benchmark,
    )

    pm = base_res.get("portfolio_metrics") if isinstance(base_res, dict) else None
    eval_nt = pm.get("num_trades") if isinstance(pm, dict) else None
    excluded_from_inference = (
        min_trades_inf > 0 and eval_nt is not None and int(eval_nt) < min_trades_inf
    )

    if excluded_from_inference:
        stat_tier = "not enough evidence"
    else:
        stat_tier = compute_statistical_tier(boot_res, dsr_res, dsr_threshold=dsr_threshold)

    out: dict[str, Any] = {
        "bootstrap": boot_res,
        "deflated_sharpe": dsr_res,
        "pbo": pbo_res,
        "pbo_pooled": pbo_pooled_res,
        "multiple_testing": mt_res,
        "statistical_tier": stat_tier,
    }
    if project_ledger_lists is not None:
        n_proj, var_sr_proj_ledger, proj_count = project_ledger_stats(
            ledger_entries or [],
            project_ledger_lists,
            selection_split=selection_split,
            min_trades_inference=min_trades_inf,
        )
        if var_sr_proj_ledger is not None:
            var_sr_proj: float | None = var_sr_proj_ledger
            var_sr_proj_source = "pooled project ledgers"
        else:
            var_sr_proj = (1.0 / float(T)) if T >= 1 else None
            var_sr_proj_source = "analytic 1/T"
        dsr_proj = deflated_sharpe(
            returns=strat_r,
            n_trials=int(n_proj),
            var_sr=var_sr_proj,
            var_sr_source=var_sr_proj_source,
        )
        dsr_proj["ledger_count"] = int(proj_count)
        dsr_proj["threshold"] = dsr_threshold
        if project_ledger_names is not None:
            dsr_proj["project_ledgers"] = list(project_ledger_names)
        out["deflated_sharpe_project"] = dsr_proj

    if baseline_res_1x is not None and baseline_res_2x is not None and base_res_2x is not None:
        if baseline_rng is None:
            b_rng = np.random.default_rng(int(val_cfg["seed"]) + 2)
        elif isinstance(baseline_rng, (int, np.integer)):
            b_rng = np.random.default_rng(int(baseline_rng))
        else:
            b_rng = baseline_rng
        out["baseline_comparison"] = baseline_comparison(
            strat_res_1x=base_res,
            strat_res_2x=base_res_2x,
            baseline_res_1x=baseline_res_1x,
            baseline_res_2x=baseline_res_2x,
            baseline_strategy=baseline_strategy or "baseline",
            baseline_params=baseline_params,
            n_boot=bootstrap_runs,
            mean_block=bootstrap_mean_block,
            rng=b_rng,
        )

    if excluded_from_inference:
        out["excluded_from_inference"] = True
    return out


def _fmt_pct(val: float | None) -> str:
    return "N/A" if not _is_finite_num(val) else f"{float(val) * 100.0:.2f}%"


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    return "N/A" if not _is_finite_num(val) else f"{float(val):.{decimals}f}"


def _fmt_bool(val: bool) -> str:
    return "PASS" if val else "FAIL"


def render_validation_sections(validation_data: dict[str, Any]) -> list[str]:
    """Render validation diagnostics as Markdown sections for report.md."""
    symbols: list[str] = list(validation_data["symbols"])
    sections: list[str] = []

    # 0. Interval & annualisation header (when present)
    interval_val = validation_data.get("interval")
    ppy_val = validation_data.get("periods_per_year")
    if interval_val is not None:
        if _is_finite_num(ppy_val):
            ppy_f = float(ppy_val)
            ppy_label = str(int(ppy_f)) if ppy_f.is_integer() else f"{ppy_f:g}"
            ann_str = f"`sqrt({ppy_label})`"
        else:
            ann_str = "`N/A`"
        sections.append(
            "\n".join(
                [
                    "## Validation Context",
                    "",
                    f"- **Interval:** `{interval_val}` · **Bar-level Sharpe annualisation:** {ann_str} · "
                    "**Statistical inference:** daily returns (`sqrt(365)`)",
                ]
            )
        )

    # 1. Cost sensitivity
    cs = validation_data["cost_sensitivity"]
    lines = [
        "## Cost Sensitivity",
        "",
        "| Multiplier | Fee / Side | Slippage / Side | "
        + " | ".join(f"{sym} Ret (Sharpe)" for sym in symbols)
        + " | **Portfolio** Ret (Sharpe) |",
        "|---:|---:|---:|" + "---:|" * (len(symbols) + 1),
    ]
    for key, entry in cs.items():
        mult_str = f"{key}x"
        cells = []
        for sym in symbols:
            sm = entry["per_coin"][sym]
            cells.append(f"{_fmt_pct(sm.get('total_return'))} ({_fmt_num(sm.get('sharpe'))})")
        pm = entry["portfolio"]
        port_cell = f"{_fmt_pct(pm.get('total_return'))} ({_fmt_num(pm.get('sharpe'))})"
        lines.append(
            f"| {mult_str} | {_fmt_pct(entry['fee_per_side'])} | {_fmt_pct(entry['slippage_per_side'])} | "
            + " | ".join(cells)
            + f" | {port_cell} |"
        )
    sections.append("\n".join(lines))

    # 2. Break-even cost
    be = validation_data["break_even"]
    lines = [
        "## Break-Even Cost",
        "",
        "| Asset | Break-Even Multiplier | Break-Even Cost / Side |",
        "|---|---:|---:|",
    ]
    be_rows = [(sym, be["per_coin"][sym]) for sym in symbols] + [
        ("**portfolio**", be["portfolio"])
    ]
    for label, entry in be_rows:
        status = entry.get("status")
        if status == "unprofitable_at_zero_cost":
            m_str = "unprofitable even at zero cost"
            c_str = "N/A"
        elif status == "above_max":
            m_max = entry.get("m_max")
            if _is_finite_num(m_max):
                m_str = f"above m_max={float(m_max):.0f}x (still profitable)"
            else:
                m_str = "still profitable (no costs to scale)"
            c_str = "N/A"
        elif status == "break_even":
            m_str = f"{_fmt_num(entry.get('multiplier'), 2)}x"
            c_str = _fmt_pct(entry.get("cost_per_side"))
        else:
            m_val = entry.get("multiplier")
            m_str = f"{_fmt_num(m_val, 2)}x" if _is_finite_num(m_val) else "N/A"
            c_str = _fmt_pct(entry.get("cost_per_side"))
        lines.append(f"| {label} | {m_str} | {c_str} |")
    sections.append("\n".join(lines))

    # 3. Coin contribution & leave-one-out
    cc = validation_data.get("coin_contribution")
    if isinstance(cc, dict) and cc.get("per_coin"):
        cc_per_coin = cc["per_coin"]
        lines = [
            "## Coin Contribution",
            "",
            "| Symbol | PnL (USDT) | Return Contribution | LOO Strategy Ret (Sharpe) | LOO B&H Ret (Sharpe) |",
            "|---|---:|---:|---:|---:|",
        ]
        for sym in symbols:
            if sym not in cc_per_coin:
                continue
            entry = cc_per_coin[sym]
            sym_label = f"**{sym} (best)**" if entry.get("best") else sym
            loo = entry.get("leave_one_out")
            if isinstance(loo, dict):
                loo_s = loo.get("strategy") or {}
                loo_b = loo.get("buy_hold") or {}
                loo_s_str = (
                    f"{_fmt_pct(loo_s.get('total_return'))} ({_fmt_num(loo_s.get('sharpe'))})"
                )
                loo_b_str = (
                    f"{_fmt_pct(loo_b.get('total_return'))} ({_fmt_num(loo_b.get('sharpe'))})"
                )
            else:
                loo_s_str = "N/A"
                loo_b_str = "N/A"
            lines.append(
                f"| {sym_label} | {_fmt_num(entry.get('pnl'))} | "
                f"{_fmt_pct(entry.get('return_contribution'))} | "
                f"{loo_s_str} | {loo_b_str} |"
            )
        best_coin = cc.get("best_coin")
        if best_coin and best_coin in cc_per_coin:
            best_loo = cc_per_coin[best_coin].get("leave_one_out")
            if isinstance(best_loo, dict):
                bs = best_loo.get("strategy") or {}
                bb = best_loo.get("buy_hold") or {}
                lines.append("")
                lines.append(
                    f"- **Best coin (largest strategy PnL):** `{best_coin}` — "
                    f"Portfolio without `{best_coin}`: "
                    f"Strategy {_fmt_pct(bs.get('total_return'))} (Sharpe {_fmt_num(bs.get('sharpe'))}); "
                    f"B&H {_fmt_pct(bb.get('total_return'))} (Sharpe {_fmt_num(bb.get('sharpe'))})"
                )
        sections.append("\n".join(lines))

    # 4. Parameter sensitivity
    ps = validation_data["param_sensitivity"]
    coins_collapsed = sum(1 for sym in symbols if ps["collapsed_per_coin"].get(sym))
    is_ml_ps = (
        validation_data.get("strategy") == "ml_walkforward"
        or ps.get("mode") == "grid_neighbours"
    )
    shift_line = (
        "- **Neighbours:** grid neighbours (same model, grid-adjacent in one of H, p_in, p_out)"
        if is_ml_ps
        else f"- **Shift:** ±{ps['shift'] * 100.0:.0f}%"
    )
    lines = [
        "## Parameter Sensitivity",
        "",
        shift_line,
        f"- **Portfolio-level neighbours collapsed:** {'YES' if ps['collapsed_portfolio'] else 'NO'}",
        f"- **Coins collapsed:** {coins_collapsed}/{len(symbols)}",
    ]
    if not ps["neighbours"]:
        lines.append(
            "- No valid grid neighbours to evaluate."
            if is_ml_ps
            else "- No valid numeric parameter neighbours to evaluate."
        )
    else:
        lines.extend(
            [
                "",
                "| Neighbour Params | "
                + " | ".join(f"{sym} Ret (Sharpe)" for sym in symbols)
                + " | **Portfolio** Ret (Sharpe) |",
                "|---|" + "---:|" * (len(symbols) + 1),
            ]
        )
        for n_entry in ps["neighbours"]:
            p_str = f"`{json.dumps(n_entry['params'], sort_keys=True)}`"
            cells = []
            for sym in symbols:
                sm = n_entry["per_coin"][sym]
                cells.append(f"{_fmt_pct(sm.get('total_return'))} ({_fmt_num(sm.get('sharpe'))})")
            pm = n_entry["portfolio"]
            port_cell = f"{_fmt_pct(pm.get('total_return'))} ({_fmt_num(pm.get('sharpe'))})"
            lines.append(f"| {p_str} | " + " | ".join(cells) + f" | {port_cell} |")
        lines.append("")
        collapsed_summary = ", ".join(
            f"{sym}: {'YES' if ps['collapsed_per_coin'][sym] else 'NO'}" for sym in symbols
        )
        lines.append(f"- **Per-coin collapsed:** {collapsed_summary}")
    sections.append("\n".join(lines))

    # 4b. Timing sensitivity
    ts = validation_data.get("timing_sensitivity")
    if isinstance(ts, dict):
        base_ts = ts.get("base") or {}
        variants = ts.get("variants") or []
        base_nt = base_ts.get("num_trades")
        base_nt_str = str(base_nt) if base_nt is not None else "N/A"
        lines = [
            "## Timing Sensitivity",
            "",
            f"- **Interval:** `{ts.get('interval', 'N/A')}` · "
            f"**Sub-daily start shifts:** `{'enabled' if ts.get('is_subdaily') else 'skipped (daily/coarser)'}`",
            "",
            "| Variant | Portfolio Return | Sharpe | Round Trips | Delta Return vs Base | Delta Sharpe vs Base |",
            "|---|---:|---:|---:|---:|---:|",
            f"| **Base** | {_fmt_pct(base_ts.get('total_return'))} | "
            f"{_fmt_num(base_ts.get('sharpe'))} | {base_nt_str} | — | — |",
        ]
        for var in variants:
            nt_val = var.get("num_trades")
            nt_str = str(nt_val) if nt_val is not None else "N/A"
            lines.append(
                f"| {var.get('label', var.get('key', 'variant'))} | "
                f"{_fmt_pct(var.get('total_return'))} | "
                f"{_fmt_num(var.get('sharpe'))} | "
                f"{nt_str} | "
                f"{_fmt_pct(var.get('delta_return'))} | "
                f"{_fmt_num(var.get('delta_sharpe'))} |"
            )
        sections.append("\n".join(lines))

    # 4. Random baseline
    rb = validation_data["random_baseline"]
    lines = [
        "## Random Baseline",
        "",
        f"- **Seed:** `{validation_data['seed']}` · **Random runs:** `{validation_data['random_runs']}`",
        "",
        "| Symbol | Strategy Ret | Random Median Ret | Ret Percentile | Strategy Sharpe | Random Median Sharpe | Sharpe Percentile | Valid Sharpe Runs |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for sym in symbols:
        r = rb[sym]
        lines.append(
            f"| {sym} | {_fmt_pct(r['strategy_return'])} | {_fmt_pct(r['median_return'])} | "
            f"{_fmt_pct(r['return_percentile'])} | {_fmt_num(r['strategy_sharpe'])} | "
            f"{_fmt_num(r['median_sharpe'])} | {_fmt_pct(r['sharpe_percentile'])} | "
            f"{r['n_valid_sharpe']}/{r['n_runs']} |"
        )
    sections.append("\n".join(lines))

    # 5. Yearly results
    yr_data = validation_data["yearly"]
    lines = ["## Yearly Results", ""]
    yearly_entities = [(sym, yr_data["per_coin"][sym]) for sym in symbols] + [
        ("portfolio", yr_data["portfolio"])
    ]
    for label, rows in yearly_entities:
        lines.extend(
            [
                f"### {label}",
                "",
                "| Year | Return | Max DD | Round Trips |",
                "|---:|---:|---:|---:|",
            ]
        )
        for row in rows:
            lines.append(
                f"| {row['year']} | {_fmt_pct(row['return'])} | "
                f"{_fmt_pct(row['max_drawdown'])} | {row['num_trades']} |"
            )
        lines.append("")
    sections.append("\n".join(lines).rstrip("\n"))

    # 6. Circuit-breaker simulation
    cb = validation_data["circuit_breaker"]
    lines = [
        "## Circuit-Breaker Simulation (Reference Only)",
        "",
        "> **Reference only — not for choosing a strategy.** Used solely to calibrate operational drawdown cutoffs (SPEC section 9).",
        "",
        "| Asset | Threshold | Triggered | Trigger Date | Final Equity (With Breaker) | Final Equity (Without Breaker) |",
        "|---|---:|---|---|---:|---:|",
    ]
    cb_entities = [(sym, cb["per_coin"][sym]) for sym in symbols] + [
        ("**portfolio**", cb["portfolio"])
    ]
    for label, entries in cb_entities:
        for e in entries:
            lines.append(
                f"| {label} | {_fmt_pct(e['threshold'])} | "
                f"{'Yes' if e['triggered'] else 'No'} | "
                f"{e['trigger_date'] or '—'} | "
                f"{_fmt_num(e['final_equity_with_breaker'])} | "
                f"{_fmt_num(e['final_equity_without'])} |"
            )
    sections.append("\n".join(lines))

    # 8. Spec section 10 criteria
    crit = validation_data["criteria"]
    crit_ver = crit.get("criteria_version")
    ver_suffix = f" ({crit_ver})" if crit_ver else ""
    lines = [
        "## Spec Section 10 Criteria",
        "",
        f"> **Note{ver_suffix}:** {crit['verdict_note']}",
        "",
        "| Symbol | c1 (Ret>0) | c2 (Sharpe/Calmar>B&H) | c3 (MDD>=B&H) | c5 (2x Ret>0) | c6 (Not Collapsed) | c7 (>=Random Med) | Trades | Status |",
        "|---|---|---|---|---|---|---|---:|---|",
    ]
    for sym in symbols:
        cr = crit["per_coin"][sym]
        chk = cr["checks"]
        trades_cell = (
            f"{cr['num_trades']} (low sample)"
            if cr.get("low_sample_warning")
            else f"{cr['num_trades']}"
        )
        lines.append(
            f"| {sym} | {_fmt_bool(chk['c1'])} | {_fmt_bool(chk['c2'])} | "
            f"{_fmt_bool(chk['c3'])} | {_fmt_bool(chk['c5'])} | "
            f"{_fmt_bool(chk['c6'])} | {_fmt_bool(chk['c7'])} | "
            f"{trades_cell} | **{cr['status']}** |"
        )
    p_chk = crit["portfolio"]["checks"]
    p_trades = crit["portfolio"].get("num_trades", 0)
    p_c4_cell = (
        f"PASS ({p_trades})"
        if p_chk["c4"]
        else f"insufficient sample ({p_trades} < {crit['min_round_trips']})"
    )
    lines.extend(
        [
            "",
            f"- **Portfolio checks (c1-c3 vs B&H, c4 Trades>={crit['min_round_trips']}):** "
            f"c1={_fmt_bool(p_chk['c1'])}, c2={_fmt_bool(p_chk['c2'])}, "
            f"c3={_fmt_bool(p_chk['c3'])}, c4={p_c4_cell} -> "
            f"**{'PASS' if crit['portfolio']['passed'] else 'FAIL'}**",
            f"- **Coins passing (c1, c2, c3, c5, c6, c7):** {crit['coins_passing']} / {crit['total_coins']} "
            f"(minimum required: {crit['min_coins_pass']})",
            f"- **Overall verdict:** **{crit['verdict']}**",
        ]
    )
    if crit.get("statistical_tier") is not None:
        lines.append(
            f"- **Statistical tier:** **{crit['statistical_tier']}** "
            "(separate from c1-c7 verdict; see Statistical Evidence section)"
        )
    sections.append("\n".join(lines))

    # 8b. Holdout gate (SPEC 8.1.2, rendered only when present)
    hg = crit.get("holdout_gate")
    if isinstance(hg, dict):
        hg_chk = hg.get("checks") or {}
        max_share_pct = _fmt_pct(hg.get("max_coin_share"))
        best_share_pct = _fmt_pct(hg.get("best_coin_share"))
        hg_trades = hg.get("num_trades", 0)
        hg_min_rt = hg.get("min_round_trips", crit.get("min_round_trips", 30))
        hg_warn = (
            f"YES (low sample: {hg_trades} < {hg_min_rt} round trips)"
            if hg.get("low_sample_warning")
            else "NO"
        )
        hg_lines = [
            "## Holdout Gate (SPEC 8.1.2)",
            "",
            f"> **Note:** {hg.get('note', '')}",
            "",
            "| Check | Condition | Result |",
            "|---|---|---|",
            f"| h1 | Portfolio net total return > 0 | {_fmt_bool(bool(hg_chk.get('h1')))} |",
            f"| h2 | Portfolio max drawdown >= B&H max drawdown | {_fmt_bool(bool(hg_chk.get('h2')))} |",
            f"| h3 | Portfolio net total return at 2x costs > 0 | {_fmt_bool(bool(hg_chk.get('h3')))} |",
            f"| h4 | h1 and best coin share of positive coin PnLs <= {max_share_pct} | {_fmt_bool(bool(hg_chk.get('h4')))} |",
            "",
            f"- **Gate verdict:** **{hg.get('verdict', 'N/A')}**",
            f"- **Best coin share (of positive coin PnLs):** `{best_share_pct}` (max allowed: `{max_share_pct}`)",
            f"- **Portfolio round trips:** `{hg_trades}` · **Low-sample warning:** {hg_warn}",
        ]
        sections.append("\n".join(hg_lines))

    # 8c. ML classification diagnostics (SPEC 17.1, R6; rendered only when present)
    ml_diag = validation_data.get("ml_diagnostics")
    if isinstance(ml_diag, dict):
        md_lines = [
            "## ML Classification Diagnostics (Diagnostic Only)",
            "",
            f"> **Diagnostic only (SPEC 17.1):** Out-of-sample classification metrics on bars inside the split whose label bar (`t + 1 + H`, `H={ml_diag.get('H')}`) is also inside the split. Not used as pass/fail criteria.",
            "",
            "| Asset | Obs | Pos Rate | Mean Proba | ROC-AUC | Log-Loss | Accuracy |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        per_coin_diag = ml_diag.get("per_coin") or {}
        diag_rows: list[tuple[str, dict[str, Any]]] = [
            (sym, per_coin_diag[sym]) for sym in symbols if sym in per_coin_diag
        ]
        if isinstance(ml_diag.get("pooled"), dict):
            diag_rows.append(("**pooled**", ml_diag["pooled"]))
        for label, row in diag_rows:
            md_lines.append(
                f"| {label} | {row.get('n_obs', 0)} | "
                f"{_fmt_pct(row.get('pos_rate'))} | "
                f"{_fmt_num(row.get('mean_proba'), 4)} | "
                f"{_fmt_num(row.get('roc_auc'), 4)} | "
                f"{_fmt_num(row.get('log_loss'), 4)} | "
                f"{_fmt_pct(row.get('accuracy'))} |"
            )
        sections.append("\n".join(md_lines))

    # 8d. ML criteria block (SPEC 17.6, Q5, R7; rendered only when present)
    ml_crit = validation_data.get("ml_criteria") or crit.get("ml_criteria")
    if isinstance(ml_crit, dict):
        mc_chk = ml_crit.get("checks") or {}

        def _fmt_ml_chk(val: Any) -> str:
            if val is True:
                return "PASS"
            if val is False:
                return "FAIL"
            if val is None:
                return "N/A"
            return str(val).upper()

        max_tpy = ml_crit.get("max_trades_per_coin_year", 60.0)
        mc_lines = [
            "## ML Criteria (SPEC 17.6)",
            "",
            "| Check | Condition | Result |",
            "|---|---|---|",
            f"| m1 | Section 10 verdict == worth further study | **{_fmt_ml_chk(mc_chk.get('m1'))}** |",
            f"| m2 | Portfolio Sharpe >= baseline at 1x and 2x costs | **{_fmt_ml_chk(mc_chk.get('m2'))}** |",
            f"| m3 | Real portfolio Sharpe > p95 of block-shuffled label controls | **{_fmt_ml_chk(mc_chk.get('m3'))}** |",
            f"| m5 | Every coin trades/year <= {_fmt_num(max_tpy, 1)} | **{_fmt_ml_chk(mc_chk.get('m5'))}** |",
            "",
            f"- **Overall ML verdict:** **{ml_crit.get('verdict', 'N/A')}**",
        ]

        m5_pc = ml_crit.get("m5_per_coin") or {}
        if m5_pc:
            mc_lines.extend(
                [
                    "",
                    "### Per-Coin Trades per Year (m5)",
                    "",
                    "| Symbol | Trades / Year | Max Allowed | Result |",
                    "|---|---:|---:|---|",
                ]
            )
            for sym in symbols:
                if sym not in m5_pc:
                    continue
                entry = m5_pc[sym]
                mc_lines.append(
                    f"| {sym} | {_fmt_num(entry.get('trades_per_year'), 2)} | "
                    f"{_fmt_num(entry.get('max_trades_per_coin_year'), 1)} | "
                    f"{_fmt_bool(bool(entry.get('passed')))} |"
                )

        exp = ml_crit.get("exposure") or {}
        exp_pc = exp.get("per_coin") or {}
        exp_port = exp.get("portfolio") or {}
        if exp_pc or exp_port:
            mc_lines.extend(
                [
                    "",
                    "### Exposure vs Buy & Hold",
                    "",
                    "| Asset | Strategy Exposure | Buy & Hold Exposure |",
                    "|---|---:|---:|",
                ]
            )
            for sym in symbols:
                if sym in exp_pc:
                    mc_lines.append(
                        f"| {sym} | {_fmt_pct(exp_pc[sym].get('strategy'))} | "
                        f"{_fmt_pct(exp_pc[sym].get('buy_hold'))} |"
                    )
            if exp_port:
                mc_lines.append(
                    f"| **portfolio** | {_fmt_pct(exp_port.get('strategy'))} | "
                    f"{_fmt_pct(exp_port.get('buy_hold'))} |"
                )

        ctrl_sum = ml_crit.get("controls_summary")
        if isinstance(ctrl_sum, dict):
            shuf = ctrl_sum.get("shuffle") or {}
            rw = ctrl_sum.get("random_walk") or {}
            mc_lines.append("")
            if shuf:
                mc_lines.append(
                    f"- **Label-shuffle control:** real Sharpe=`{_fmt_num(shuf.get('real_sharpe'), 3)}`, "
                    f"p95=`{_fmt_num(shuf.get('p95_sharpe'), 3)}`, "
                    f"runs=`{shuf.get('n_runs')}` (zero-trade=`{shuf.get('n_zero_trade', 0)}`)"
                )
            if rw:
                mc_lines.append(
                    f"- **Random-walk control:** mean Sharpe=`{_fmt_num(rw.get('mean_sharpe'), 3)}`, "
                    f"std=`{_fmt_num(rw.get('std_sharpe'), 3)}`, "
                    f"runs=`{rw.get('n_runs')}`, "
                    f"suspicious=`{format_suspicious(rw.get('suspicious'))}`"
                )
            if ml_crit.get("controls_path"):
                mc_lines.append(f"- **Controls file:** `{ml_crit['controls_path']}`")
        sections.append("\n".join(mc_lines))

    # 9. Statistical evidence (Phase 3b)
    stats = validation_data.get("statistics")
    if isinstance(stats, dict):
        boot = stats["bootstrap"]
        dsr = stats["deflated_sharpe"]
        pbo = stats["pbo"]
        pbo_pooled = stats.get("pbo_pooled")
        stat_tier = stats["statistical_tier"]
        dsr_thresh = dsr.get("threshold", DEFAULT_VALIDATION_CFG["dsr_threshold"])

        lines = [
            "## Statistical Evidence",
            "",
            f"- **Statistical tier:** **{stat_tier}** "
            f"(requires bootstrap 95% CI lower bound of Sharpe difference > 0 AND DSR >= {_fmt_num(dsr_thresh, 2)}; "
            "separate from c1-c7 verdict and never labeled 'failed').",
        ]
        if stats.get("excluded_from_inference"):
            lines.append(
                "- **Excluded from statistical inference:** Portfolio round trips below "
                "`min_trades_inference` threshold; statistical tier set to `not enough evidence`."
            )
        lines.extend(
            [
                "",
                "> **Note (SPEC 8.3 & 10):** A ~3-year Test split has low statistical power "
                "(even a single locked configuration requires an annualised Sharpe around ~0.95 to clear 5% one-sided "
                "significance against zero), so a ~3-year Test split rarely reaches the `statistical evidence` tier. "
                "Not reaching this tier means `not enough evidence`, not `failed`.",
                "",
                "### Stationary Bootstrap 95% Confidence Intervals (Portfolio Daily Returns)",
                "",
                f"- **Resamples:** `{boot['n_boot']}` · **Valid Sharpe-diff resamples:** `{boot['n_valid']}` "
                f"· **Mean block length:** `{_fmt_num(boot['mean_block'], 1)}` days",
                "",
                "| Metric | Point Estimate | 95% CI Low (2.5%) | 95% CI High (97.5%) | Valid Resamples |",
                "|---|---:|---:|---:|---:|",
                f"| Strategy Sharpe (annualised from daily returns (sqrt(365))) | {_fmt_num(boot['sharpe']['point'])} | "
                f"{_fmt_num(boot['sharpe']['ci_low'])} | {_fmt_num(boot['sharpe']['ci_high'])} | "
                f"{boot['sharpe']['n_valid']}/{boot['n_boot']} |",
                f"| Strategy Total Return | {_fmt_pct(boot['total_return']['point'])} | "
                f"{_fmt_pct(boot['total_return']['ci_low'])} | {_fmt_pct(boot['total_return']['ci_high'])} | "
                f"{boot['total_return']['n_valid']}/{boot['n_boot']} |",
                f"| Sharpe Diff (Strategy − B&H) | {_fmt_num(boot['sharpe_diff']['point'])} | "
                f"{_fmt_num(boot['sharpe_diff']['ci_low'])} | {_fmt_num(boot['sharpe_diff']['ci_high'])} | "
                f"{boot['sharpe_diff']['n_valid']}/{boot['n_boot']} |",
                "",
                "### Deflated Sharpe Ratio (DSR)",
                "",
                f"- **DSR:** `{_fmt_num(dsr['dsr'], 4)}` (threshold: `{_fmt_num(dsr_thresh, 2)}`)",
                f"- **Daily SR (non-annualised):** `{_fmt_num(dsr['sr'], 4)}` · "
                f"**Expected max daily SR (SR0):** `{_fmt_num(dsr['sr0'], 4)}`",
                f"- **Trials (`configs_tried`):** `{dsr['n_trials']}` · "
                f"**Trial SR variance (`var_sr`):** `{_fmt_num(dsr['var_sr'], 6)}` "
                f"(source: `{dsr.get('var_sr_source') or 'N/A'}`)",
                f"- **Sample length (`T`):** `{dsr['T']}` daily returns · "
                f"**Skewness:** `{_fmt_num(dsr['skew'], 4)}` · "
                f"**Pearson kurtosis (normal = 3):** `{_fmt_num(dsr['kurtosis'], 4)}`",
            ]
        )
        dsr_proj = stats.get("deflated_sharpe_project")
        if isinstance(dsr_proj, dict):
            dsr_proj_thresh = dsr_proj.get("threshold", dsr_thresh)
            proj_names = dsr_proj.get("project_ledgers") or []
            proj_list_str = f" (ledgers: `{', '.join(proj_names)}`)" if proj_names else ""
            lines.extend(
                [
                    "",
                    f"#### Project-Wide Deflated Sharpe Ratio (DSR){proj_list_str}",
                    "",
                    f"- **Project DSR:** `{_fmt_num(dsr_proj.get('dsr'), 4)}` (threshold: `{_fmt_num(dsr_proj_thresh, 2)}`)",
                    f"- **Daily SR (non-annualised):** `{_fmt_num(dsr_proj.get('sr'), 4)}` · "
                    f"**Expected max daily SR (SR0):** `{_fmt_num(dsr_proj.get('sr0'), 4)}`",
                    f"- **Project trials (`N`):** `{dsr_proj.get('n_trials')}` · "
                    f"**Trial SR variance (`var_sr`):** `{_fmt_num(dsr_proj.get('var_sr'), 6)}` "
                    f"(source: `{dsr_proj.get('var_sr_source') or 'N/A'}`)",
                ]
            )

        bc = stats.get("baseline_comparison")
        if isinstance(bc, dict):
            b_params_str = json.dumps(bc.get("baseline_params") or {}, sort_keys=True)
            sdiff_ci = bc.get("sharpe_diff_ci") or {}
            lines.extend(
                [
                    "",
                    "### Baseline Comparison (m2)",
                    "",
                    f"- **Baseline:** `{bc.get('baseline_strategy')}` `{b_params_str}` · **m2:** **{_fmt_bool(bool(bc.get('m2')))}**",
                    f"- **1x costs bar-level portfolio Sharpe:** Strategy `{_fmt_num(bc.get('strategy_sharpe_1x'), 3)}` vs "
                    f"Baseline `{_fmt_num(bc.get('baseline_sharpe_1x'), 3)}` ({_fmt_bool(bool(bc.get('pass_1x')))})",
                    f"- **2x costs bar-level portfolio Sharpe:** Strategy `{_fmt_num(bc.get('strategy_sharpe_2x'), 3)}` vs "
                    f"Baseline `{_fmt_num(bc.get('baseline_sharpe_2x'), 3)}` ({_fmt_bool(bool(bc.get('pass_2x')))})",
                    f"- **Daily Sharpe diff (Strategy − Baseline) 95% stationary bootstrap CI (reported, not gating):** "
                    f"point `{_fmt_num(sdiff_ci.get('point'), 3)}`, "
                    f"95% CI `[ {_fmt_num(sdiff_ci.get('ci_low'), 3)}, {_fmt_num(sdiff_ci.get('ci_high'), 3)} ]`",
                ]
            )

        lines.extend(
            [
                "",
                "### Probability of Backtest Overfitting (PBO / CSCV — Diagnostic Only)",
                "",
                "> **Diagnostic only** — computed over the continuous train+validation split "
                "(CSCV); not used in the Section 10 verdict or as an optimization objective (SPEC 8.3; common reference threshold is 5%).",
                "",
                "#### Per-Strategy PBO (Active Strategy Grid)",
                "",
            ]
        )
        k_strat = int(pbo.get("n_configs", 0))
        excl_strat = int(pbo.get("n_excluded", 0) or 0)
        excl_strat_note = f", `excluded={excl_strat}`" if excl_strat > 0 else ""
        if pbo.get("pbo") is not None:
            lines.extend(
                [
                    f"- **PBO (K={k_strat}):** `{_fmt_pct(pbo['pbo'])}` (`{_fmt_num(pbo['pbo'], 4)}`)",
                    f"- **Median OOS logit:** `{_fmt_num(pbo['median_logit'], 4)}`",
                    f"- **CSCV splits:** `{pbo['n_splits']}` (`n_blocks={pbo['n_blocks']}`, `K={k_strat}`{excl_strat_note})",
                ]
            )
            if k_strat < 15:
                lines.append(
                    f"- **Warning:** Small grid size (`K={k_strat} < 15`); per-strategy PBO is noisy with few configs."
                )
        else:
            lines.append(f"- **PBO (K={k_strat}):** `N/A` — {pbo.get('note') or 'Not computed.'}")

        if isinstance(pbo_pooled, dict):
            k_pooled = int(pbo_pooled.get("n_configs", 0))
            excl_pooled = int(pbo_pooled.get("n_excluded", 0) or 0)
            excl_pooled_note = f", `excluded={excl_pooled}`" if excl_pooled > 0 else ""
            lines.extend(
                [
                    "",
                    "#### Pooled PBO (All Configured Strategy Grids — Diagnostic Only, Separate from Per-Strategy PBO)",
                    "",
                ]
            )
            if pbo_pooled.get("pbo") is not None:
                lines.extend(
                    [
                        f"- **Pooled PBO (K={k_pooled}):** `{_fmt_pct(pbo_pooled['pbo'])}` (`{_fmt_num(pbo_pooled['pbo'], 4)}`)",
                        f"- **Median OOS logit:** `{_fmt_num(pbo_pooled['median_logit'], 4)}`",
                        f"- **CSCV splits:** `{pbo_pooled['n_splits']}` (`n_blocks={pbo_pooled['n_blocks']}`, `K={k_pooled}`{excl_pooled_note})",
                    ]
                )
                if k_pooled < 15:
                    lines.append(
                        f"- **Warning:** Small pooled grid size (`K={k_pooled} < 15`); pooled PBO is noisy with few configs."
                    )
            else:
                lines.append(
                    f"- **Pooled PBO (K={k_pooled}):** `N/A` — {pbo_pooled.get('note') or 'Not computed.'}"
                )

        mt = stats.get("multiple_testing")
        if isinstance(mt, dict):
            spa = mt.get("spa") or {}
            holm = mt.get("holm") or {}
            mt_bench = mt.get("benchmark")
            if mt_bench == "buy_hold_vol_matched":
                mt_excess_desc = (
                    "excess vs volatility-matched buy & hold "
                    "(mean > 0 iff daily Sharpe > B&H daily Sharpe)"
                )
            else:
                mt_excess_desc = "daily excess returns vs Buy & Hold"
            lines.extend(
                [
                    "",
                    "### Multiple Testing (SPA / Holm — Diagnostic Only)",
                    "",
                    "> **Diagnostic only** — Hansen (2005) consistent SPA test and Holm-Bonferroni "
                    "bootstrap step-down over all configured strategy grids on the evaluated split "
                    f"({mt_excess_desc}); tier rule unchanged.",
                    "",
                    f"- **Configs tested:** `{mt.get('n_tested', 0)}` · "
                    f"**Excluded (< min_trades_inference):** `{mt.get('n_excluded', 0)}`",
                ]
            )
            if spa.get("p_value") is not None:
                lines.extend(
                    [
                        f"- **Hansen SPA p-value:** `{_fmt_num(spa.get('p_value'), 4)}` "
                        f"(statistic: `{_fmt_num(spa.get('statistic'), 4)}`, "
                        f"`K={spa.get('n_configs', 0)}`, `T={spa.get('T', 0)}` daily returns)",
                        f"- **Holm-rejected at 5%:** `{holm.get('n_rejected', 0)}/{holm.get('n_configs', 0)}`",
                    ]
                )
            else:
                lines.append(
                    f"- **Hansen SPA p-value:** `N/A` — {mt.get('note') or 'Not computed.'}"
                )

            in_univ = mt.get("evaluated_in_universe")
            surv = mt.get("evaluated_survives_holm")
            eval_p = mt.get("evaluated_holm_p")
            if surv is None:
                surv_str = "N/A (buy_hold, excluded, or not in grid)"
            else:
                surv_str = f"{'YES' if surv else 'NO'} (Holm-adjusted p = `{_fmt_num(eval_p, 4)}`)"
            lines.append(
                f"- **Evaluated config in universe:** `{'YES' if in_univ else 'NO'}` · "
                f"**Survives Holm (5%):** {surv_str}"
            )

        sections.append("\n".join(lines))

    return sections
