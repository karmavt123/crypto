"""Command-line interface, backtest runner, sweep, and test-lock helpers."""

from __future__ import annotations

import argparse
import hashlib
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import yaml

from crypto_bt import data, engine, forward, metrics, ml, portfolio, report, timeframe, trials, validation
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
    only the rows inside the requested split using end-exclusive ``day + 1d``
    boundaries so intraday bars on boundary dates are preserved:
      - train:        index < train_end + 1d
      - train_wf:     train_wf_start <= index < train_end + 1d (warmup: index < train_end + 1d)
      - validation:   train_end + 1d <= index < validation_end + 1d
      - trainval:     index < validation_end + 1d (internal; continuous)
      - test/holdout: index >= validation_end + 1d
    """
    split_cfg = cfg["split"]
    train_end = _match_tz(pd.Timestamp(split_cfg["train_end"]), df.index)
    val_end = _match_tz(pd.Timestamp(split_cfg["validation_end"]), df.index)
    one_day = pd.Timedelta(days=1)
    train_cutoff = train_end + one_day
    val_cutoff = val_end + one_day

    if name == "train":
        warmup_df = df.loc[df.index < train_cutoff]
        split_df = warmup_df
    elif name == "train_wf":
        wf_start_raw = split_cfg.get("train_wf_start")
        if wf_start_raw is None or str(wf_start_raw).strip() == "":
            raise ValueError("Split 'train_wf' requires split.train_wf_start in config")
        wf_start = _match_tz(pd.Timestamp(wf_start_raw), df.index)
        warmup_df = df.loc[df.index < train_cutoff]
        split_df = df.loc[(df.index >= wf_start) & (df.index < train_cutoff)]
    elif name == "validation":
        warmup_df = df.loc[df.index < val_cutoff]
        split_df = df.loc[(df.index >= train_cutoff) & (df.index < val_cutoff)]
    elif name == "trainval":
        warmup_df = df.loc[df.index < val_cutoff]
        split_df = warmup_df
    elif name == "test":
        warmup_df = df
        split_df = df.loc[df.index >= val_cutoff]
    elif name == "holdout":
        holdout_end_raw = split_cfg.get("holdout_end")
        if holdout_end_raw is not None and str(holdout_end_raw).strip() != "":
            holdout_end = _match_tz(pd.Timestamp(holdout_end_raw), df.index)
            holdout_cutoff = holdout_end + one_day
            warmup_df = df.loc[df.index < holdout_cutoff]
            split_df = df.loc[(df.index >= val_cutoff) & (df.index < holdout_cutoff)]
        else:
            warmup_df = df
            split_df = df.loc[df.index >= val_cutoff]
    else:
        raise ValueError(
            f"Unknown split {name!r}; expected 'train', 'train_wf', 'validation', 'trainval', 'test', or 'holdout'"
        )

    return warmup_df, split_df


def split_sha256(split_df: pd.DataFrame) -> str:
    """SHA-256 of the split's timestamps and OHLCV values (stable when the data file grows later)."""
    h = hashlib.sha256()
    h.update(split_df.index.asi8.tobytes())
    cols = ["open", "high", "low", "close", "volume"]
    h.update(split_df[cols].to_numpy(dtype=np.float64).tobytes())
    return h.hexdigest()


def get_final_split(cfg: dict) -> str:
    """Return configured final split name ('test' or 'holdout', default 'test')."""
    final = str((cfg.get("split") or {}).get("final_split", "test"))
    if final not in ("test", "holdout"):
        raise ValueError(f"Invalid split.final_split {final!r}; expected 'test' or 'holdout'")
    return final


def _resolve_runs_dir(runs_dir: str | Path | None = None) -> Path:
    return Path(runs_dir) if runs_dir is not None else RUNS_DIR


def _config_ledger_path(cfg: dict, runs_dir: Path) -> Path:
    interval = cfg["market"].get("interval", "1d")
    ledger_name = (cfg.get("validation") or {}).get("ledger_name")
    return trials.ledger_path(interval, runs_dir=runs_dir, ledger_name=ledger_name)


def find_latest_controls(
    runs_dir: Path,
    params: dict | None,
    config_sha256: str,
    split_name: str,
    data_sha256: dict[str, str] | None = None,
) -> tuple[dict | None, Path | None]:
    """Find the newest matching controls.json in ``runs_dir`` (Q6, R10)."""
    if not runs_dir.exists():
        return None, None

    target_canon = trials.canonical_params(params)
    matches: list[tuple[str, str, dict, Path]] = []
    for p in runs_dir.glob("*_ml_controls*/controls.json"):
        try:
            with open(p, "r", encoding="utf-8") as f:
                obj = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(obj, dict):
            continue
        if trials.canonical_params(obj.get("params")) != target_canon:
            continue
        if obj.get("config_sha256") != config_sha256:
            continue
        if obj.get("split") != split_name:
            continue
        if data_sha256 is not None:
            stored_data_sha = obj.get("data_sha256")
            if isinstance(stored_data_sha, dict) and stored_data_sha != data_sha256:
                continue
        ts_key = str(obj.get("timestamp_utc") or "")
        matches.append((ts_key, p.parent.name, obj, p))

    if not matches:
        return None, None
    matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, _, best_obj, best_path = matches[0]
    return best_obj, best_path


def _validate_train_wf_config(cfg: dict) -> int:
    wf_start_raw = (cfg.get("split") or {}).get("train_wf_start")
    if wf_start_raw is None or str(wf_start_raw).strip() == "":
        print(
            "Error: --split train_wf requires split.train_wf_start in config.",
            file=sys.stderr,
        )
        return 2
    try:
        pd.Timestamp(wf_start_raw)
    except (TypeError, ValueError) as exc:
        print(
            f"Error: invalid split.train_wf_start {wf_start_raw!r}: {exc}",
            file=sys.stderr,
        )
        return 2
    return 0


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


def holdout_lock_path(runs_dir: str | Path | None = None) -> Path:
    return _resolve_runs_dir(runs_dir) / "holdout_lock.json"


def holdout_lock_key(strategy: str, interval: str) -> str:
    return f"{strategy}@{interval}"


def load_holdout_lock(runs_dir: str | Path | None = None) -> dict[str, dict]:
    p = holdout_lock_path(runs_dir)
    if not p.exists():
        return {}
    with open(p, "r", encoding="utf-8") as f:
        obj = json.load(f)
    if not isinstance(obj, dict):
        raise ValueError(f"Invalid holdout lock file format at {p}")
    return obj


def check_holdout_lock(
    strategy: str,
    interval: str,
    runs_dir: str | Path | None = None,
) -> None:
    """Raise RuntimeError if (strategy, interval) has already been evaluated on holdout."""
    lock = load_holdout_lock(runs_dir)
    key = holdout_lock_key(strategy, interval)
    if key in lock:
        prev = lock[key]
        raise RuntimeError(
            f"Holdout split already run for {key!r} "
            f"(timestamp={prev.get('timestamp')}, params={prev.get('params')}). "
            f"Refusing to run holdout a second time (lock: {holdout_lock_path(runs_dir)})."
        )


def record_holdout_lock(
    strategy: str,
    interval: str,
    params: dict | None,
    config: dict,
    runs_dir: str | Path | None = None,
    timestamp: datetime | None = None,
    git_commit: str | None = None,
    data_manifest: dict | None = None,
) -> dict[str, dict]:
    """Record a successful holdout-split run for (strategy, interval) in holdout_lock.json."""
    lock = load_holdout_lock(runs_dir)
    now_utc = timestamp or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    data_summary: dict[str, dict] = {}
    if data_manifest is not None:
        for sym, info in data_manifest.items():
            data_summary[sym] = {
                "split_first_date": info.get("split_first_date"),
                "split_last_date": info.get("split_last_date"),
                "split_rows": info.get("split_rows"),
                "sha256": info.get("sha256"),
                "split_sha256": info.get("split_sha256"),
            }

    holdout_end_raw = (config.get("split") or {}).get("holdout_end")
    holdout_end_val = (
        str(holdout_end_raw)
        if holdout_end_raw is not None and str(holdout_end_raw).strip() != ""
        else None
    )

    key = holdout_lock_key(strategy, interval)
    lock[key] = {
        "timestamp": now_utc.isoformat(),
        "params": dict(params) if params is not None else {},
        "git_commit": git_commit if git_commit is not None else report._git_commit(),
        "config_sha256": report.config_sha256(config),
        "holdout_end": holdout_end_val,
        "data": data_summary,
    }
    p = holdout_lock_path(runs_dir)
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
    signal_delay: int = 0,
    start_offset: pd.Timedelta | None = None,
) -> dict:
    """Run a strategy across all configured symbols and combine into a portfolio.

    Optional timing-sensitivity controls (defaulting to standard behaviour):
      - ``signal_delay``: shift the full warm-up signal forward by ``signal_delay``
        bars (fill value 0) before slicing to the split index.
      - ``start_offset``: drop rows before ``split_df.index[0] + start_offset``
        from each symbol's split (warm-up is unchanged).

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

    delay = int(signal_delay)
    if delay < 0:
        raise ValueError(f"signal_delay must be non-negative, got {signal_delay!r}")
    offset = pd.Timedelta(start_offset) if start_offset is not None else None
    if offset is not None and offset < pd.Timedelta(0):
        raise ValueError(f"start_offset must be non-negative, got {start_offset!r}")

    strategy_fn = STRATEGIES[strategy]
    strategy_params = dict(params) if params is not None else {}

    symbols = cfg["market"]["symbols"]
    interval = cfg["market"].get("interval", "1d")
    ppy = timeframe.periods_per_year(interval)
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
        if delay > 0:
            full_sig = full_sig.shift(delay, fill_value=0).astype(np.int64)
        if offset is not None and offset > pd.Timedelta(0):
            cutoff = split_df.index[0] + offset
            split_df = split_df.loc[split_df.index >= cutoff]
            if split_df.empty:
                raise ValueError(
                    f"No rows for {symbol} in split {split_name!r} after start_offset={offset}"
                )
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
        symbol_metrics[symbol] = metrics.compute(
            eq_series,
            annotated_trades,
            initial=initial,
            periods_per_year=ppy,
        )
        filled_bars = int(df["filled"].sum()) if "filled" in df.columns else 0
        if "filled" in split_df.columns:
            filled_col = split_df["filled"]
            fills_on_filled = int(
                sum(1 for trade in raw_trades if bool(filled_col.iloc[int(trade["index"])]))
            )
        else:
            fills_on_filled = 0
        data_manifest[symbol] = {
            "path": str(p),
            "sha256": sha,
            "first_date": df.index[0].isoformat(),
            "last_date": df.index[-1].isoformat(),
            "split_first_date": split_df.index[0].isoformat(),
            "split_last_date": split_df.index[-1].isoformat(),
            "split_rows": len(split_df),
            "filled_bars": filled_bars,
            "fills_on_filled_bars": fills_on_filled,
            "split_sha256": split_sha256(split_df),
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
        periods_per_year=ppy,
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
    use_cache = bool(getattr(args, "use_cache", False))

    for symbol in symbols:
        df = data.download_symbol(symbol, interval=interval, use_cache=use_cache)
        p = data.processed_path(symbol, interval=interval)
        sha = data.file_sha256(p)
        extra = f" filled={int(df['filled'].sum())}" if "filled" in df.columns else ""
        print(
            f"{symbol}: {len(df)} bars "
            f"({df.index[0].date()} .. {df.index[-1].date()}){extra} sha256={sha[:12]}"
        )
    return 0


def _prepare_eval_args(
    args: argparse.Namespace,
    runs_dir: Path,
    *,
    allow_test: bool,
    cfg: dict | None = None,
) -> tuple[dict | None, int]:
    """Validate final-split policy/lock and parse --params JSON for run and validate."""
    if args.split in ("test", "holdout"):
        if not allow_test:
            print(
                f"Error: --split {args.split} is not allowed for 'run'. "
                f"Use 'validate --split {args.split} --i-know-test-runs-once' "
                f"(only 'validate' may evaluate the {args.split} split and produce the Section 10 verdict).",
                file=sys.stderr,
            )
            return None, 2

        try:
            final_split = get_final_split(cfg) if cfg is not None else "test"
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return None, 2

        if args.split != final_split:
            print(
                f"Error: --split {args.split} is not allowed for this config "
                f"(split.final_split is {final_split!r}; use --split {final_split}).",
                file=sys.stderr,
            )
            return None, 2

        if not getattr(args, "i_know_test_runs_once", False):
            print(
                f"Error: --split {args.split} requires --i-know-test-runs-once "
                f"({args.split} split must only be run once after parameters are locked).",
                file=sys.stderr,
            )
            return None, 2
        try:
            if args.split == "test":
                check_test_lock(args.strategy, runs_dir=runs_dir)
            else:
                interval = (cfg or {}).get("market", {}).get("interval", "1d")
                check_holdout_lock(args.strategy, interval=interval, runs_dir=runs_dir)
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
    if args.split == "train_wf":
        wf_err = _validate_train_wf_config(cfg)
        if wf_err != 0:
            return wf_err
    interval = cfg["market"].get("interval", "1d")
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

    lp = _config_ledger_path(cfg, runs_dir)
    sd = trials.compute_sharpe_daily(result["portfolio_equity"])
    trials.record(
        strategy=args.strategy,
        params=params,
        split=args.split,
        sharpe_daily=sd,
        num_trades=result["portfolio_metrics"].get("num_trades"),
        interval=interval,
        path=lp,
    )
    n_tried = trials.configs_tried(path=lp)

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


def _equity_years(eq: pd.Series, bars_per_day: float = 1.0) -> float:
    n = len(eq)
    if n < 2:
        return 0.0
    if isinstance(eq.index, pd.DatetimeIndex):
        days = (eq.index[-1] - eq.index[0]).total_seconds() / 86400.0
    else:
        days = float(n - 1) / bars_per_day
    return float(days / 365.0)


def _cmd_sweep(args: argparse.Namespace) -> int:
    if args.split not in ("train", "train_wf", "validation"):
        print(
            f"Error: sweep only allows --split train, train_wf, or validation, got {args.split!r}",
            file=sys.stderr,
        )
        return 2

    runs_dir = _resolve_runs_dir()
    cfg = load_config(args.config)
    if args.split == "train_wf":
        wf_err = _validate_train_wf_config(cfg)
        if wf_err != 0:
            return wf_err
    symbols = cfg["market"]["symbols"]
    interval = cfg["market"].get("interval", "1d")
    bpd = timeframe.bars_per_day(interval)
    fee = float(cfg["costs"]["fee_per_side"])
    slippage = float(cfg["costs"]["slippage_per_side"])
    val_cfg = {**validation.DEFAULT_VALIDATION_CFG, **(cfg.get("validation") or {})}
    min_trades_inf = int(val_cfg.get("min_trades_inference", 0))
    min_trades_sel = int(val_cfg.get("min_trades_select", 0))
    min_trades_eff = max(min_trades_inf, min_trades_sel)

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

    lp = _config_ledger_path(cfg, runs_dir)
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
        pm = res["portfolio_metrics"]
        sd = trials.compute_sharpe_daily(res["portfolio_equity"])
        trials.record(
            strategy=args.strategy,
            params=params,
            split=args.split,
            sharpe_daily=sd,
            num_trades=pm.get("num_trades"),
            interval=interval,
            path=lp,
        )

        row: dict[str, object] = {"params": trials.canonical_params(params)}
        for symbol in symbols:
            sm = res["symbol_metrics"][symbol]
            for field in SWEEP_METRIC_FIELDS:
                row[f"{symbol}_{field}"] = sm.get(field)
            sym_years = _equity_years(res["symbol_equities"][symbol], bars_per_day=bpd)
            sym_nt = sm.get("num_trades")
            row[f"{symbol}_trades_per_year"] = (
                float(sym_nt / sym_years) if (sym_nt is not None and sym_years > 0.0) else None
            )

        for field in SWEEP_METRIC_FIELDS:
            row[f"portfolio_{field}"] = pm.get(field)
        port_years = _equity_years(res["portfolio_equity"], bars_per_day=bpd)
        port_nt = pm.get("num_trades")
        port_tpy = (
            float(port_nt / port_years) if (port_nt is not None and port_years > 0.0) else None
        )
        row["portfolio_trades_per_year"] = port_tpy
        row["num_trades"] = port_nt
        row["trades_per_year"] = port_tpy

        evaluated.append(
            {
                "params": params,
                "row": row,
                "symbol_metrics": res["symbol_metrics"],
                "portfolio_metrics": pm,
            }
        )

    evaluated.sort(key=_sharpe_sort_key)
    eligible = [
        item
        for item in evaluated
        if int(item["portfolio_metrics"].get("num_trades") or 0) >= min_trades_eff
    ]
    best = eligible[0] if eligible else None

    now_utc = datetime.now(timezone.utc)
    ts_slug = now_utc.strftime("%Y%m%dT%H%M%SZ")
    interval_suffix = "" if interval == "1d" else f"_{interval}"
    sweep_dir = report.create_unique_dir(
        runs_dir / f"{ts_slug}_{args.strategy}_sweep_{args.split}{interval_suffix}"
    )

    rows = [item["row"] for item in evaluated]
    pd.DataFrame(rows).to_csv(sweep_dir / "sweep.csv", index=False)

    if best is None:
        best_payload: dict[str, object] = {
            "timestamp_utc": now_utc.isoformat(),
            "strategy": args.strategy,
            "split": args.split,
            "interval": interval,
            "min_trades_inference": min_trades_inf,
            "min_trades_select": min_trades_sel,
            "min_trades_threshold": min_trades_eff,
            "best": None,
            "params": None,
            "portfolio_metrics": None,
            "symbol_metrics": None,
            "message": (
                f"No config met selection threshold={min_trades_eff} "
                f"(max(min_trades_inference={min_trades_inf}, min_trades_select={min_trades_sel}); "
                f"all {len(evaluated)} configs had fewer portfolio round trips)."
            ),
            "configs_evaluated": len(evaluated),
            "configs_eligible": 0,
            "configs_tried": trials.configs_tried(path=lp),
        }
    else:
        best_payload = {
            "timestamp_utc": now_utc.isoformat(),
            "strategy": args.strategy,
            "split": args.split,
            "interval": interval,
            "min_trades_inference": min_trades_inf,
            "min_trades_select": min_trades_sel,
            "min_trades_threshold": min_trades_eff,
            "params": best["params"],
            "portfolio_metrics": best["portfolio_metrics"],
            "symbol_metrics": best["symbol_metrics"],
            "configs_evaluated": len(evaluated),
            "configs_eligible": len(eligible),
            "configs_tried": trials.configs_tried(path=lp),
        }
    with open(sweep_dir / "best.json", "w", encoding="utf-8") as f:
        json.dump(best_payload, f, indent=2)

    print(f"Sweep written to {sweep_dir}")
    if best is None:
        print(
            f"Best config ({args.strategy}, {args.split}): None — "
            f"no config met selection threshold={min_trades_eff} "
            f"(max(min_trades_inference={min_trades_inf}, min_trades_select={min_trades_sel}); "
            f"all {len(evaluated)} configs below threshold)."
        )
    else:
        best_sharpe = best["portfolio_metrics"].get("sharpe")
        sharpe_str = "N/A" if best_sharpe is None else f"{best_sharpe:.4f}"
        print(
            f"Best config ({args.strategy}, {args.split}): "
            f"{trials.canonical_params(best['params'])} (portfolio Sharpe={sharpe_str}; "
            f"threshold={min_trades_eff} "
            f"[min_trades_inference={min_trades_inf}, min_trades_select={min_trades_sel}])"
        )
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    runs_dir = _resolve_runs_dir()
    cfg = load_config(args.config)

    params, err_code = _prepare_eval_args(args, runs_dir, allow_test=True, cfg=cfg)
    if err_code != 0 or params is None:
        return err_code

    git_dirty = report._git_dirty()
    if git_dirty is not False:
        reason = (
            "git status is unknown (not a git repo or git unavailable)"
            if git_dirty is None
            else "git working tree has uncommitted changes"
        )
        if args.split in ("test", "holdout") and not getattr(args, "allow_dirty", False):
            print(
                f"Error: refusing to run --split {args.split} because {reason}. "
                "Commit changes first, or pass --allow-dirty to override.",
                file=sys.stderr,
            )
            return 2
        print(
            f"Warning: {reason}; validation run may not be reproducible.",
            file=sys.stderr,
        )

    if args.split == "train_wf":
        wf_err = _validate_train_wf_config(cfg)
        if wf_err != 0:
            return wf_err

    holdout_end_raw = (cfg.get("split") or {}).get("holdout_end")
    if args.split == "holdout":
        if holdout_end_raw is None or str(holdout_end_raw).strip() == "":
            print(
                "Error: --split holdout requires split.holdout_end in config "
                "(SPEC 8.1.1 rule 5: holdout end date must be frozen).",
                file=sys.stderr,
            )
            return 2
        try:
            pd.Timestamp(holdout_end_raw)
        except (TypeError, ValueError) as exc:
            print(
                f"Error: invalid split.holdout_end {holdout_end_raw!r}: {exc}",
                file=sys.stderr,
            )
            return 2

    val_cfg = {**validation.DEFAULT_VALIDATION_CFG, **(cfg.get("validation") or {})}
    seed = int(val_cfg["seed"])
    random_runs = int(val_cfg["random_runs"])
    cost_multipliers = [float(m) for m in val_cfg["cost_multipliers"]]
    param_shift = float(val_cfg["param_shift"])
    cb_thresholds = [float(t) for t in val_cfg["circuit_breaker_thresholds"]]
    min_trades_inf = int(val_cfg.get("min_trades_inference", 0))

    symbols = list(cfg["market"]["symbols"])
    interval = cfg["market"].get("interval", "1d")
    ppy = timeframe.periods_per_year(interval)
    fee = float(cfg["costs"]["fee_per_side"])
    slippage = float(cfg["costs"]["slippage_per_side"])
    initial = float(cfg["capital"]["initial_usdt"])

    loaded_data: dict[str, tuple[pd.DataFrame, Path, str]] = {}
    for symbol in symbols:
        df = data.load(symbol, interval=interval)
        p = data.processed_path(symbol, interval=interval)
        loaded_data[symbol] = (df, p, data.file_sha256(p))

    if args.split == "holdout":
        interval_td = timeframe.interval_timedelta(interval)
        for symbol in symbols:
            df, _, _ = loaded_data[symbol]
            if df.empty:
                print(
                    f"Error: no data loaded for {symbol}; cannot cover split.holdout_end={holdout_end_raw!r}.",
                    file=sys.stderr,
                )
                return 2
            holdout_end_ts = _match_tz(pd.Timestamp(holdout_end_raw), df.index)
            required_last_bar = holdout_end_ts + pd.Timedelta(days=1) - interval_td
            actual_last_bar = df.index[-1]
            if actual_last_bar < required_last_bar:
                print(
                    f"Error: data for {symbol} ends at {actual_last_bar.isoformat()}, "
                    f"which is earlier than required last bar {required_last_bar.isoformat()} "
                    f"for split.holdout_end={holdout_end_raw!r} (interval={interval}). "
                    "Refusing to run holdout until data covers the full last day.",
                    file=sys.stderr,
                )
                return 2

    strategy_fn = STRATEGIES[args.strategy]
    warmup_dfs: dict[str, pd.DataFrame] = {}
    split_dfs: dict[str, pd.DataFrame] = {}
    split_signals: dict[str, np.ndarray] = {}
    for symbol in symbols:
        df, _, _ = loaded_data[symbol]
        warmup_df, split_df = split(df, cfg, args.split)
        if split_df.empty:
            raise ValueError(f"No rows for {symbol} in split {args.split!r}")
        full_sig = strategy_fn(warmup_df, **params)
        warmup_dfs[symbol] = warmup_df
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
    lp = _config_ledger_path(cfg, runs_dir)
    trials.record(
        strategy=args.strategy,
        params=params,
        split=args.split,
        sharpe_daily=trials.compute_sharpe_daily(base_res["portfolio_equity"]),
        num_trades=base_res["portfolio_metrics"].get("num_trades"),
        interval=interval,
        path=lp,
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
        num_trades=bh_res["portfolio_metrics"].get("num_trades"),
        interval=interval,
        path=lp,
    )
    n_tried = trials.configs_tried(path=lp)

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

    # 4. Parameter sensitivity (not recorded in ledger)
    strategies_cfg = cfg.get("strategies") or {}
    ml_grid = strategies_cfg.get(args.strategy) if args.strategy == "ml_walkforward" else None
    neighbour_configs = validation.param_neighbours(
        args.strategy, params, param_shift, grid=ml_grid
    )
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

    # 4b. Timing sensitivity (not recorded in ledger)
    is_subdaily = timeframe.interval_timedelta(interval) < pd.Timedelta(days=1)
    timing_specs: list[tuple[str, str, int, pd.Timedelta | None]] = [
        ("delay_1bar", "+1 bar execution delay", 1, None),
        ("delay_2bar", "+2 bars execution delay", 2, None),
        ("delay_3bar", "+3 bars execution delay", 3, None),
        ("delay_6bar", "+6 bars execution delay", 6, None),
    ]
    if is_subdaily:
        timing_specs.extend(
            [
                ("start_shift_1h", "Split start +1h", 0, pd.Timedelta(hours=1)),
                ("start_shift_12h", "Split start +12h", 0, pd.Timedelta(hours=12)),
            ]
        )

    base_pm = base_res["portfolio_metrics"]
    timing_variants: list[dict] = []
    for var_key, var_label, d_bars, s_off in timing_specs:
        try:
            v_res = backtest(
                strategy=args.strategy,
                params=params,
                cfg=cfg,
                split_name=args.split,
                fee=fee,
                slippage=slippage,
                loaded_data=loaded_data,
                signal_delay=d_bars,
                start_offset=s_off,
            )
            v_pm = v_res["portfolio_metrics"]
            v_ret = v_pm.get("total_return")
            v_shp = v_pm.get("sharpe")
            b_ret = base_pm.get("total_return")
            b_shp = base_pm.get("sharpe")
            timing_variants.append(
                {
                    "key": var_key,
                    "label": var_label,
                    "signal_delay": d_bars,
                    "start_offset": str(s_off) if s_off is not None else None,
                    "total_return": v_ret,
                    "sharpe": v_shp,
                    "num_trades": v_pm.get("num_trades"),
                    "delta_return": (
                        float(v_ret) - float(b_ret)
                        if validation._is_finite_num(v_ret) and validation._is_finite_num(b_ret)
                        else None
                    ),
                    "delta_sharpe": (
                        float(v_shp) - float(b_shp)
                        if validation._is_finite_num(v_shp) and validation._is_finite_num(b_shp)
                        else None
                    ),
                }
            )
        except ValueError as exc:
            timing_variants.append(
                {
                    "key": var_key,
                    "label": var_label,
                    "signal_delay": d_bars,
                    "start_offset": str(s_off) if s_off is not None else None,
                    "total_return": None,
                    "sharpe": None,
                    "num_trades": None,
                    "delta_return": None,
                    "delta_sharpe": None,
                    "error": str(exc),
                }
            )

    timing_sensitivity = {
        "interval": interval,
        "is_subdaily": is_subdaily,
        "base": {
            "total_return": base_pm.get("total_return"),
            "sharpe": base_pm.get("sharpe"),
            "num_trades": base_pm.get("num_trades"),
        },
        "variants": timing_variants,
    }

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
            periods_per_year=ppy,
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
        periods_per_year=ppy,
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

    # 9. Statistical inference (bootstrap CIs, DSR, PBO, pooled PBO, SPA/Holm)
    pbo_matrix: np.ndarray | None = None
    pbo_note: str | None = None
    pbo_n_excluded = 0
    pbo_pooled_matrix: np.ndarray | None = None
    pbo_pooled_note: str | None = None
    pbo_pooled_n_excluded = 0
    mt_excess_matrix: np.ndarray | None = None
    mt_n_excluded = 0
    mt_evaluated_idx: int | None = None
    mt_note: str | None = None

    pbo_start_raw = val_cfg.get("pbo_start")
    pbo_start_ts: pd.Timestamp | None = None
    if pbo_start_raw is not None and str(pbo_start_raw).strip() != "":
        pbo_start_ts = pd.Timestamp(pbo_start_raw)

    if args.strategy == "buy_hold":
        pbo_note = "Not applicable (buy_hold or no parameter grid configured)."
        pbo_pooled_note = "Not applicable for buy_hold."
        mt_note = "Not applicable for buy_hold."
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
                g_trades = int(g_res["portfolio_metrics"].get("num_trades") or 0)
                if g_trades < min_trades_inf:
                    pbo_pooled_n_excluded += 1
                    if strat_name == args.strategy:
                        pbo_n_excluded += 1
                    continue
                r_col = validation.daily_returns(g_res["portfolio_equity"])
                if pbo_start_ts is not None and isinstance(r_col.index, pd.DatetimeIndex):
                    r_col = r_col.loc[r_col.index >= _match_tz(pbo_start_ts, r_col.index)]
                col_series = r_col.rename(f"{strat_name}_{idx_cfg}")
                all_ret_cols.append(col_series)
                if strat_name == args.strategy:
                    active_ret_cols.append(col_series)

        if not strategies_cfg.get(args.strategy):
            pbo_note = "Not applicable (buy_hold or no parameter grid configured)."
        elif len(active_ret_cols) < 2:
            if pbo_n_excluded > 0:
                pbo_note = (
                    f"Fewer than 2 valid grid configurations for PBO after excluding "
                    f"{pbo_n_excluded} with < {min_trades_inf} trades."
                )
            else:
                pbo_note = "Fewer than 2 valid grid configurations for PBO."
        else:
            pbo_df = pd.concat(active_ret_cols, axis=1, join="inner").dropna(how="any")
            pbo_matrix = pbo_df.to_numpy(dtype=np.float64)

        if len(all_ret_cols) < 2:
            if pbo_pooled_n_excluded > 0:
                pbo_pooled_note = (
                    f"Fewer than 2 valid grid configurations across configured strategies for pooled PBO "
                    f"after excluding {pbo_pooled_n_excluded} with < {min_trades_inf} trades."
                )
            else:
                pbo_pooled_note = (
                    "Fewer than 2 valid grid configurations across configured strategies for pooled PBO."
                )
        else:
            pbo_pooled_df = pd.concat(all_ret_cols, axis=1, join="inner").dropna(how="any")
            pbo_pooled_matrix = pbo_pooled_df.to_numpy(dtype=np.float64)

        # Multiple testing (SPA / Holm) over all configured grids on the evaluated split
        eval_cfg_key = (args.strategy, trials.canonical_params(params))
        seen_mt_cfgs: set[tuple[str, str]] = set()
        mt_kept_keys: list[tuple[str, str]] = []
        mt_kept_cols: list[pd.Series] = []
        for strat_name, strat_grid in strategies_cfg.items():
            if strat_name == "buy_hold" or strat_name not in STRATEGIES or not strat_grid:
                continue
            grid_configs = expand_grid(strat_name, strat_grid)
            for idx_cfg, g_params in enumerate(grid_configs):
                cfg_key = (strat_name, trials.canonical_params(g_params))
                if cfg_key in seen_mt_cfgs:
                    continue
                seen_mt_cfgs.add(cfg_key)
                if cfg_key == eval_cfg_key:
                    g_res = base_res
                else:
                    g_res = backtest(
                        strategy=strat_name,
                        params=g_params,
                        cfg=cfg,
                        split_name=args.split,
                        fee=fee,
                        slippage=slippage,
                        loaded_data=loaded_data,
                    )
                g_trades = int(g_res["portfolio_metrics"].get("num_trades") or 0)
                if g_trades < min_trades_inf:
                    mt_n_excluded += 1
                    continue
                r_col = validation.daily_returns(g_res["portfolio_equity"])
                mt_kept_keys.append(cfg_key)
                mt_kept_cols.append(r_col.rename(f"mt_{len(mt_kept_cols)}"))

        if mt_kept_cols:
            bh_daily = validation.daily_returns(bh_res["portfolio_equity"]).rename("__bh__")
            mt_df = pd.concat([bh_daily] + mt_kept_cols, axis=1, join="inner").dropna(how="any")
            bh_arr = mt_df["__bh__"].to_numpy(dtype=np.float64)
            strat_cols = [s.name for s in mt_kept_cols]
            strat_arr = mt_df[strat_cols].to_numpy(dtype=np.float64)
            # shortcut: vol scaling is estimated once on the full sample, not re-estimated per bootstrap draw
            mt_excess_matrix = validation.vol_matched_excess(strat_arr, bh_arr)
            if eval_cfg_key in mt_kept_keys:
                mt_evaluated_idx = mt_kept_keys.index(eval_cfg_key)
        else:
            if mt_n_excluded > 0:
                mt_note = (
                    f"No grid configurations met min_trades_inference={min_trades_inf} "
                    f"on split {args.split!r}."
                )
            else:
                mt_note = "No parameter grids configured for multiple-testing adjustment."

    # 9b. Optional frozen baseline comparison at 1x and 2x costs (Q2, R5, R12; never recorded in ledger)
    baseline_cfg = cfg.get("baseline")
    baseline_res_1x: dict | None = None
    baseline_res_2x: dict | None = None
    baseline_strategy: str | None = None
    baseline_params: dict | None = None
    if isinstance(baseline_cfg, dict) and baseline_cfg.get("strategy"):
        baseline_strategy = str(baseline_cfg["strategy"])
        baseline_params = dict(baseline_cfg.get("params") or {})
        baseline_res_1x = backtest(
            strategy=baseline_strategy,
            params=baseline_params,
            cfg=cfg,
            split_name=args.split,
            fee=fee,
            slippage=slippage,
            loaded_data=loaded_data,
        )
        baseline_res_2x = backtest(
            strategy=baseline_strategy,
            params=baseline_params,
            cfg=cfg,
            split_name=args.split,
            fee=2.0 * fee,
            slippage=2.0 * slippage,
            loaded_data=loaded_data,
        )

    # 9c. Optional project-wide DSR ledgers (Q3, R5)
    project_ledgers_cfg = val_cfg.get("project_ledgers")
    project_ledger_lists: list[list[dict]] | None = None
    project_ledger_names: list[str] | None = None
    if project_ledgers_cfg:
        project_ledger_names = [str(name) for name in project_ledgers_cfg]
        project_ledger_lists = []
        for name in project_ledger_names:
            p_led = Path(name)
            resolved_p = p_led if p_led.is_absolute() else (runs_dir / p_led)
            project_ledger_lists.append(trials.load(path=resolved_p))

    ledger_entries = trials.load(path=lp)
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
        pbo_n_excluded=pbo_n_excluded,
        pbo_pooled_n_excluded=pbo_pooled_n_excluded,
        mt_excess_matrix=mt_excess_matrix,
        mt_n_excluded=mt_n_excluded,
        mt_evaluated_idx=mt_evaluated_idx,
        mt_note=mt_note,
        mt_rng=np.random.default_rng(seed + 1),
        mt_benchmark="buy_hold_vol_matched",
        base_res_2x=res_2x if baseline_res_1x is not None else None,
        baseline_res_1x=baseline_res_1x,
        baseline_res_2x=baseline_res_2x,
        baseline_strategy=baseline_strategy,
        baseline_params=baseline_params,
        baseline_rng=np.random.default_rng(seed + 2) if baseline_res_1x is not None else None,
        project_ledger_lists=project_ledger_lists,
        project_ledger_names=project_ledger_names,
    )

    # 10. Spec Section 10 criteria
    per_coin_criteria_input = {
        sym: {
            "metrics": base_res["symbol_metrics"][sym],
            "return_2x": res_2x["symbol_metrics"][sym].get("total_return"),
            "collapsed": collapsed_per_coin[sym],
            "random_baseline": random_baseline_summary[sym],
        }
        for sym in symbols
    }
    holdout_gate_result: dict | None = None
    if args.split == "holdout":
        min_rt = int(
            val_cfg.get("min_round_trips", validation.DEFAULT_VALIDATION_CFG["min_round_trips"])
        )
        holdout_gate_result = validation.holdout_gate(
            portfolio=base_res["portfolio_metrics"],
            bh_portfolio=bh_res["portfolio_metrics"],
            return_2x_portfolio=res_2x["portfolio_metrics"].get("total_return"),
            coin_contrib=coin_contrib,
            min_round_trips=min_rt,
        )

    criteria_result = validation.criteria(
        per_coin=per_coin_criteria_input,
        bh_per_coin=bh_res["symbol_metrics"],
        portfolio=base_res["portfolio_metrics"],
        bh_portfolio=bh_res["portfolio_metrics"],
        cfg=val_cfg,
        split_name=args.split,
        statistics=stats_result,
        holdout_gate=holdout_gate_result,
    )

    # 10b. ML classification diagnostics (R6) and ML criteria block (Q4, Q5, R7)
    ml_diagnostics: dict | None = None
    ml_criteria_result: dict | None = None
    if args.strategy == "ml_walkforward":
        min_hist = int(params.get("min_history_months", 12))
        symbol_probas = {
            sym: ml.walk_forward_proba(
                warmup_dfs[sym],
                model=str(params["model"]),
                H=int(params["H"]),
                min_history_months=min_hist,
                cache_dir=ml.default_cache_dir(),
            )
            for sym in symbols
        }
        ml_diagnostics = ml.classification_diagnostics(
            symbol_probas=symbol_probas,
            symbol_split_dfs=split_dfs,
            H=int(params["H"]),
        )
        if args.split != "holdout":
            data_shas = {sym: loaded_data[sym][2] for sym in symbols}
            controls_obj, controls_file = find_latest_controls(
                runs_dir=runs_dir,
                params=params,
                config_sha256=report.config_sha256(cfg),
                split_name=args.split,
                data_sha256=data_shas,
            )
            max_tpy = float(val_cfg.get("max_trades_per_coin_year", 60.0))
            ml_criteria_result = validation.ml_criteria(
                criteria_result=criteria_result,
                symbol_metrics=base_res["symbol_metrics"],
                portfolio_metrics=base_res["portfolio_metrics"],
                bh_symbol_metrics=bh_res["symbol_metrics"],
                bh_portfolio_metrics=bh_res["portfolio_metrics"],
                statistics=stats_result,
                controls=controls_obj,
                controls_path=str(controls_file) if controls_file is not None else None,
                max_trades_per_coin_year=max_tpy,
            )

    param_sensitivity_payload: dict[str, object] = {
        "shift": param_shift,
        "neighbours": neighbour_entries,
        "collapsed_per_coin": collapsed_per_coin,
        "collapsed_portfolio": collapsed_portfolio,
    }
    if args.strategy == "ml_walkforward":
        param_sensitivity_payload["mode"] = "grid_neighbours"

    raw_validation_payload: dict[str, object] = {
        "strategy": args.strategy,
        "params": params,
        "split": args.split,
        "interval": interval,
        "periods_per_year": ppy,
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
        "param_sensitivity": param_sensitivity_payload,
        "timing_sensitivity": timing_sensitivity,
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
    if ml_diagnostics is not None:
        raw_validation_payload["ml_diagnostics"] = ml_diagnostics
    if ml_criteria_result is not None:
        raw_validation_payload["ml_criteria"] = ml_criteria_result

    validation_payload = validation.sanitize_json(raw_validation_payload)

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
    elif args.split == "holdout":
        record_holdout_lock(
            args.strategy,
            interval,
            params,
            cfg,
            runs_dir=runs_dir,
            data_manifest=base_res["data_manifest"],
        )

    print(f"Validation run written to {run_dir}")
    print(f"Verdict ({args.split}): {criteria_result['verdict']}")
    print(f"Statistical tier ({args.split}): {criteria_result['statistical_tier']}")
    if ml_criteria_result is not None:
        print(f"ML verdict ({args.split}): {ml_criteria_result['verdict']}")
    return 0


def _portfolio_sharpe_from_symbol_signals(
    split_dfs: dict[str, pd.DataFrame],
    split_signals: dict[str, np.ndarray],
    symbols: list[str],
    fee: float,
    slippage: float,
    initial: float,
    ppy: float,
) -> tuple[float, bool]:
    """Run engine per coin, combine portfolio, and return (sharpe, is_zero_trade)."""
    symbol_equities: dict[str, pd.Series] = {}
    symbol_trades: dict[str, list[dict]] = {}
    for sym in symbols:
        sdf = split_dfs[sym]
        eq_arr, raw_trades = engine.run(
            sdf["open"].to_numpy(),
            sdf["close"].to_numpy(),
            split_signals[sym],
            fee=fee,
            slippage=slippage,
            initial=initial,
        )
        symbol_equities[sym] = pd.Series(eq_arr, index=sdf.index, name="equity")
        annotated: list[dict] = []
        for trade in raw_trades:
            row = dict(trade)
            row["date"] = sdf.index[int(trade["index"])].isoformat()
            annotated.append(row)
        symbol_trades[sym] = annotated

    port_equity = portfolio.combine(symbol_equities, initial=initial)
    port_trades: list[dict] = []
    for sym, tlist in symbol_trades.items():
        eq_idx = symbol_equities[sym].index
        for trade in tlist:
            ts = eq_idx[int(trade["index"])]
            prow = dict(trade)
            prow["symbol"] = sym
            prow["index"] = int(port_equity.index.get_loc(ts))
            port_trades.append(prow)
    port_trades.sort(key=lambda r: (r["date"], r["symbol"]))

    if len(port_trades) == 0:
        return 0.0, True

    pm = metrics.compute(
        port_equity,
        port_trades,
        initial=initial * len(symbols),
        n_symbols=len(symbols) if symbols else None,
        periods_per_year=ppy,
    )
    shp = pm.get("sharpe")
    if shp is None or not math.isfinite(float(shp)):
        return 0.0, True
    return float(shp), False


def _estimate_btc_train_vol(
    loaded_data: dict[str, tuple[pd.DataFrame, Path, str]],
    cfg: dict,
    default_sigma: float = 0.007,
) -> float:
    """Estimate 1h log-return volatility of BTC (or first symbol) on train split, else fallback."""
    if not loaded_data:
        return float(default_sigma)
    ref_sym = "BTCUSDT" if "BTCUSDT" in loaded_data else next(iter(loaded_data.keys()))
    df = loaded_data[ref_sym][0]
    try:
        _, train_df = split(df, cfg, "train")
    except ValueError:
        train_df = df
    if len(train_df) < 3:
        return float(default_sigma)
    close = train_df["close"].astype("float64")
    with np.errstate(divide="ignore", invalid="ignore"):
        lr = np.log(close / close.shift(1)).to_numpy(dtype=np.float64)
    lr = lr[np.isfinite(lr)]
    if len(lr) < 2:
        return float(default_sigma)
    vol = float(np.std(lr, ddof=1))
    return vol if (math.isfinite(vol) and vol > 0.0) else float(default_sigma)


def run_label_shuffle_control(
    params: dict,
    cfg: dict,
    split_name: str,
    loaded_data: dict[str, tuple[pd.DataFrame, Path, str]],
    n_runs: int,
    seed: int,
) -> dict:
    """Run block-shuffled label control on the requested split (Q6a, R10)."""
    symbols = list(cfg["market"]["symbols"])
    interval = cfg["market"].get("interval", "1d")
    ppy = timeframe.periods_per_year(interval)
    fee = float(cfg["costs"]["fee_per_side"])
    slippage = float(cfg["costs"]["slippage_per_side"])
    initial = float(cfg["capital"]["initial_usdt"])

    model = str(params["model"])
    h_int = int(params["H"])
    p_in = float(params["p_in"])
    p_out = float(params["p_out"])
    min_hist = int(params.get("min_history_months", 12))

    base_res = backtest(
        strategy="ml_walkforward",
        params=params,
        cfg=cfg,
        split_name=split_name,
        fee=fee,
        slippage=slippage,
        loaded_data=loaded_data,
    )
    real_sharpe = base_res["portfolio_metrics"].get("sharpe")

    split_dfs: dict[str, pd.DataFrame] = {}
    coin_states: dict[str, dict] = {}
    for sym in symbols:
        df = loaded_data[sym][0]
        warmup_df, split_df = split(df, cfg, split_name)
        if split_df.empty:
            raise ValueError(f"No rows for {sym} in split {split_name!r}")
        split_dfs[sym] = split_df
        coin_states[sym] = ml.prepare_shuffle_coin_state(
            warmup_df=warmup_df,
            split_df=split_df,
            model=model,
            H=h_int,
            min_history_months=min_hist,
            cache_dir=ml.default_cache_dir(),
        )

    sharpes: list[float] = []
    n_zero_trade = 0
    for run_idx in range(int(n_runs)):
        run_rng = np.random.default_rng(int(seed) + 10 + run_idx)
        split_signals: dict[str, np.ndarray] = {}
        for sym in symbols:
            proba = ml.shuffled_walk_forward_proba(
                coin_states[sym], model=model, H=h_int, rng=run_rng
            )
            full_sig = ml.positions_from_proba(proba, p_in=p_in, p_out=p_out)
            split_signals[sym] = full_sig.loc[split_dfs[sym].index].to_numpy()
        shp, is_zero = _portfolio_sharpe_from_symbol_signals(
            split_dfs=split_dfs,
            split_signals=split_signals,
            symbols=symbols,
            fee=fee,
            slippage=slippage,
            initial=initial,
            ppy=ppy,
        )
        if is_zero:
            n_zero_trade += 1
        sharpes.append(shp)

    arr = np.asarray(sharpes, dtype=np.float64)
    p95 = float(np.percentile(arr, 95)) if len(arr) > 0 else None
    mean_shp = float(np.mean(arr)) if len(arr) > 0 else None
    std_shp = float(np.std(arr, ddof=1)) if len(arr) >= 2 else (0.0 if len(arr) == 1 else None)
    p_val = (
        float(np.mean(arr >= float(real_sharpe)))
        if (validation._is_finite_num(real_sharpe) and len(arr) > 0)
        else None
    )
    m3 = bool(validation._is_finite_num(real_sharpe) and p95 is not None and float(real_sharpe) > p95)

    return {
        "n_runs": int(n_runs),
        "n_zero_trade": int(n_zero_trade),
        "real_sharpe": real_sharpe,
        "p95_sharpe": p95,
        "mean_sharpe": mean_shp,
        "std_sharpe": std_shp,
        "p_value": p_val,
        "m3": m3,
        "sharpes": sharpes,
    }


def random_walk_suspicious(mean_shp: float | None, std_shp: float | None, n_runs: int) -> bool | None:
    """Flag a positive mean Sharpe on random walks; None when fewer than 3 runs (too few to judge)."""
    if n_runs < 3 or mean_shp is None or std_shp is None:
        return None
    return bool(mean_shp > 0.0 and mean_shp > 2.0 * std_shp / math.sqrt(float(n_runs)))


def run_random_walk_control(
    params: dict,
    cfg: dict,
    split_name: str,
    loaded_data: dict[str, tuple[pd.DataFrame, Path, str]],
    n_runs: int,
    seed: int,
    sigma: float | None = None,
) -> dict:
    """Run martingale GBM random-walk control pipeline (Q6b, R9)."""
    symbols = list(cfg["market"]["symbols"])
    interval = cfg["market"].get("interval", "1d")
    ppy = timeframe.periods_per_year(interval)
    interval_td = timeframe.interval_timedelta(interval)
    fee = float(cfg["costs"]["fee_per_side"])
    slippage = float(cfg["costs"]["slippage_per_side"])
    initial = float(cfg["capital"]["initial_usdt"])

    model = str(params["model"])
    h_int = int(params["H"])
    p_in = float(params["p_in"])
    p_out = float(params["p_out"])
    min_hist = int(params.get("min_history_months", 12))

    sigma_val = (
        float(sigma)
        if sigma is not None
        else _estimate_btc_train_vol(loaded_data, cfg, default_sigma=0.007)
    )

    ref_df = loaded_data[symbols[0]][0]
    _, ref_split_df = split(ref_df, cfg, split_name)
    if ref_split_df.empty:
        raise ValueError(f"No rows for {symbols[0]} in split {split_name!r}")

    val_start = pd.Timestamp(ref_split_df.index[0])
    val_end = pd.Timestamp(ref_split_df.index[-1])
    synth_start = val_start - pd.DateOffset(months=min_hist)
    synth_idx = pd.date_range(synth_start, val_end, freq=interval_td)
    val_idx = synth_idx[synth_idx >= val_start]

    n_coins = len(symbols)
    synth_symbols = [f"SYNTH{i}" for i in range(n_coins)]

    sharpes: list[float] = []
    n_zero_trade = 0
    for run_idx in range(int(n_runs)):
        run_rng = np.random.default_rng(int(seed) + 100 + run_idx)
        split_dfs: dict[str, pd.DataFrame] = {}
        split_signals: dict[str, np.ndarray] = {}
        for s_sym in synth_symbols:
            syn_df = ml.generate_random_walk_ohlcv(synth_idx, sigma=sigma_val, rng=run_rng)
            proba = ml.walk_forward_proba(
                syn_df,
                model=model,
                H=h_int,
                min_history_months=min_hist,
                cache_dir=None,
            )
            full_sig = ml.positions_from_proba(proba, p_in=p_in, p_out=p_out)
            split_dfs[s_sym] = syn_df.loc[val_idx]
            split_signals[s_sym] = full_sig.loc[val_idx].to_numpy()
        shp, is_zero = _portfolio_sharpe_from_symbol_signals(
            split_dfs=split_dfs,
            split_signals=split_signals,
            symbols=synth_symbols,
            fee=fee,
            slippage=slippage,
            initial=initial,
            ppy=ppy,
        )
        if is_zero:
            n_zero_trade += 1
        sharpes.append(shp)

    arr = np.asarray(sharpes, dtype=np.float64)
    n_r = len(arr)
    mean_shp = float(np.mean(arr)) if n_r > 0 else None
    std_shp = float(np.std(arr, ddof=1)) if n_r >= 2 else (0.0 if n_r == 1 else None)
    suspicious = random_walk_suspicious(mean_shp, std_shp, n_r)

    return {
        "n_runs": int(n_runs),
        "n_coins": int(n_coins),
        "n_zero_trade": int(n_zero_trade),
        "sigma": sigma_val,
        "mean_sharpe": mean_shp,
        "std_sharpe": std_shp,
        "suspicious": suspicious,
        **({"note": "insufficient_runs"} if suspicious is None else {}),
        "sharpes": sharpes,
    }


def _cmd_ml_controls(args: argparse.Namespace) -> int:
    runs_dir = _resolve_runs_dir()
    cfg = load_config(args.config)

    if args.split == "train_wf":
        wf_err = _validate_train_wf_config(cfg)
        if wf_err != 0:
            return wf_err

    try:
        params = json.loads(args.params)
    except json.JSONDecodeError as exc:
        print(f"Error: invalid JSON for --params: {exc}", file=sys.stderr)
        return 2
    if not isinstance(params, dict):
        print("Error: --params must be a JSON object", file=sys.stderr)
        return 2

    empty_df = pd.DataFrame(
        {
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
        }
    )
    try:
        STRATEGIES["ml_walkforward"](empty_df, **params)
    except (TypeError, ValueError) as exc:
        print(f"Error: invalid ml_walkforward --params: {exc}", file=sys.stderr)
        return 2

    val_cfg = {**validation.DEFAULT_VALIDATION_CFG, **(cfg.get("validation") or {})}
    seed = int(val_cfg["seed"])
    model = str(params["model"])

    if args.shuffle_runs is not None:
        n_shuffle_runs = int(args.shuffle_runs)
    else:
        shuf_cfg = val_cfg.get("shuffle_runs") or {}
        if isinstance(shuf_cfg, dict) and model in shuf_cfg:
            n_shuffle_runs = int(shuf_cfg[model])
        else:
            n_shuffle_runs = 100 if model == "logit_l2" else 50

    if args.random_walk_runs is not None:
        n_rw_runs = int(args.random_walk_runs)
    else:
        n_rw_runs = int(val_cfg.get("random_walk_runs", 10))

    symbols = list(cfg["market"]["symbols"])
    interval = cfg["market"].get("interval", "1d")

    loaded_data: dict[str, tuple[pd.DataFrame, Path, str]] = {}
    split_dfs: dict[str, pd.DataFrame] = {}
    for sym in symbols:
        df = data.load(sym, interval=interval)
        p = data.processed_path(sym, interval=interval)
        loaded_data[sym] = (df, p, data.file_sha256(p))
        _, sdf = split(df, cfg, args.split)
        if sdf.empty:
            raise ValueError(f"No rows for {sym} in split {args.split!r}")
        split_dfs[sym] = sdf

    shuffle_res = run_label_shuffle_control(
        params=params,
        cfg=cfg,
        split_name=args.split,
        loaded_data=loaded_data,
        n_runs=n_shuffle_runs,
        seed=seed,
    )
    rw_res = run_random_walk_control(
        params=params,
        cfg=cfg,
        split_name=args.split,
        loaded_data=loaded_data,
        n_runs=n_rw_runs,
        seed=seed,
    )

    now_utc = datetime.now(timezone.utc)
    ts_slug = now_utc.strftime("%Y%m%dT%H%M%SZ")
    interval_suffix = "" if interval == "1d" else f"_{interval}"
    out_dir = report.create_unique_dir(runs_dir / f"{ts_slug}_ml_controls{interval_suffix}")

    payload = validation.sanitize_json(
        {
            "timestamp_utc": now_utc.isoformat(),
            "strategy": "ml_walkforward",
            "params": params,
            "canonical_params": trials.canonical_params(params),
            "config_sha256": report.config_sha256(cfg),
            "split": args.split,
            "interval": interval,
            "seed": seed,
            "data_sha256": {sym: loaded_data[sym][2] for sym in symbols},
            "split_data_sha256": {sym: split_sha256(split_dfs[sym]) for sym in symbols},
            "shuffle": shuffle_res,
            "random_walk": rw_res,
        }
    )
    controls_path = out_dir / "controls.json"
    with open(controls_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, allow_nan=False)

    print(f"ML controls written to {controls_path}")
    print(
        f"Shuffle control ({args.split}, n={n_shuffle_runs}): "
        f"real={shuffle_res['real_sharpe']}, p95={shuffle_res['p95_sharpe']}, "
        f"m3={'PASS' if shuffle_res['m3'] else 'FAIL'} "
        f"(zero_trade={shuffle_res['n_zero_trade']})"
    )
    print(
        f"Random-walk control (n={n_rw_runs}, sigma={rw_res['sigma']:.4f}): "
        f"mean={rw_res['mean_sharpe']}, std={rw_res['std_sharpe']}, "
        f"suspicious={validation.format_suspicious(rw_res['suspicious'])}"
    )
    return 0


def _cmd_forward_init(args: argparse.Namespace) -> int:
    try:
        state = forward.init(registry_path=args.registry, forward_dir=args.dir)
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(
        f"Forward test initialized at {args.dir} "
        f"(t0={state['t0_utc']}, registry_sha256={state['registry_sha256'][:12]}, "
        f"symbols={len(state['symbols'])})"
    )
    return 0


def _cmd_forward_update(args: argparse.Namespace) -> int:
    try:
        statuses = forward.update(registry_path=args.registry, forward_dir=args.dir)
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    for s in statuses:
        extra = f" ({s['error']})" if s.get("error") else ""
        print(
            f"{s['symbol']}: {s['status']} new_bars={s['new_bars']} "
            f"filled_new={s['filled_new']} last_bar={s['last_bar']}{extra}"
        )
    return 1 if any(s.get("status") == "error" for s in statuses) else 0


def _cmd_forward_report(args: argparse.Namespace) -> int:
    try:
        _, report_data = forward.report(registry_path=args.registry, forward_dir=args.dir)
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(report_data["report_md_path"])
    return 0


def _cmd_risk_sigma_targets(args: argparse.Namespace) -> int:
    from crypto_bt import risk

    try:
        risk_cfg = risk.load_risk_config(args.risk_config, require_targets=False)
        base_cfg = risk.load_base_config(risk_cfg, risk_config_path=args.risk_config)
        targets = risk.sigma_targets(base_cfg, risk_cfg["half_life_bars"])
    except (RuntimeError, ValueError, FileNotFoundError, OSError, yaml.YAMLError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(risk.format_sigma_targets_yaml(targets))
    return 0


def _cmd_risk_backtest(args: argparse.Namespace) -> int:
    from crypto_bt import risk

    try:
        risk_cfg = risk.load_risk_config(args.risk_config, require_targets=True)
        base_cfg = risk.load_base_config(risk_cfg, risk_config_path=args.risk_config)
        result = risk.evaluate(
            risk_cfg,
            base_cfg,
            args.split,
            risk_config_path=args.risk_config,
        )
        runs_dir = _resolve_runs_dir()
        now_utc = datetime.now(timezone.utc)
        ts_slug = now_utc.strftime("%Y%m%dT%H%M%SZ")
        out_dir = report.create_unique_dir(runs_dir / f"{ts_slug}_risk_{args.split}")
        (out_dir / "risk.md").write_text(risk.render_markdown(result), encoding="utf-8")
        with open(out_dir / "risk.json", "w", encoding="utf-8") as f:
            json.dump(validation.sanitize_json(result), f, indent=2, allow_nan=False)
    except (RuntimeError, ValueError, FileNotFoundError, OSError, yaml.YAMLError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(out_dir)
    return 0


def _cmd_risk_killswitch(args: argparse.Namespace) -> int:
    from crypto_bt import risk

    try:
        risk_cfg = risk.load_risk_config(args.risk_config, require_targets=True)
        base_cfg = risk.load_base_config(risk_cfg, risk_config_path=args.risk_config)
        result = risk.kill_switch_report(
            risk_cfg,
            base_cfg,
            risk_config_path=args.risk_config,
        )
        runs_dir = _resolve_runs_dir()
        now_utc = datetime.now(timezone.utc)
        ts_slug = now_utc.strftime("%Y%m%dT%H%M%SZ")
        out_dir = report.create_unique_dir(runs_dir / f"{ts_slug}_risk_killswitch")
        (out_dir / "killswitch.md").write_text(
            risk.render_kill_switch_markdown(result), encoding="utf-8"
        )
        with open(out_dir / "killswitch.json", "w", encoding="utf-8") as f:
            json.dump(validation.sanitize_json(result), f, indent=2, allow_nan=False)
    except (RuntimeError, ValueError, FileNotFoundError, OSError, yaml.YAMLError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(out_dir)
    return 0


def _cmd_v4_backtest(args: argparse.Namespace) -> int:
    from crypto_bt import v4

    try:
        v4_cfg = v4.load_v4_config(args.config)
        base_cfg = v4.load_base_config(v4_cfg, v4_config_path=args.config)
        if args.split == "both":
            interval_1h = str(base_cfg["market"].get("interval", "1h"))
            interval_15m = str(v4_cfg["sigma"]["interval"])
            loaded_1h = v4._load_interval_symbols(base_cfg, interval_1h)
            loaded_15m = v4._load_interval_symbols(base_cfg, interval_15m)
            train_res = v4.evaluate(
                v4_cfg,
                base_cfg,
                "train",
                loaded_1h=loaded_1h,
                loaded_15m=loaded_15m,
                v4_config_path=args.config,
            )
            val_res = v4.evaluate(
                v4_cfg,
                base_cfg,
                "validation",
                loaded_1h=loaded_1h,
                loaded_15m=loaded_15m,
                v4_config_path=args.config,
            )
            verd = v4.verdict(train_res, val_res)
            payload: dict[str, object] = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "split": "both",
                "base_config_path": str(v4_cfg["base_config"]),
                "v4_config_path": str(args.config),
                "train": train_res,
                "validation": val_res,
                "verdict": verd,
            }
        else:
            payload = v4.evaluate(
                v4_cfg,
                base_cfg,
                args.split,
                v4_config_path=args.config,
            )

        runs_dir = _resolve_runs_dir()
        now_utc = datetime.now(timezone.utc)
        ts_slug = now_utc.strftime("%Y%m%dT%H%M%SZ")
        out_dir = report.create_unique_dir(runs_dir / f"{ts_slug}_v4_{args.split}")
        (out_dir / "v4.md").write_text(v4.render_markdown(payload), encoding="utf-8")
        with open(out_dir / "v4.json", "w", encoding="utf-8") as f:
            json.dump(validation.sanitize_json(payload), f, indent=2, allow_nan=False)
    except (RuntimeError, ValueError, FileNotFoundError, OSError, yaml.YAMLError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(out_dir)
    return 0


def _cmd_v4_holdout(args: argparse.Namespace) -> int:
    from crypto_bt import v4

    if not getattr(args, "i_know_holdout_runs_once", False):
        print(
            "Error: v4-holdout requires --i-know-holdout-runs-once "
            "(soft holdout runs once per config, SPEC 21.8 B4).",
            file=sys.stderr,
        )
        return 1

    try:
        v4_cfg = v4.load_v4_config(args.config)
        base_cfg = v4.load_base_config(v4_cfg, v4_config_path=args.config)
        runs_dir = _resolve_runs_dir()
        result = v4.holdout_run(
            v4_cfg,
            base_cfg,
            args.config_id,
            runs_dir=runs_dir,
            v4_config_path=args.config,
            allow_dirty=bool(getattr(args, "allow_dirty", False)),
        )
    except (RuntimeError, ValueError, FileNotFoundError, OSError, yaml.YAMLError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(result["output_dir"])
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crypto_bt", description="Crypto strategy backtester")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_dl = subparsers.add_parser("download", help="Download and validate Binance klines")
    p_dl.add_argument("--config", default=DEFAULT_CONFIG, help="Path to YAML config file")
    p_dl.add_argument(
        "--use-cache",
        action="store_true",
        default=False,
        help="Re-process cached raw JSON files without hitting the network",
    )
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
        choices=["train", "train_wf", "validation", "test", "holdout"],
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
        help="Required acknowledgement to unlock --split test/holdout",
    )
    p_run.set_defaults(func=_cmd_run)

    p_sweep = subparsers.add_parser(
        "sweep", help="Grid-search strategy parameters on train/train_wf/validation"
    )
    p_sweep.add_argument(
        "--strategy",
        required=True,
        choices=sorted(STRATEGIES.keys()),
        help="Strategy name",
    )
    p_sweep.add_argument(
        "--split",
        required=True,
        choices=["train", "train_wf", "validation"],
        help="Data split to evaluate (test/holdout is not allowed)",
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
        choices=["train", "train_wf", "validation", "test", "holdout"],
        help="Data split to evaluate",
    )
    p_val.add_argument("--config", default=DEFAULT_CONFIG, help="Path to YAML config file")
    p_val.add_argument(
        "--i-know-test-runs-once",
        action="store_true",
        default=False,
        help="Required acknowledgement to unlock --split test/holdout",
    )
    p_val.add_argument(
        "--allow-dirty",
        action="store_true",
        default=False,
        help="Allow running --split test/holdout with uncommitted changes or unknown git status",
    )
    p_val.set_defaults(func=_cmd_validate)

    p_ctrl = subparsers.add_parser(
        "ml-controls",
        help="Run label-shuffle and random-walk controls for ml_walkforward (SPEC 17.5)",
    )
    p_ctrl.add_argument(
        "--params",
        required=True,
        help="ml_walkforward parameters as a JSON object string",
    )
    p_ctrl.add_argument("--config", default=DEFAULT_CONFIG, help="Path to YAML config file")
    p_ctrl.add_argument(
        "--split",
        default="validation",
        choices=["train", "train_wf", "validation"],
        help="Data split to evaluate (default: validation)",
    )
    p_ctrl.add_argument(
        "--shuffle-runs",
        type=int,
        default=None,
        help="Override number of label-shuffle runs (default: validation.shuffle_runs[model])",
    )
    p_ctrl.add_argument(
        "--random-walk-runs",
        type=int,
        default=None,
        help="Override number of random-walk runs (default: validation.random_walk_runs or 10)",
    )
    p_ctrl.set_defaults(func=_cmd_ml_controls)

    p_finit = subparsers.add_parser(
        "forward-init",
        help="Initialize forward-test workspace and lock registry (SPEC 18.3)",
    )
    p_finit.add_argument(
        "--registry",
        default="configs/forward_registry.yaml",
        help="Path to forward registry YAML file",
    )
    p_finit.add_argument(
        "--dir",
        default="data/forward",
        help="Forward-test data directory (default: data/forward)",
    )
    p_finit.set_defaults(func=_cmd_forward_init)

    p_fupd = subparsers.add_parser(
        "forward-update",
        help="Fetch newly closed candles and log forward-test signals (SPEC 18.3)",
    )
    p_fupd.add_argument(
        "--registry",
        default="configs/forward_registry.yaml",
        help="Path to forward registry YAML file",
    )
    p_fupd.add_argument(
        "--dir",
        default="data/forward",
        help="Forward-test data directory (default: data/forward)",
    )
    p_fupd.set_defaults(func=_cmd_forward_update)

    p_frep = subparsers.add_parser(
        "forward-report",
        help="Generate forward-test Markdown and JSON reports (SPEC 18.4)",
    )
    p_frep.add_argument(
        "--registry",
        default="configs/forward_registry.yaml",
        help="Path to forward registry YAML file",
    )
    p_frep.add_argument(
        "--dir",
        default="data/forward",
        help="Forward-test data directory (default: data/forward)",
    )
    p_frep.set_defaults(func=_cmd_forward_report)

    p_rsig = subparsers.add_parser(
        "risk-sigma-targets",
        help="Compute Train median EWMA volatility targets (VT/DVT) for SPEC 19 Part B",
    )
    p_rsig.add_argument(
        "--risk-config",
        default="configs/risk_overlays.yaml",
        help="Path to risk overlays YAML config file",
    )
    p_rsig.set_defaults(func=_cmd_risk_sigma_targets)

    p_rbt = subparsers.add_parser(
        "risk-backtest",
        help="Evaluate pre-registered risk overlays on train or validation (SPEC 19 Part B)",
    )
    p_rbt.add_argument(
        "--split",
        required=True,
        choices=["train", "validation"],
        help="Data split to evaluate (holdout/test never allowed)",
    )
    p_rbt.add_argument(
        "--risk-config",
        default="configs/risk_overlays.yaml",
        help="Path to risk overlays YAML config file",
    )
    p_rbt.set_defaults(func=_cmd_risk_backtest)

    p_rks = subparsers.add_parser(
        "risk-killswitch",
        help="Calibrate kill-switch thresholds on pooled train+validation (SPEC 19 Part A)",
    )
    p_rks.add_argument(
        "--risk-config",
        default="configs/risk_overlays.yaml",
        help="Path to risk overlays YAML config file",
    )
    p_rks.set_defaults(func=_cmd_risk_killswitch)

    p_v4bt = subparsers.add_parser(
        "v4-backtest",
        help="Evaluate v4 Donchian ensemble, 15m vol overlay, and latency diagnostics (SPEC 21)",
    )
    p_v4bt.add_argument(
        "--split",
        default="both",
        choices=["train", "validation", "both"],
        help="Data split to evaluate (default: both; holdout/test never allowed)",
    )
    p_v4bt.add_argument(
        "--config",
        default="configs/v4.yaml",
        help="Path to v4 YAML config file",
    )
    p_v4bt.set_defaults(func=_cmd_v4_backtest)

    p_v4ho = subparsers.add_parser(
        "v4-holdout",
        help="Run one-shot soft holdout gate (h1-h4) for v4 E0 or E1 (SPEC 21.8 B4)",
    )
    p_v4ho.add_argument(
        "--config-id",
        required=True,
        choices=["E0", "E1"],
        help="v4 config ID to evaluate on holdout (E0 or E1)",
    )
    p_v4ho.add_argument(
        "--config",
        default="configs/v4.yaml",
        help="Path to v4 YAML config file",
    )
    p_v4ho.add_argument(
        "--i-know-holdout-runs-once",
        action="store_true",
        default=False,
        help="Required acknowledgement to run one-shot soft holdout (SPEC 21.8 B4)",
    )
    p_v4ho.add_argument(
        "--allow-dirty",
        action="store_true",
        default=False,
        help="Allow running v4-holdout with uncommitted changes or unknown git status (tests only)",
    )
    p_v4ho.set_defaults(func=_cmd_v4_holdout)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
