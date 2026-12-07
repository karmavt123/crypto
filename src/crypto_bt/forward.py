"""Forward test (SPEC section 18, step F1): signal logging, incremental candle updates, and reporting."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any

import numpy as np
import pandas as pd
import yaml

from crypto_bt import data, engine, metrics, portfolio, report as bt_report, timeframe, validation
from crypto_bt.strategies import STRATEGIES, expand_grid

DEFAULT_REGISTRY_PATH = Path("configs") / "forward_registry.yaml"
DEFAULT_FORWARD_DIR = Path("data") / "forward"
DEFAULT_SOURCE_DATA_DIR = Path("data")
DEFAULT_LABEL = "information, not a gate"
MIN_ROUND_TRIPS_WARNING = 30

Fetcher = Callable[[str, str, str], list[list]]
GitInfoFn = Callable[..., dict[str, Any]]


def _to_utc_timestamp(val: datetime | pd.Timestamp | str | None = None) -> pd.Timestamp:
    if val is None:
        return pd.Timestamp.now(tz="UTC")
    ts = pd.Timestamp(val)
    if ts.tzinfo is None:
        return ts.tz_localize("UTC")
    return ts.tz_convert("UTC")


def _normalize_utc_index(df: pd.DataFrame) -> pd.DataFrame:
    """Return a shallow copy with a nanosecond UTC DatetimeIndex named 'open_time'."""
    out = df.copy()
    if isinstance(out.index, pd.DatetimeIndex):
        idx = out.index.tz_localize("UTC") if out.index.tz is None else out.index.tz_convert("UTC")
        if hasattr(idx, "as_unit"):
            idx = idx.as_unit("ns")
        out.index = idx
    out.index.name = "open_time"
    return out


def _atomic_write_text(content: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomic_write_parquet(df: pd.DataFrame, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        df.to_parquet(tmp_path)
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _append_lines(path: Path, lines: Iterable[str]) -> None:
    items = list(lines)
    if not items:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        for line in items:
            f.write(line + "\n")


def _state_path(forward_dir: str | Path) -> Path:
    return Path(forward_dir) / "state.json"


def _candle_path(forward_dir: str | Path, symbol: str, interval: str) -> Path:
    return Path(forward_dir) / "candles" / f"{symbol}_{interval}.parquet"


def _load_state(forward_dir: str | Path) -> dict[str, Any]:
    sp = _state_path(forward_dir)
    if not sp.exists():
        raise RuntimeError(f"Forward test state not found at {sp}; run forward-init first.")
    with open(sp, "r", encoding="utf-8") as f:
        state = json.load(f)
    if not isinstance(state, dict):
        raise RuntimeError(f"Invalid forward state format at {sp}")
    return state


def _verify_registry_locked(registry_path: str | Path, state: dict[str, Any]) -> str:
    current_sha = registry_sha256(registry_path)
    expected_sha = state.get("registry_sha256")
    if current_sha != expected_sha:
        raise RuntimeError(
            f"Registry SHA-256 mismatch for {registry_path}: "
            f"current={current_sha[:12]} != locked={str(expected_sha)[:12]}. "
            "Refusing to run; editing the registry requires a new registry and a new clock (SPEC 18.2)."
        )
    return current_sha


def _default_git_info(registry_path: str | Path) -> dict[str, Any]:
    commit = bt_report._git_commit()
    dirty = bt_report._git_dirty()
    reg_str = str(registry_path)
    registry_committed = False
    try:
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", reg_str],
            capture_output=True,
            text=True,
            check=False,
        )
        if tracked.returncode == 0:
            status = subprocess.run(
                ["git", "status", "--porcelain", "--", reg_str],
                capture_output=True,
                text=True,
                check=False,
            )
            if status.returncode == 0 and status.stdout.strip() == "":
                registry_committed = True
    except OSError:
        registry_committed = False
    return {
        "commit": commit,
        "dirty": dirty,
        "registry_committed": registry_committed,
    }


def _resolve_git_info(registry_path: Path, git_info: GitInfoFn | None) -> dict[str, Any]:
    if git_info is None:
        return _default_git_info(registry_path)
    sig = inspect.signature(git_info)
    required_pos = [
        p
        for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        and p.default is inspect.Parameter.empty
    ]
    if required_pos:
        info = git_info(registry_path)
    else:
        info = git_info()
    if not isinstance(info, dict):
        raise RuntimeError("git_info callable must return a dict")
    return info


def _max_consecutive_true(mask: np.ndarray) -> int:
    arr = np.asarray(mask, dtype=np.bool_)
    best = 0
    cur = 0
    for flag in arr:
        if flag:
            cur += 1
            if cur > best:
                best = cur
        else:
            cur = 0
    return best


def _assert_prefix_unchanged(existing: pd.DataFrame, updated: pd.DataFrame, symbol: str) -> None:
    n_old = len(existing)
    if len(updated) < n_old:
        raise RuntimeError(f"Updated candles for {symbol} shorter than existing ({len(updated)} < {n_old})")
    if not updated.index[:n_old].equals(existing.index):
        raise RuntimeError(f"Pre-existing index timestamps changed for {symbol}")
    prefix = updated.iloc[:n_old]
    for col in existing.columns:
        if col not in prefix.columns:
            raise RuntimeError(f"Pre-existing column {col!r} missing after update for {symbol}")
        old_vals = existing[col].to_numpy()
        new_vals = prefix[col].to_numpy()
        if old_vals.dtype != new_vals.dtype or not np.array_equal(old_vals, new_vals):
            raise RuntimeError(f"Pre-existing candle values changed for {symbol} column {col!r}")


def registry_sha256(path: str | Path) -> str:
    """SHA-256 of the registry bytes with line endings normalised to LF.

    Git on Windows may convert LF <-> CRLF on checkout; that must not look like a registry edit.
    """
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(raw).hexdigest()


def load_registry(path: str | Path) -> dict[str, Any]:
    """Load and validate a forward-test registry YAML file (SPEC 18.2)."""
    p = Path(path)
    with open(p, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict):
        raise ValueError(f"Registry at {p} must be a YAML mapping")

    market = raw.get("market")
    if not isinstance(market, dict):
        raise ValueError("Registry missing 'market' mapping")
    symbols = market.get("symbols")
    if not isinstance(symbols, list) or not symbols:
        raise ValueError("Registry market.symbols must be a non-empty list")
    if any(not isinstance(s, str) or not s.strip() for s in symbols):
        raise ValueError("Registry market.symbols must contain non-empty strings")
    if len(set(symbols)) != len(symbols):
        raise ValueError("Registry market.symbols must not contain duplicates")
    interval = market.get("interval")
    if not isinstance(interval, str) or not interval.strip():
        raise ValueError("Registry market.interval must be a non-empty string")
    timeframe.interval_timedelta(interval)

    costs = raw.get("costs")
    if not isinstance(costs, dict):
        raise ValueError("Registry missing 'costs' mapping")
    for key in ("fee_per_side", "slippage_per_side"):
        val = costs.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) < 0.0:
            raise ValueError(f"Registry costs.{key} must be a finite non-negative number, got {val!r}")

    capital = raw.get("capital")
    if not isinstance(capital, dict):
        raise ValueError("Registry missing 'capital' mapping")
    init_usdt = capital.get("initial_usdt")
    if (
        isinstance(init_usdt, bool)
        or not isinstance(init_usdt, (int, float))
        or not math.isfinite(float(init_usdt))
        or float(init_usdt) <= 0.0
    ):
        raise ValueError(f"Registry capital.initial_usdt must be positive, got {init_usdt!r}")

    days_req = raw.get("forward_days_required")
    if (
        isinstance(days_req, bool)
        or not isinstance(days_req, (int, float))
        or not math.isfinite(float(days_req))
        or float(days_req) <= 0.0
    ):
        raise ValueError(f"Registry forward_days_required must be positive, got {days_req!r}")

    max_gap = raw.get("max_gap_bars", 6)
    if isinstance(max_gap, bool) or not isinstance(max_gap, int) or max_gap < 0:
        raise ValueError(f"Registry max_gap_bars must be a non-negative integer, got {max_gap!r}")

    entries = raw.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Registry 'entries' must be a non-empty list")

    empty_df = pd.DataFrame(
        {
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
        }
    )

    seen_ids: set[str] = set()
    bh_entries: list[dict[str, Any]] = []
    bh_id_entries: list[dict[str, Any]] = []
    validated_entries: list[dict[str, Any]] = []

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"Registry entry #{idx} must be a mapping")
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError(f"Registry entry #{idx} must have a non-empty string 'id'")
        if entry_id in seen_ids:
            raise ValueError(f"Duplicate registry entry id: {entry_id!r}")
        seen_ids.add(entry_id)

        strategy = entry.get("strategy")
        if not isinstance(strategy, str) or strategy not in STRATEGIES:
            raise ValueError(f"Unknown strategy {strategy!r} for registry entry {entry_id!r}")

        raw_params = entry.get("params", {})
        if raw_params is None:
            raw_params = {}
        if not isinstance(raw_params, dict):
            raise ValueError(f"Registry entry {entry_id!r} params must be a mapping")
        params = dict(raw_params)

        if strategy == "buy_hold":
            if params:
                raise ValueError(f"buy_hold entry {entry_id!r} takes no parameters, got {params!r}")
            bh_entries.append(entry)
        if entry_id == "bh":
            bh_id_entries.append(entry)

        grid_spec = {k: [v] for k, v in params.items()}
        try:
            accepted = expand_grid(strategy, grid_spec)
        except TypeError as exc:
            raise ValueError(
                f"Invalid parameter signature for {entry_id!r} ({strategy}): {exc}"
            ) from exc
        if not accepted:
            raise ValueError(
                f"Parameters rejected as invalid for {entry_id!r} ({strategy}): {params!r}"
            )
        if not params and strategy != "buy_hold":
            try:
                STRATEGIES[strategy](empty_df, **params)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Missing required parameters for {entry_id!r} ({strategy}): {exc}"
                ) from exc

        validated_entries.append({"id": entry_id, "strategy": strategy, "params": params})

    if len(bh_entries) != 1 or len(bh_id_entries) != 1 or bh_entries[0].get("id") != "bh":
        raise ValueError(
            "Registry must contain exactly one buy_hold entry and its id must be 'bh'"
        )

    reg = dict(raw)
    reg["entries"] = validated_entries
    if "n_registered" in reg and reg["n_registered"] is not None:
        n_reg = reg["n_registered"]
        if isinstance(n_reg, bool) or not isinstance(n_reg, int) or n_reg < 0:
            raise ValueError(f"Registry n_registered must be a non-negative integer, got {n_reg!r}")
    else:
        reg["n_registered"] = len(validated_entries) - 1
    reg.setdefault("label", DEFAULT_LABEL)
    reg["max_gap_bars"] = max_gap
    return reg


def forward_t0(now: datetime | pd.Timestamp | str | None = None) -> pd.Timestamp:
    """Return UTC start timestamp T0 ceiled to the hour (exact hour stays unchanged)."""
    ts = _to_utc_timestamp(now)
    floored = ts.replace(minute=0, second=0, microsecond=0, nanosecond=0)
    if ts == floored:
        return floored
    return floored + pd.Timedelta(hours=1)


def init(
    registry_path: str | Path,
    forward_dir: str | Path,
    source_data_dir: str | Path = DEFAULT_SOURCE_DATA_DIR,
    now: datetime | pd.Timestamp | str | None = None,
    git_info: GitInfoFn | None = None,
) -> dict[str, Any]:
    """Initialize a forward-test workspace by copying processed history and locking the registry."""
    reg_path = Path(registry_path)
    fwd_dir = Path(forward_dir)
    src_dir = Path(source_data_dir)

    state_file = _state_path(fwd_dir)
    if state_file.exists():
        raise RuntimeError(
            f"Forward test already initialized at {state_file}; refusing to overwrite."
        )

    reg = load_registry(reg_path)
    reg_sha = registry_sha256(reg_path)

    ginfo = _resolve_git_info(reg_path, git_info)
    if not bool(ginfo.get("registry_committed")):
        raise RuntimeError(
            f"Registry {reg_path} must be committed in git before forward-init (SPEC 18.2)."
        )

    symbols = list(reg["market"]["symbols"])
    interval = str(reg["market"]["interval"])

    loaded: dict[str, pd.DataFrame] = {}
    for sym in symbols:
        df = data.load(sym, interval=interval, data_dir=src_dir)
        df = _normalize_utc_index(df)
        if "filled" not in df.columns:
            df["filled"] = pd.Series(False, index=df.index, dtype="bool")
        else:
            df["filled"] = df["filled"].astype("bool")
        data.validate(df, interval=interval)
        loaded[sym] = df

    now_ts = _to_utc_timestamp(now)
    t0 = forward_t0(now_ts)

    for sym, df in loaded.items():
        _atomic_write_parquet(df, _candle_path(fwd_dir, sym, interval))

    state: dict[str, Any] = {
        "t0_utc": t0.isoformat(),
        "init_utc": now_ts.isoformat(),
        "registry_path": str(reg_path),
        "registry_sha256": reg_sha,
        "git_commit": ginfo.get("commit"),
        "git_dirty": ginfo.get("dirty"),
        "symbols": symbols,
        "interval": interval,
        "source_last_bar": {sym: df.index[-1].isoformat() for sym, df in loaded.items()},
        "label": str(reg.get("label", DEFAULT_LABEL)),
    }
    _atomic_write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", state_file)
    return state


def load_forward_candles(
    forward_dir: str | Path,
    symbol: str,
    interval: str,
) -> pd.DataFrame:
    """Load and validate a symbol's forward-test candle Parquet with UTC 'open_time' index."""
    p = _candle_path(forward_dir, symbol, interval)
    df = pd.read_parquet(p)
    df = _normalize_utc_index(df)
    data.validate(df, interval=interval)
    return df


def _default_fetcher(symbol: str, interval: str, start_iso: str) -> list[list]:
    naive_utc = _to_utc_timestamp(start_iso).tz_localize(None).isoformat()
    return data.fetch_klines(symbol, interval=interval, start_date=naive_utc)


def compute_positions(
    registry: dict[str, Any],
    candles: dict[str, pd.DataFrame],
) -> dict[str, dict[str, pd.Series]]:
    """Compute full-history 0/1 target position series for every registered entry and symbol."""
    positions: dict[str, dict[str, pd.Series]] = {}
    for entry in registry["entries"]:
        entry_id = str(entry["id"])
        strategy = str(entry["strategy"])
        params = dict(entry.get("params") or {})
        strategy_fn = STRATEGIES[strategy]
        entry_pos: dict[str, pd.Series] = {}
        for sym, df in candles.items():
            entry_pos[sym] = strategy_fn(df, **params)
        positions[entry_id] = entry_pos
    return positions


def update(
    registry_path: str | Path,
    forward_dir: str | Path,
    fetcher: Fetcher | None = None,
    now: datetime | pd.Timestamp | str | None = None,
    git_commit: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch new closed candles, append with gap filling, and log updates and audit signals."""
    reg_path = Path(registry_path)
    fwd_dir = Path(forward_dir)

    state = _load_state(fwd_dir)
    reg_sha = _verify_registry_locked(reg_path, state)
    reg = load_registry(reg_path)

    now_ts = _to_utc_timestamp(now)
    run_utc = now_ts.isoformat()
    now_dt = now_ts.to_pydatetime()

    fetch_fn: Fetcher = _default_fetcher if fetcher is None else fetcher
    symbols = list(reg["market"]["symbols"])
    interval = str(reg["market"]["interval"])
    step = timeframe.interval_timedelta(interval)
    max_gap_bars = int(reg.get("max_gap_bars", 6))

    candles: dict[str, pd.DataFrame] = {}
    statuses: list[dict[str, Any]] = []
    any_new = False

    for sym in symbols:
        status: dict[str, Any] = {
            "run_utc": run_utc,
            "symbol": sym,
            "status": "ok",
            "new_bars": 0,
            "last_bar": None,
            "filled_new": 0,
            "error": None,
        }
        try:
            existing = load_forward_candles(fwd_dir, sym, interval)
            candles[sym] = existing
            last_existing = existing.index[-1]
            status["last_bar"] = last_existing.isoformat()

            start_ts = last_existing + step
            rows = fetch_fn(sym, interval, start_ts.isoformat())
            new_df = data.normalize_klines(rows, now=now_dt)
            new_df = _normalize_utc_index(new_df)
            new_df = new_df.loc[new_df.index > last_existing]

            if not new_df.empty:
                old_filled = (
                    existing["filled"].astype("bool").copy()
                    if "filled" in existing.columns
                    else pd.Series(False, index=existing.index, dtype="bool")
                )
                existing_no_filled = existing.drop(columns=["filled"], errors="ignore")
                combined = pd.concat([existing_no_filled, new_df])
                updated = data.fill_gaps(combined, interval=interval)
                updated = _normalize_utc_index(updated)
                updated.loc[existing.index, "filled"] = old_filled
                data.validate(updated, interval=interval)
                _assert_prefix_unchanged(existing, updated, sym)

                appended = updated.loc[updated.index > last_existing]
                filled_new = int(appended["filled"].sum())
                max_run = _max_consecutive_true(appended["filled"].to_numpy(dtype=np.bool_))
                if max_run > max_gap_bars:
                    status["status"] = "warning"
                    status["error"] = (
                        f"Gap of {max_run} consecutive filled bars exceeds max_gap_bars={max_gap_bars}"
                    )

                _atomic_write_parquet(updated, _candle_path(fwd_dir, sym, interval))
                candles[sym] = updated
                status["new_bars"] = int(len(appended))
                status["filled_new"] = filled_new
                status["last_bar"] = updated.index[-1].isoformat()
                any_new = True
        except Exception as exc:  # one failing symbol must not stop the others
            status["status"] = "error"
            status["error"] = f"{type(exc).__name__}: {exc}"[:500]
        statuses.append(status)

    _append_lines(
        fwd_dir / "update_log.jsonl",
        (json.dumps(s, sort_keys=True) for s in statuses),
    )

    if any_new and candles:
        pos_map = compute_positions(reg, candles)
        targets: dict[str, dict[str, int]] = {}
        for entry in reg["entries"]:
            entry_id = str(entry["id"])
            targets[entry_id] = {
                sym: int(pos_map[entry_id][sym].iloc[-1])
                for sym in symbols
                if sym in pos_map[entry_id] and not pos_map[entry_id][sym].empty
            }
        last_bar_map = {
            sym: candles[sym].index[-1].isoformat()
            for sym in symbols
            if sym in candles and not candles[sym].empty
        }
        sig_entry = {
            "run_utc": run_utc,
            "git_commit": git_commit if git_commit is not None else bt_report._git_commit(),
            "registry_sha256": reg_sha,
            "last_bar": last_bar_map,
            "targets": targets,
        }
        _append_lines(fwd_dir / "signals.jsonl", [json.dumps(sig_entry, sort_keys=True)])

    return statuses


def _simulate_entry(
    symbols: list[str],
    candles: dict[str, pd.DataFrame],
    entry_signals: dict[str, pd.Series],
    t0_ts: pd.Timestamp,
    fee: float,
    slippage: float,
    initial: float,
    ppy: float,
) -> dict[str, Any]:
    symbol_equities: dict[str, pd.Series] = {}
    symbol_trades: dict[str, list[dict[str, Any]]] = {}
    symbol_metrics: dict[str, dict[str, Any]] = {}

    for sym in symbols:
        df = candles[sym]
        fwd_df = df.loc[df.index >= t0_ts]
        if len(fwd_df) < 2:
            empty_eq = pd.Series(dtype="float64", index=df.index[:0], name="equity")
            symbol_equities[sym] = empty_eq
            symbol_trades[sym] = []
            symbol_metrics[sym] = metrics.compute(
                empty_eq,
                [],
                initial=initial,
                periods_per_year=ppy,
            )
            continue

        sig_slice = entry_signals[sym].loc[fwd_df.index]
        eq_arr, raw_trades = engine.run(
            fwd_df["open"].to_numpy(),
            fwd_df["close"].to_numpy(),
            sig_slice.to_numpy(),
            fee=fee,
            slippage=slippage,
            initial=initial,
        )
        eq_series = pd.Series(eq_arr, index=fwd_df.index, name="equity")

        annotated_trades: list[dict[str, Any]] = []
        for trade in raw_trades:
            row = dict(trade)
            row["date"] = fwd_df.index[int(trade["index"])].isoformat()
            annotated_trades.append(row)

        symbol_equities[sym] = eq_series
        symbol_trades[sym] = annotated_trades
        symbol_metrics[sym] = metrics.compute(
            eq_series,
            annotated_trades,
            initial=initial,
            periods_per_year=ppy,
        )

    non_empty = {sym: eq for sym, eq in symbol_equities.items() if not eq.empty}
    if not non_empty:
        port_equity = pd.Series(
            dtype="float64",
            index=pd.DatetimeIndex([], tz="UTC", name="open_time"),
            name="equity",
        )
    else:
        port_equity = portfolio.combine(symbol_equities, initial=initial)

    port_trades: list[dict[str, Any]] = []
    for sym, trades in symbol_trades.items():
        eq_index = symbol_equities[sym].index
        for trade in trades:
            trade_ts = eq_index[int(trade["index"])]
            port_row = dict(trade)
            port_row["symbol"] = sym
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
        "portfolio_equity": port_equity,
        "portfolio_trades": port_trades,
        "portfolio_metrics": port_metrics,
    }


def simulate(
    registry: dict[str, Any],
    candles: dict[str, pd.DataFrame],
    t0: datetime | pd.Timestamp | str,
    cost_mult: float = 1.0,
    *,
    positions: dict[str, dict[str, pd.Series]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Simulate every registered strategy from t0 forward using the standard execution engine."""
    t0_ts = _to_utc_timestamp(t0)
    symbols = list(registry["market"]["symbols"])
    interval = str(registry["market"]["interval"])
    ppy = timeframe.periods_per_year(interval)
    mult = float(cost_mult)
    fee_val = float(registry["costs"]["fee_per_side"]) * mult
    slippage_val = float(registry["costs"]["slippage_per_side"]) * mult
    initial = float(registry["capital"]["initial_usdt"])

    pos_map = compute_positions(registry, candles) if positions is None else positions
    results: dict[str, dict[str, Any]] = {}
    for entry in registry["entries"]:
        entry_id = str(entry["id"])
        results[entry_id] = _simulate_entry(
            symbols=symbols,
            candles=candles,
            entry_signals=pos_map[entry_id],
            t0_ts=t0_ts,
            fee=fee_val,
            slippage=slippage_val,
            initial=initial,
            ppy=ppy,
        )
    return results


def _sharpe_daily_annualised(equity: pd.Series) -> float | None:
    dr = validation.daily_returns(equity)
    if len(dr) < 2:
        return None
    arr = dr.to_numpy(dtype=np.float64)
    if float(np.max(arr)) == float(np.min(arr)):
        return None
    std = float(np.std(arr, ddof=1))
    if std <= 0.0 or not math.isfinite(std):
        return None
    val = float(float(np.mean(arr)) / std * math.sqrt(365.0))
    return val if math.isfinite(val) else None


def _bootstrap_vol_matched_excess_ci(
    strat_equity: pd.Series,
    bh_equity: pd.Series,
    n_boot: int,
    mean_block: float,
    rng: np.random.Generator,
) -> dict[str, Any]:
    sr = validation.daily_returns(strat_equity)
    br = validation.daily_returns(bh_equity)
    aligned = pd.concat([sr.rename("strat"), br.rename("bh")], axis=1, join="inner").dropna()
    r_k = aligned["strat"].to_numpy(dtype=np.float64)
    r_bh = aligned["bh"].to_numpy(dtype=np.float64)
    n = len(r_k)

    if n < 2:
        return {
            "point": None,
            "ci_low": None,
            "ci_high": None,
            "vol_scale": None,
            "n_days": int(n),
            "n_boot": int(n_boot),
            "mean_block": float(mean_block),
        }

    std_bh = float(np.std(r_bh, ddof=1))
    std_k = float(np.std(r_k, ddof=1))
    if math.isfinite(std_bh) and std_bh > 0.0 and math.isfinite(std_k):
        vol_scale: float | None = float(std_k / std_bh)
        excess = r_k - r_bh * vol_scale
    else:
        vol_scale = None
        excess = r_k - r_bh

    point = float(365.0 * float(np.mean(excess)))
    if int(n_boot) <= 0:
        lo_f: float | None = None
        hi_f: float | None = None
    else:
        samples = np.empty(int(n_boot), dtype=np.float64)
        for b in range(int(n_boot)):
            idx = validation.stationary_bootstrap_indices(n, mean_block, rng)
            samples[b] = 365.0 * float(np.mean(excess[idx]))
        lo, hi = np.percentile(samples, [2.5, 97.5])
        lo_f = float(lo) if math.isfinite(float(lo)) else None
        hi_f = float(hi) if math.isfinite(float(hi)) else None

    return {
        "point": point if math.isfinite(point) else None,
        "ci_low": lo_f,
        "ci_high": hi_f,
        "vol_scale": vol_scale,
        "n_days": int(n),
        "n_boot": int(n_boot),
        "mean_block": float(mean_block),
    }


def _fmt_pct(val: float | None) -> str:
    if val is None or not math.isfinite(float(val)):
        return "N/A"
    return f"{float(val) * 100.0:.2f}%"


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    if val is None or not math.isfinite(float(val)):
        return "N/A"
    return f"{float(val):.{decimals}f}"


def _fmt_pass(val: bool) -> str:
    return "PASS" if val else "FAIL"


def _fmt_days(val: float) -> str:
    if float(val).is_integer():
        return str(int(val))
    return f"{float(val):.2f}"


def report(
    registry_path: str | Path,
    forward_dir: str | Path,
    now: datetime | pd.Timestamp | str | None = None,
    seed: int = 42,
    n_boot: int = 2000,
    mean_block: float = 20,
) -> tuple[str, dict[str, Any]]:
    """Generate and persist Markdown and JSON forward-test reports (SPEC 18.4)."""
    reg_path = Path(registry_path)
    fwd_dir = Path(forward_dir)

    state = _load_state(fwd_dir)
    reg_sha = _verify_registry_locked(reg_path, state)
    reg = load_registry(reg_path)

    symbols = list(reg["market"]["symbols"])
    interval = str(reg["market"]["interval"])
    ppy = timeframe.periods_per_year(interval)
    initial = float(reg["capital"]["initial_usdt"])
    days_required = float(reg["forward_days_required"])
    days_req_label = _fmt_days(days_required)
    n_registered = int(reg.get("n_registered", len(reg["entries"]) - 1))
    label = str(reg.get("label", DEFAULT_LABEL))

    candles = {sym: load_forward_candles(fwd_dir, sym, interval) for sym in symbols}
    t0 = _to_utc_timestamp(state["t0_utc"])
    now_ts = _to_utc_timestamp(now)

    last_bars = {sym: candles[sym].index[-1] for sym in symbols}
    last_common_bar = min(last_bars.values())
    days_elapsed = max(0.0, (last_common_bar - t0).total_seconds() / 86400.0)
    forward_bars_per_symbol = {
        sym: int(len(candles[sym].loc[candles[sym].index >= t0])) for sym in symbols
    }
    has_enough_data = all(count >= 2 for count in forward_bars_per_symbol.values())

    positions = compute_positions(reg, candles)
    sim_1x = simulate(reg, candles, t0, cost_mult=1.0, positions=positions)
    sim_2x = simulate(reg, candles, t0, cost_mult=2.0, positions=positions)

    bh_res_1x = sim_1x["bh"]
    bh_pm = bh_res_1x["portfolio_metrics"]

    entry_summaries: dict[str, dict[str, Any]] = {}
    small_sample_ids: list[str] = []

    for entry in reg["entries"]:
        entry_id = str(entry["id"])
        res_1x = sim_1x[entry_id]
        res_2x = sim_2x[entry_id]
        pm = res_1x["portfolio_metrics"]
        pm_2x = res_2x["portfolio_metrics"]

        num_trades = int(pm.get("num_trades") or 0)
        is_small_sample = num_trades < MIN_ROUND_TRIPS_WARNING
        if entry_id != "bh" and is_small_sample:
            small_sample_ids.append(entry_id)

        summary: dict[str, Any] = {
            "id": entry_id,
            "strategy": entry["strategy"],
            "params": entry["params"],
            "total_return": pm.get("total_return"),
            "return_2x": pm_2x.get("total_return"),
            "sharpe_daily_annualised": _sharpe_daily_annualised(res_1x["portfolio_equity"]),
            "max_drawdown": pm.get("max_drawdown"),
            "exposure": pm.get("exposure"),
            "num_trades": num_trades,
            "small_sample_warning": is_small_sample,
        }

        if entry_id != "bh":
            coin_contrib = validation.coin_contribution(
                res_1x["symbol_equities"],
                bh_res_1x["symbol_equities"],
                initial,
                ppy,
            )
            summary["gate"] = validation.holdout_gate(
                pm,
                bh_pm,
                pm_2x.get("total_return"),
                coin_contrib,
                min_round_trips=MIN_ROUND_TRIPS_WARNING,
            )
        else:
            summary["gate"] = None

        entry_summaries[entry_id] = summary

    ci_ready = has_enough_data and (days_elapsed >= days_required)
    ci_status = "computed" if ci_ready else f"not computed (needs {days_req_label} days)"
    bootstrap_ci: dict[str, dict[str, Any]] | None = None
    if ci_ready:
        rng = np.random.default_rng(seed)
        bootstrap_ci = {}
        for entry in reg["entries"]:
            entry_id = str(entry["id"])
            if entry_id == "bh":
                continue
            bootstrap_ci[entry_id] = _bootstrap_vol_matched_excess_ci(
                strat_equity=sim_1x[entry_id]["portfolio_equity"],
                bh_equity=bh_res_1x["portfolio_equity"],
                n_boot=n_boot,
                mean_block=mean_block,
                rng=rng,
            )

    ts_slug = now_ts.strftime("%Y%m%dT%H%M%SZ")
    reports_dir = fwd_dir / "reports"
    md_path = reports_dir / f"forward_report_{ts_slug}.md"
    json_path = reports_dir / f"forward_report_{ts_slug}.json"
    report_git_commit = bt_report._git_commit()

    lines: list[str] = [
        f"# Forward test - {label}. N = {n_registered} registered strategies (bh excluded).",
        "",
        f"- **Report generated (UTC):** `{now_ts.isoformat()}`",
        f"- **Start time (`t0` UTC):** `{t0.isoformat()}`",
        f"- **Last common bar (UTC):** `{last_common_bar.isoformat()}`",
        f"- **Days elapsed / required:** `{days_elapsed:.2f} / {days_req_label}`",
        f"- **Registry SHA-256:** `{reg_sha[:12]}`",
        f"- **Git commit (init / report):** `{state.get('git_commit')}` / `{report_git_commit}`",
        f"- **Market:** `{', '.join(symbols)}` (`{interval}`)",
        (
            f"- **Assumed costs (1x):** fee `{_fmt_pct(float(reg['costs']['fee_per_side']))}`, "
            f"slippage `{_fmt_pct(float(reg['costs']['slippage_per_side']))}` per side; "
            f"initial capital `{initial:.0f}` USDT per symbol"
        ),
        "",
    ]

    if not has_enough_data:
        lines.extend(
            [
                "> **Status:** not enough forward data (need at least 2 closed bars at or after `t0` for every symbol).",
                "",
            ]
        )

    lines.extend(
        [
            "## Summary Performance (Portfolio, 1x Costs)",
            "",
            "| ID | Strategy | Total Return | Return (2x) | Daily Sharpe (Ann.) | Max DD | Exposure | Round Trips | Sample Note |",
            "|---|---|---:|---:|---:|---:|---:|---:|---|",
        ]
    )
    for entry in reg["entries"]:
        eid = str(entry["id"])
        s = entry_summaries[eid]
        if not has_enough_data:
            sample_note = "not enough forward data"
        elif eid == "bh":
            sample_note = "baseline"
        elif s["small_sample_warning"]:
            sample_note = f"small sample (< {MIN_ROUND_TRIPS_WARNING} trades)"
        else:
            sample_note = "ok"
        lines.append(
            f"| {eid} | `{s['strategy']}` | {_fmt_pct(s['total_return'])} | "
            f"{_fmt_pct(s['return_2x'])} | {_fmt_num(s['sharpe_daily_annualised'])} | "
            f"{_fmt_pct(s['max_drawdown'])} | {_fmt_pct(s['exposure'])} | "
            f"{s['num_trades']} | {sample_note} |"
        )

    if small_sample_ids:
        lines.extend(
            [
                "",
                f"> **Small sample warning:** Fewer than {MIN_ROUND_TRIPS_WARNING} portfolio round trips for: "
                + ", ".join(f"`{eid}`" for eid in small_sample_ids)
                + ".",
            ]
        )

    lines.extend(
        [
            "",
            "## Elimination Gate (SPEC 8.1.2, h1-h4)",
            "",
            "> Passing this gate means 'not eliminated yet', not evidence.",
            "",
            "| ID | h1 (Ret>0) | h2 (MDD>=BH) | h3 (2x Ret>0) | h4 (Best Coin<=70%) | Best Coin Share | Verdict | Small Sample |",
            "|---|---|---|---|---|---:|---|---|",
        ]
    )
    for entry in reg["entries"]:
        eid = str(entry["id"])
        if eid == "bh":
            continue
        gate = entry_summaries[eid]["gate"]
        chk = gate["checks"]
        warn_str = (
            f"YES ({gate['num_trades']} < {gate['min_round_trips']})"
            if gate["low_sample_warning"]
            else "NO"
        )
        lines.append(
            f"| {eid} | {_fmt_pass(chk['h1'])} | {_fmt_pass(chk['h2'])} | "
            f"{_fmt_pass(chk['h3'])} | {_fmt_pass(chk['h4'])} | "
            f"{_fmt_pct(gate['best_coin_share'])} | **{gate['verdict']}** | {warn_str} |"
        )

    lines.extend(
        [
            "",
            "## Bootstrap 95% CI vs Volatility-Matched Buy & Hold",
            "",
        ]
    )
    if not ci_ready or bootstrap_ci is None:
        lines.append(f"- **Status:** {ci_status}")
    else:
        lines.extend(
            [
                f"- **Method:** Stationary bootstrap (`n_boot={n_boot}`, `mean_block={mean_block}`, `seed={seed}`) "
                "on annualised mean daily excess return `365 * mean(r_k - r_bh * std(r_k)/std(r_bh))`.",
                "",
                "| ID | Point (Ann. Excess) | 95% CI Low (2.5%) | 95% CI High (97.5%) | Vol Scale | Days |",
                "|---|---:|---:|---:|---:|---:|",
            ]
        )
        for entry in reg["entries"]:
            eid = str(entry["id"])
            if eid == "bh":
                continue
            ci = bootstrap_ci[eid]
            lines.append(
                f"| {eid} | {_fmt_pct(ci['point'])} | {_fmt_pct(ci['ci_low'])} | "
                f"{_fmt_pct(ci['ci_high'])} | {_fmt_num(ci['vol_scale'], 3)} | {ci['n_days']} |"
            )

    lines.extend(
        [
            "",
            "## Reading Rule (SPEC 18.2)",
            "",
            f"All entries are recorded under the label **{label}** (N = {n_registered}, excluding `bh`). "
            "Results must **not** be used to pick one of the registered strategies as the winner. "
            "Only a configuration that passes the SPEC 8.1.2 gate (h1-h4), beats volatility-matched buy & hold "
            "with a strictly positive 95% bootstrap CI lower bound, and (for any new configuration) was pre-registered "
            "under the full protocol may be proposed for v5.",
            "",
        ]
    )

    markdown = "\n".join(lines)

    raw_data: dict[str, Any] = {
        "label": label,
        "n_registered": n_registered,
        "generated_utc": now_ts.isoformat(),
        "t0_utc": t0.isoformat(),
        "last_common_bar_utc": last_common_bar.isoformat(),
        "last_bar_per_symbol": {sym: ts.isoformat() for sym, ts in last_bars.items()},
        "forward_bars_per_symbol": forward_bars_per_symbol,
        "has_enough_data": has_enough_data,
        "days_elapsed": days_elapsed,
        "days_required": days_required,
        "registry_path": str(reg_path),
        "registry_sha256": reg_sha,
        "git_commit_init": state.get("git_commit"),
        "git_commit_report": report_git_commit,
        "symbols": symbols,
        "interval": interval,
        "entries": entry_summaries,
        "small_sample_ids": small_sample_ids,
        "bootstrap_ci_status": ci_status,
        "bootstrap_ci": bootstrap_ci,
        "report_md_path": str(md_path),
        "report_json_path": str(json_path),
    }
    clean_data = validation.sanitize_json(raw_data)

    _atomic_write_text(markdown, md_path)
    _atomic_write_text(
        json.dumps(clean_data, indent=2, sort_keys=True, allow_nan=False) + "\n",
        json_path,
    )
    return markdown, clean_data
