"""Command-line interface, backtest runner, sweep, and test-lock helpers."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import yaml

from crypto_bt import data, engine, metrics, portfolio, report, trials, validation
from crypto_bt.strategies import STRATEGIES, expand_grid

DEFAULT_CONFIG = "configs/default.yaml"
RUNS_DIR = Path("runs")
SWEEP_METRIC_FIELDS = ("total_return", "sharpe", "max_drawdown", "num_trades")


def load_config(path: str | Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _match_tz(ts: pd.Timestamp, index: pd.Index) -> pd.Timestamp:
    if isinstance(index, pd.DatetimeIndex) and index.tz is not None:
        return ts.tz_localize(index.tz) if ts.tzinfo is None else ts.tz_convert(index.tz)
    return ts.tz_localize(None) if ts.tzinfo is not None else ts


def split(df: pd.DataFrame, cfg: dict, name: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (warmup_df, split_df) for the requested time split.

    ``warmup_df`` contains all history up to the split end date so indicators
    can warm up without leaking data from later splits. ``split_df`` contains
    only the rows inside the requested split:
      - train:      start .. train_end
      - validation: train_end + 1d .. validation_end
      - trainval:   start .. validation_end (internal; continuous across boundary)
      - test:       validation_end + 1d .. end
    """
    split_cfg = cfg["split"]
    train_end = _match_tz(pd.Timestamp(split_cfg["train_end"]), df.index)
    val_end = _match_tz(pd.Timestamp(split_cfg["validation_end"]), df.index)
    one_day = pd.Timedelta(days=1)

    if name == "train":
        warmup_df = df.loc[df.index <= train_end]
        split_df = warmup_df
    elif name == "validation":
        warmup_df = df.loc[df.index <= val_end]
        split_df = df.loc[(df.index >= train_end + one_day) & (df.index <= val_end)]
    elif name == "trainval":
        warmup_df = df.loc[df.index <= val_end]
        split_df = warmup_df
    elif name == "test":
        warmup_df = df
        split_df = df.loc[df.index >= val_end + one_day]
    else:
        raise ValueError(
            f"Unknown split {name!r}; expected 'train', 'validation', 'trainval', or 'test'"
        )

    return warmup_df, split_df


def _resolve_runs_dir(runs_dir: str | Path | None = None) -> Path:
    return Path(runs_dir) if runs_dir is not None else RUNS_DIR


def test_lock_path(runs_dir: str | Path | None = None) -> Path:
    return _resolve_runs_dir(runs_dir) / "test_lock.json"


def load_test_lock(runs_dir: str | Path | None = None) -> dict[str, dict]:
    p = test_lock_path(runs_dir)
    if not p.exists():
        return {}
    with open(p, "r", encoding="utf-8") as f:
        obj = json.load(f)
    if not isinstance(obj, dict):
        raise ValueError(f"Invalid test lock file format at {p}")
    return obj


def check_test_lock(strategy: str, runs_dir: str | Path | None = None) -> None:
    """Raise RuntimeError if strategy has already been evaluated on the test split."""
    lock = load_test_lock(runs_dir)
    if strategy in lock:
        prev = lock[strategy]
        raise RuntimeError(
            f"Test split already run for strategy {strategy!r} "
            f"(timestamp={prev.get('timestamp')}, params={prev.get('params')}). "
            f"Refusing to run test a second time (lock: {test_lock_path(runs_dir)})."
        )


def record_test_lock(
    strategy: str,
    params: dict | None,
    runs_dir: str | Path | None = None,
    timestamp: datetime | None = None,
) -> dict[str, dict]:
    """Record a successful test-split run for strategy in test_lock.json."""
    lock = load_test_lock(runs_dir)
    now_utc = timestamp or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    lock[strategy] = {
        "params": dict(params) if params is not None else {},
        "timestamp": now_utc.isoformat(),
    }
    p = test_lock_path(runs_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(lock, f, indent=2, sort_keys=True)
    return lock


def backtest(
    strategy: str,
    params: dict | None,
    cfg: dict,
    split_name: str,
    fee: float | None = None,
    slippage: float | None = None,
    loaded_data: dict[str, tuple[pd.DataFrame, Path, str]] | None = None,
) -> dict:
    """Run a strategy across all configured symbols and combine into a portfolio.

    Returns a dict with keys:
      - symbol_equities
      - symbol_trades
      - symbol_metrics
      - data_manifest
      - portfolio_equity
      - portfolio_trades
      - portfolio_metrics
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy {strategy!r}")

    strategy_fn = STRATEGIES[strategy]
    strategy_params = dict(params) if params is not None else {}

    symbols = cfg["market"]["symbols"]
    interval = cfg["market"].get("interval", "1d")
    fee_val = float(cfg["costs"]["fee_per_side"]) if fee is None else float(fee)
    slippage_val = (
        float(cfg["costs"]["slippage_per_side"]) if slippage is None else float(slippage)
    )
    initial = float(cfg["capital"]["initial_usdt"])

    symbol_equities: dict[str, pd.Series] = {}
    symbol_trades: dict[str, list[dict]] = {}
    symbol_metrics: dict[str, dict] = {}
    data_manifest: dict[str, dict] = {}

    for symbol in symbols:
        if loaded_data is not None and symbol in loaded_data:
            df, p, sha = loaded_data[symbol]
        else:
            df = data.load(symbol, interval=interval)
            p = data.processed_path(symbol, interval=interval)
            sha = data.file_sha256(p)

        warmup_df, split_df = split(df, cfg, split_name)
        if split_df.empty:
            raise ValueError(f"No rows for {symbol} in split {split_name!r}")

        full_sig = strategy_fn(warmup_df, **strategy_params)
        split_sig = full_sig.loc[split_df.index]

        eq_arr, raw_trades = engine.run(
            split_df["open"].to_numpy(),
            split_df["close"].to_numpy(),
            split_sig.to_numpy(),
            fee=fee_val,
            slippage=slippage_val,
            initial=initial,
        )
        eq_series = pd.Series(eq_arr, index=split_df.index, name="equity")

        annotated_trades: list[dict] = []
        for trade in raw_trades:
            row = dict(trade)
            row["date"] = split_df.index[int(trade["index"])].isoformat()
            annotated_trades.append(row)

        symbol_equities[symbol] = eq_series
        symbol_trades[symbol] = annotated_trades
        symbol_metrics[symbol] = metrics.compute(eq_series, annotated_trades, initial=initial)
        data_manifest[symbol] = {
            "path": str(p),
            "sha256": sha,
            "first_date": df.index[0].isoformat(),
            "last_date": df.index[-1].isoformat(),
            "split_first_date": split_df.index[0].isoformat(),
            "split_last_date": split_df.index[-1].isoformat(),
            "split_rows": len(split_df),
        }

    port_equity = portfolio.combine(symbol_equities, initial=initial)
    port_trades: list[dict] = []
    for symbol, trades in symbol_trades.items():
        eq_index = symbol_equities[symbol].index
        for trade in trades:
            trade_ts = eq_index[int(trade["index"])]
            port_row = dict(trade)
            port_row["symbol"] = symbol
            port_row["index"] = int(port_equity.index.get_loc(trade_ts))
            port_trades.append(port_row)
    port_trades.sort(key=lambda r: (r["date"], r["symbol"]))

    port_initial = initial * len(symbols)
    port_metrics = metrics.compute(
        port_equity,
        port_trades,
        initial=port_initial,
        n_symbols=len(symbols) if symbols else None,
    )

    return {
        "symbol_equities": symbol_equities,
        "symbol_trades": symbol_trades,
        "symbol_metrics": symbol_metrics,
        "data_manifest": data_manifest,
        "portfolio_equity": port_equity,
        "portfolio_trades": port_trades,
        "portfolio_metrics": port_metrics,
    }


def _cmd_download(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    symbols = cfg["market"]["symbols"]
    interval = cfg["market"].get("interval", "1d")

    for symbol in symbols:
        df = data.download_symbol(symbol, interval=interval)
        p = data.processed_path(symbol, interval=interval)
        sha = data.file_sha256(p)
        print(
            f"{symbol}: {len(df)} bars "
            f"({df.index[0].date()} .. {df.index[-1].date()}) sha256={sha[:12]}"
        )
    return 0


def _prepare_eval_args(
    args: argparse.Namespace,
    runs_dir: Path,
    *,
    allow_test: bool,
) -> tuple[dict | None, int]:
    """Validate test-split policy/lock and parse --params JSON for run and validate."""
    if args.split == "test":
        if not allow_test:
            print(
                "Error: --split test is not allowed for 'run'. "
                "Use 'validate --split test --i-know-test-runs-once' "
                "(only 'validate' may evaluate the Test split and produce the Section 10 verdict).",
                file=sys.stderr,
            )
            return None, 2
        if not getattr(args, "i_know_test_runs_once", False):
            print(
                "Error: --split test requires --i-know-test-runs-once "
                "(test split must only be run once after parameters are locked).",
                file=sys.stderr,
            )
            return None, 2
        try:
            check_test_lock(args.strategy, runs_dir=runs_dir)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return None, 2

    try:
        params = json.loads(args.params)
    except json.JSONDecodeError as exc:
        print(f"Error: invalid JSON for --params: {exc}", file=sys.stderr)
        return None, 2
    if not isinstance(params, dict):
        print("Error: --params must be a JSON object", file=sys.stderr)
        return None, 2

    return params, 0


def _cmd_run(args: argparse.Namespace) -> int:
    runs_dir = _resolve_runs_dir()

    params, err_code = _prepare_eval_args(args, runs_dir, allow_test=False)
    if err_code != 0 or params is None:
        return err_code

    cfg = load_config(args.config)
    fee = float(cfg["costs"]["fee_per_side"])
    slippage = float(cfg["costs"]["slippage_per_side"])

    result = backtest(
        strategy=args.strategy,
        params=params,
        cfg=cfg,
        split_name=args.split,
        fee=fee,
        slippage=slippage,
    )

    ledger_path = runs_dir / "trials.jsonl"
    sd = trials.compute_sharpe_daily(result["portfolio_equity"])
    trials.record(
        strategy=args.strategy,
        params=params,
        split=args.split,
        sharpe_daily=sd,
        path=ledger_path,
    )
    n_tried = trials.configs_tried(path=ledger_path)

    run_dir = report.write_run(
        strategy=args.strategy,
        split_name=args.split,
        config=cfg,
        symbol_equities=result["symbol_equities"],
        symbol_trades=result["symbol_trades"],
        symbol_metrics=result["symbol_metrics"],
        portfolio_equity=result["portfolio_equity"],
        portfolio_trades=result["portfolio_trades"],
        portfolio_metrics=result["portfolio_metrics"],
        data_manifest=result["data_manifest"],
        runs_dir=runs_dir,
        configs_tried=n_tried,
        params=params,
        seed=None,
    )

    print(f"Run written to {run_dir}")
    return 0


def _sharpe_sort_key(item: dict) -> tuple[int, float]:
    val = item["portfolio_metrics"].get("sharpe")
    if val is None or not np.isfinite(val):
        return (1, 0.0)
    return (0, -float(val))


def _cmd_sweep(args: argparse.Namespace) -> int:
    if args.split not in ("train", "validation"):
        print(
            f"Error: sweep only allows --split train or validation, got {args.split!r}",
            file=sys.stderr,
        )
        return 2

    runs_dir = _resolve_runs_dir()
    cfg = load_config(args.config)
    symbols = cfg["market"]["symbols"]
    interval = cfg["market"].get("interval", "1d")
    fee = float(cfg["costs"]["fee_per_side"])
    slippage = float(cfg["costs"]["slippage_per_side"])

    strategies_cfg = cfg.get("strategies") or {}
    grid_spec = strategies_cfg.get(args.strategy)
    if grid_spec is None and args.strategy != "buy_hold":
        print(
            f"Error: no parameter grid configured for strategy {args.strategy!r}",
            file=sys.stderr,
        )
        return 2

    param_grid = expand_grid(args.strategy, grid_spec)
    if not param_grid:
        print(
            f"Error: parameter grid for strategy {args.strategy!r} produced no valid configs",
            file=sys.stderr,
        )
        return 2

    loaded_data: dict[str, tuple[pd.DataFrame, Path, str]] = {}
    for symbol in symbols:
        df = data.load(symbol, interval=interval)
        p = data.processed_path(symbol, interval=interval)
        loaded_data[symbol] = (df, p, data.file_sha256(p))

    ledger_path = runs_dir / "trials.jsonl"
    evaluated: list[dict] = []

    for params in param_grid:
        res = backtest(
            strategy=args.strategy,
            params=params,
            cfg=cfg,
            split_name=args.split,
            fee=fee,
            slippage=slippage,
            loaded_data=loaded_data,
        )
        sd = trials.compute_sharpe_daily(res["portfolio_equity"])
        trials.record(
            strategy=args.strategy,
            params=params,
            split=args.split,
            sharpe_daily=sd,
            path=ledger_path,
        )

        row: dict[str, object] = {"params": trials.canonical_params(params)}
        for symbol in symbols:
            sm = res["symbol_metrics"][symbol]
            for field in SWEEP_METRIC_FIELDS:
                row[f"{symbol}_{field}"] = sm.get(field)
        pm = res["portfolio_metrics"]
        for field in SWEEP_METRIC_FIELDS:
            row[f"portfolio_{field}"] = pm.get(field)

        evaluated.append(
            {
                "params": params,
                "row": row,
                "symbol_metrics": res["symbol_metrics"],
                "portfolio_metrics": pm,
            }
        )

    evaluated.sort(key=_sharpe_sort_key)
    best = evaluated[0]

    now_utc = datetime.now(timezone.utc)
    ts_slug = now_utc.strftime("%Y%m%dT%H%M%SZ")
    sweep_dir = report.create_unique_dir(
        runs_dir / f"{ts_slug}_{args.strategy}_sweep_{args.split}"
    )

    rows = [item["row"] for item in evaluated]
    pd.DataFrame(rows).to_csv(sweep_dir / "sweep.csv", index=False)

    best_payload = {
        "timestamp_utc": now_utc.isoformat(),
        "strategy": args.strategy,
        "split": args.split,
        "params": best["params"],
        "portfolio_metrics": best["portfolio_metrics"],
        "symbol_metrics": best["symbol_metrics"],
        "configs_evaluated": len(evaluated),
        "configs_tried": trials.configs_tried(path=ledger_path),
    }
    with open(sweep_dir / "best.json", "w", encoding="utf-8") as f:
        json.dump(best_payload, f, indent=2)

    best_sharpe = best["portfolio_metrics"].get("sharpe")
    sharpe_str = "N/A" if best_sharpe is None else f"{best_sharpe:.4f}"
    print(f"Sweep written to {sweep_dir}")
    print(
        f"Best config ({args.strategy}, {args.split}): "
        f"{trials.canonical_params(best['params'])} (portfolio Sharpe={sharpe_str})"
    )
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    runs_dir = _resolve_runs_dir()

    params, err_code = _prepare_eval_args(args, runs_dir, allow_test=True)
    if err_code != 0 or params is None:
        return err_code

    git_dirty = report._git_dirty()
    if git_dirty is not False:
        reason = (
            "git status is unknown (not a git repo or git unavailable)"
            if git_dirty is None
            else "git working tree has uncommitted changes"
        )
        if args.split == "test" and not getattr(args, "allow_dirty", False):
            print(
                f"Error: refusing to run --split test because {reason}. "
                "Commit changes first, or pass --allow-dirty to override.",
                file=sys.stderr,
            )
            return 2
        print(
            f"Warning: {reason}; validation run may not be reproducible.",
            file=sys.stderr,
        )

    cfg = load_config(args.config)
    val_cfg = {**validation.DEFAULT_VALIDATION_CFG, **(cfg.get("validation") or {})}
    seed = int(val_cfg["seed"])
    random_runs = int(val_cfg["random_runs"])
    cost_multipliers = [float(m) for m in val_cfg["cost_multipliers"]]
    param_shift = float(val_cfg["param_shift"])
    cb_thresholds = [float(t) for t in val_cfg["circuit_breaker_thresholds"]]

    symbols = list(cfg["market"]["symbols"])
    interval = cfg["market"].get("interval", "1d")
    fee = float(cfg["costs"]["fee_per_side"])
    slippage = float(cfg["costs"]["slippage_per_side"])
    initial = float(cfg["capital"]["initial_usdt"])

    loaded_data: dict[str, tuple[pd.DataFrame, Path, str]] = {}
    for symbol in symbols:
        df = data.load(symbol, interval=interval)
        p = data.processed_path(symbol, interval=interval)
        loaded_data[symbol] = (df, p, data.file_sha256(p))

    strategy_fn = STRATEGIES[args.strategy]
    split_dfs: dict[str, pd.DataFrame] = {}
    split_signals: dict[str, np.ndarray] = {}
    for symbol in symbols:
        df, _, _ = loaded_data[symbol]
        warmup_df, split_df = split(df, cfg, args.split)
        if split_df.empty:
            raise ValueError(f"No rows for {symbol} in split {args.split!r}")
        full_sig = strategy_fn(warmup_df, **params)
        split_dfs[symbol] = split_df
        split_signals[symbol] = full_sig.loc[split_df.index].to_numpy()

    # 1. Base x1 backtest (recorded in ledger)
    base_res = backtest(
        strategy=args.strategy,
        params=params,
        cfg=cfg,
        split_name=args.split,
        fee=fee,
        slippage=slippage,
        loaded_data=loaded_data,
    )
    ledger_path = runs_dir / "trials.jsonl"
    trials.record(
        strategy=args.strategy,
        params=params,
        split=args.split,
        sharpe_daily=trials.compute_sharpe_daily(base_res["portfolio_equity"]),
        path=ledger_path,
    )

    # 2. Buy & hold baseline on same split (recorded in ledger; configs_tried deduplicates)
    bh_res = backtest(
        strategy="buy_hold",
        params={},
        cfg=cfg,
        split_name=args.split,
        fee=fee,
        slippage=slippage,
        loaded_data=loaded_data,
    )
    trials.record(
        strategy="buy_hold",
        params={},
        split=args.split,
        sharpe_daily=trials.compute_sharpe_daily(bh_res["portfolio_equity"]),
        path=ledger_path,
    )
    n_tried = trials.configs_tried(path=ledger_path)

    # 3. Cost sensitivity (not recorded in ledger)
    cost_sensitivity: dict[str, dict] = {}
    results_by_mult: dict[float, dict] = {}
    for m_val in cost_multipliers:
        if m_val == 1.0:
            c_res = base_res
        else:
            c_res = backtest(
                strategy=args.strategy,
                params=params,
                cfg=cfg,
                split_name=args.split,
                fee=m_val * fee,
                slippage=m_val * slippage,
                loaded_data=loaded_data,
            )
        results_by_mult[m_val] = c_res
        key = str(int(m_val)) if m_val.is_integer() else str(m_val)
        cost_sensitivity[key] = {
            "multiplier": m_val,
            "fee_per_side": m_val * fee,
            "slippage_per_side": m_val * slippage,
            "per_coin": c_res["symbol_metrics"],
            "portfolio": c_res["portfolio_metrics"],
        }

    # 4. Parameter sensitivity (not recorded in ledger)
    neighbour_configs = validation.param_neighbours(args.strategy, params, param_shift)
    neighbour_entries: list[dict] = []
    neighbour_symbol_metrics: dict[str, list[dict]] = {sym: [] for sym in symbols}
    neighbour_port_metrics: list[dict] = []
    for n_params in neighbour_configs:
        n_res = backtest(
            strategy=args.strategy,
            params=n_params,
            cfg=cfg,
            split_name=args.split,
            fee=fee,
            slippage=slippage,
            loaded_data=loaded_data,
        )
        neighbour_entries.append(
            {
                "params": n_params,
                "per_coin": n_res["symbol_metrics"],
                "portfolio": n_res["portfolio_metrics"],
            }
        )
        for sym in symbols:
            neighbour_symbol_metrics[sym].append(n_res["symbol_metrics"][sym])
        neighbour_port_metrics.append(n_res["portfolio_metrics"])

    collapsed_per_coin = {
        sym: validation.collapsed(base_res["symbol_metrics"][sym], neighbour_symbol_metrics[sym])
        for sym in symbols
    }
    collapsed_portfolio = validation.collapsed(
        base_res["portfolio_metrics"], neighbour_port_metrics
    )

    # 5. Random baseline per coin
    rng = np.random.default_rng(seed)
    random_baseline_summary: dict[str, dict] = {}
    for sym in symbols:
        sdf = split_dfs[sym]
        rb = validation.random_baseline(
            sdf["open"].to_numpy(),
            sdf["close"].to_numpy(),
            split_signals[sym],
            fee=fee,
            slippage=slippage,
            initial=initial,
            n_runs=random_runs,
            rng=rng,
        )
        random_baseline_summary[sym] = {
            "n_runs": rb["n_runs"],
            "n_valid_sharpe": rb["n_valid_sharpe"],
            "strategy_return": rb["strategy_return"],
            "strategy_sharpe": rb["strategy_sharpe"],
            "median_return": rb["median_return"],
            "median_sharpe": rb["median_sharpe"],
            "return_percentile": rb["return_percentile"],
            "sharpe_percentile": rb["sharpe_percentile"],
        }

    # 6. Break-even cost per coin and portfolio
    break_even_per_coin: dict[str, dict] = {}
    for sym in symbols:
        sdf = split_dfs[sym]
        be_res = validation.break_even_multiplier(
            sdf["open"].to_numpy(),
            sdf["close"].to_numpy(),
            split_signals[sym],
            fee=fee,
            slippage=slippage,
            initial=initial,
        )
        m_be = be_res["multiplier"]
        break_even_per_coin[sym] = {
            **be_res,
            "cost_per_side": (
                float(m_be * (fee + slippage))
                if be_res["status"] == "break_even" and m_be is not None
                else None
            ),
        }

    def _portfolio_return_at_mult(m: float) -> float:
        r = backtest(
            strategy=args.strategy,
            params=params,
            cfg=cfg,
            split_name=args.split,
            fee=m * fee,
            slippage=m * slippage,
            loaded_data=loaded_data,
        )
        tr = r["portfolio_metrics"].get("total_return")
        return 0.0 if tr is None else float(tr)

    port_be_res = validation.break_even_multiplier_from_fn(
        _portfolio_return_at_mult,
        fee=fee,
        slippage=slippage,
        n_iter=30,
    )
    port_m_be = port_be_res["multiplier"]
    break_even_portfolio = {
        **port_be_res,
        "cost_per_side": (
            float(port_m_be * (fee + slippage))
            if port_be_res["status"] == "break_even" and port_m_be is not None
            else None
        ),
    }

    # 6b. Coin contribution & leave-one-out
    coin_contrib = validation.coin_contribution(
        base_res["symbol_equities"],
        bh_res["symbol_equities"],
        initial=initial,
    )

    # 7. Yearly tables
    yearly_per_coin = {
        sym: validation.yearly_table(
            base_res["symbol_equities"][sym],
            base_res["symbol_trades"][sym],
            initial=initial,
        )
        for sym in symbols
    }
    yearly_portfolio = validation.yearly_table(
        base_res["portfolio_equity"],
        base_res["portfolio_trades"],
        initial=initial * len(symbols),
    )

    # 8. Circuit breaker simulation (reference only)
    symbol_opens = {sym: split_dfs[sym]["open"].to_numpy() for sym in symbols}
    symbol_closes = {sym: split_dfs[sym]["close"].to_numpy() for sym in symbols}
    cb_per_coin: dict[str, list[dict]] = {sym: [] for sym in symbols}
    cb_portfolio: list[dict] = []
    for th in cb_thresholds:
        for sym in symbols:
            cb_per_coin[sym].append(
                validation.circuit_breaker(
                    base_res["symbol_equities"][sym],
                    symbol_opens[sym],
                    symbol_closes[sym],
                    base_res["symbol_trades"][sym],
                    fee=fee,
                    slippage=slippage,
                    threshold=th,
                )
            )
        cb_portfolio.append(
            validation.portfolio_circuit_breaker(
                base_res["portfolio_equity"],
                base_res["symbol_equities"],
                symbol_opens,
                symbol_closes,
                base_res["symbol_trades"],
                fee=fee,
                slippage=slippage,
                threshold=th,
                initial=initial,
            )
        )

    # 9. Phase 3b statistical inference (bootstrap CIs, Deflated Sharpe Ratio, PBO & Pooled PBO)
    pbo_matrix: np.ndarray | None = None
    pbo_note: str | None = None
    pbo_pooled_matrix: np.ndarray | None = None
    pbo_pooled_note: str | None = None
    strategies_cfg = cfg.get("strategies") or {}
    if args.strategy == "buy_hold":
        pbo_note = "Not applicable (buy_hold or no parameter grid configured)."
        pbo_pooled_note = "Not applicable for buy_hold."
    else:
        active_ret_cols: list[pd.Series] = []
        all_ret_cols: list[pd.Series] = []
        seen_pbo_cfgs: set[tuple[str, str]] = set()
        for strat_name, strat_grid in strategies_cfg.items():
            if strat_name == "buy_hold" or strat_name not in STRATEGIES or not strat_grid:
                continue
            grid_configs = expand_grid(strat_name, strat_grid)
            for idx_cfg, g_params in enumerate(grid_configs):
                cfg_key = (strat_name, trials.canonical_params(g_params))
                if cfg_key in seen_pbo_cfgs:
                    continue
                seen_pbo_cfgs.add(cfg_key)
                g_res = backtest(
                    strategy=strat_name,
                    params=g_params,
                    cfg=cfg,
                    split_name="trainval",
                    fee=fee,
                    slippage=slippage,
                    loaded_data=loaded_data,
                )
                eq = g_res["portfolio_equity"].astype("float64")
                r_col = eq.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan)
                col_series = r_col.rename(f"{strat_name}_{idx_cfg}")
                all_ret_cols.append(col_series)
                if strat_name == args.strategy:
                    active_ret_cols.append(col_series)

        if not strategies_cfg.get(args.strategy):
            pbo_note = "Not applicable (buy_hold or no parameter grid configured)."
        elif len(active_ret_cols) < 2:
            pbo_note = "Fewer than 2 valid grid configurations for PBO."
        else:
            pbo_df = pd.concat(active_ret_cols, axis=1, join="inner").dropna(how="any")
            pbo_matrix = pbo_df.to_numpy(dtype=np.float64)

        if len(all_ret_cols) < 2:
            pbo_pooled_note = (
                "Fewer than 2 valid grid configurations across configured strategies for pooled PBO."
            )
        else:
            pbo_pooled_df = pd.concat(all_ret_cols, axis=1, join="inner").dropna(how="any")
            pbo_pooled_matrix = pbo_pooled_df.to_numpy(dtype=np.float64)

    ledger_entries = trials.load(path=ledger_path)
    stats_result = validation.statistics_section(
        base_res=base_res,
        bh_res=bh_res,
        configs_tried=n_tried,
        ledger_entries=ledger_entries,
        pbo_returns_matrix=pbo_matrix,
        pbo_note=pbo_note,
        pbo_pooled_returns_matrix=pbo_pooled_matrix,
        pbo_pooled_note=pbo_pooled_note,
        cfg=val_cfg,
        rng=np.random.default_rng(seed),
    )

    # 10. Spec Section 10 criteria
    res_2x = results_by_mult.get(2.0)
    if res_2x is None:
        res_2x = backtest(
            strategy=args.strategy,
            params=params,
            cfg=cfg,
            split_name=args.split,
            fee=2.0 * fee,
            slippage=2.0 * slippage,
            loaded_data=loaded_data,
        )

    per_coin_criteria_input = {
        sym: {
            "metrics": base_res["symbol_metrics"][sym],
            "return_2x": res_2x["symbol_metrics"][sym].get("total_return"),
            "collapsed": collapsed_per_coin[sym],
            "random_baseline": random_baseline_summary[sym],
        }
        for sym in symbols
    }
    criteria_result = validation.criteria(
        per_coin=per_coin_criteria_input,
        bh_per_coin=bh_res["symbol_metrics"],
        portfolio=base_res["portfolio_metrics"],
        bh_portfolio=bh_res["portfolio_metrics"],
        cfg=val_cfg,
        split_name=args.split,
        statistics=stats_result,
    )

    validation_payload = validation.sanitize_json(
        {
            "strategy": args.strategy,
            "params": params,
            "split": args.split,
            "symbols": symbols,
            "seed": seed,
            "random_runs": random_runs,
            "buy_hold": {
                "per_coin": bh_res["symbol_metrics"],
                "portfolio": bh_res["portfolio_metrics"],
            },
            "cost_sensitivity": cost_sensitivity,
            "break_even": {
                "per_coin": break_even_per_coin,
                "portfolio": break_even_portfolio,
            },
            "coin_contribution": coin_contrib,
            "param_sensitivity": {
                "shift": param_shift,
                "neighbours": neighbour_entries,
                "collapsed_per_coin": collapsed_per_coin,
                "collapsed_portfolio": collapsed_portfolio,
            },
            "random_baseline": random_baseline_summary,
            "yearly": {
                "per_coin": yearly_per_coin,
                "portfolio": yearly_portfolio,
            },
            "circuit_breaker": {
                "reference_only": True,
                "thresholds": cb_thresholds,
                "per_coin": cb_per_coin,
                "portfolio": cb_portfolio,
            },
            "criteria": criteria_result,
            "statistics": stats_result,
        }
    )

    extra_sections = validation.render_validation_sections(validation_payload)
    run_dir = report.write_run(
        strategy=args.strategy,
        split_name=args.split,
        config=cfg,
        symbol_equities=base_res["symbol_equities"],
        symbol_trades=base_res["symbol_trades"],
        symbol_metrics=base_res["symbol_metrics"],
        portfolio_equity=base_res["portfolio_equity"],
        portfolio_trades=base_res["portfolio_trades"],
        portfolio_metrics=base_res["portfolio_metrics"],
        data_manifest=base_res["data_manifest"],
        runs_dir=runs_dir,
        configs_tried=n_tried,
        params=params,
        seed=seed,
        extra_sections=extra_sections,
    )

    with open(run_dir / "validation.json", "w", encoding="utf-8") as f:
        json.dump(validation_payload, f, indent=2, allow_nan=False)

    if args.split == "test":
        record_test_lock(args.strategy, params, runs_dir=runs_dir)

    print(f"Validation run written to {run_dir}")
    print(f"Verdict ({args.split}): {criteria_result['verdict']}")
    print(f"Statistical tier ({args.split}): {criteria_result['statistical_tier']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crypto_bt", description="Crypto strategy backtester")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_dl = subparsers.add_parser("download", help="Download and validate Binance 1d klines")
    p_dl.add_argument("--config", default=DEFAULT_CONFIG, help="Path to YAML config file")
    p_dl.set_defaults(func=_cmd_download)

    p_run = subparsers.add_parser("run", help="Run a backtest on a split")
    p_run.add_argument(
        "--strategy",
        required=True,
        choices=sorted(STRATEGIES.keys()),
        help="Strategy name",
    )
    p_run.add_argument(
        "--split",
        required=True,
        choices=["train", "validation", "test"],
        help="Data split to evaluate",
    )
    p_run.add_argument("--config", default=DEFAULT_CONFIG, help="Path to YAML config file")
    p_run.add_argument(
        "--params",
        default="{}",
        help="Strategy parameters as a JSON object string (default: '{}')",
    )
    p_run.add_argument(
        "--i-know-test-runs-once",
        action="store_true",
        default=False,
        help="Required acknowledgement to unlock --split test",
    )
    p_run.set_defaults(func=_cmd_run)

    p_sweep = subparsers.add_parser("sweep", help="Grid-search strategy parameters on train/validation")
    p_sweep.add_argument(
        "--strategy",
        required=True,
        choices=sorted(STRATEGIES.keys()),
        help="Strategy name",
    )
    p_sweep.add_argument(
        "--split",
        required=True,
        choices=["train", "validation"],
        help="Data split to evaluate (test is not allowed)",
    )
    p_sweep.add_argument("--config", default=DEFAULT_CONFIG, help="Path to YAML config file")
    p_sweep.set_defaults(func=_cmd_sweep)

    p_val = subparsers.add_parser(
        "validate",
        help="Run full validation suite for a strategy config on a split",
    )
    p_val.add_argument(
        "--strategy",
        required=True,
        choices=sorted(STRATEGIES.keys()),
        help="Strategy name",
    )
    p_val.add_argument(
        "--params",
        default="{}",
        help="Strategy parameters as a JSON object string (default: '{}')",
    )
    p_val.add_argument(
        "--split",
        required=True,
        choices=["train", "validation", "test"],
        help="Data split to evaluate",
    )
    p_val.add_argument("--config", default=DEFAULT_CONFIG, help="Path to YAML config file")
    p_val.add_argument(
        "--i-know-test-runs-once",
        action="store_true",
        default=False,
        help="Required acknowledgement to unlock --split test",
    )
    p_val.add_argument(
        "--allow-dirty",
        action="store_true",
        default=False,
        help="Allow running --split test with uncommitted changes or unknown git status",
    )
    p_val.set_defaults(func=_cmd_validate)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
