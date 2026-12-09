"""SPEC section 19 risk overlays (Part B) and kill-switch calibration (Part A)."""

from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from crypto_bt import cli, data, engine_frac, forward, metrics, portfolio, report, timeframe, validation
from crypto_bt.strategies import STRATEGIES, expand_grid

DEFAULT_RISK_CONFIG = "configs/risk_overlays.yaml"
ANNUALISE_1H = math.sqrt(24.0 * 365.0)
ALLOWED_OVERLAYS = ("VT", "DVT")
PUBLIC_SPLITS = ("train", "validation")
_INTERNAL_SPLITS = ("train", "validation", "trainval")

DEFAULT_N_BOOT = 2000
DEFAULT_MEAN_BLOCK = 20.0
DEFAULT_HORIZON_DAYS = 365
Z95 = 1.6448536269514722


def _is_finite_number(val: Any) -> bool:
    if val is None or isinstance(val, bool):
        return False
    if not isinstance(val, (int, float, np.integer, np.floating)):
        return False
    return math.isfinite(float(val))


def _check_positive_int(val: Any, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, np.integer)) or int(val) <= 0:
        raise ValueError(f"{name} must be a positive integer, got {val!r}")
    return int(val)


def _check_public_split(split_name: str) -> None:
    if split_name not in PUBLIC_SPLITS:
        raise ValueError(
            f"Risk evaluation only allows splits {list(PUBLIC_SPLITS)} "
            f"(holdout/test never allowed), got {split_name!r}"
        )


def _check_internal_split(split_name: str) -> None:
    if split_name not in _INTERNAL_SPLITS:
        raise ValueError(
            f"Invalid split {split_name!r}; holdout/test splits are never allowed for risk commands"
        )


def _cost_mult_key(mult: float) -> str:
    m = float(mult)
    return f"{int(m)}x" if m.is_integer() else f"{m:g}x"


def _fmt_sig6(val: float) -> str:
    s = f"{float(val):.6g}"
    if "e" in s or "E" in s:
        mant, exp = s.lower().split("e", 1)
        if "." not in mant:
            mant = mant + ".0"
        return f"{mant}e{exp}"
    return s


def _fmt_pct(val: float | None) -> str:
    if not _is_finite_number(val):
        return "N/A"
    return f"{float(val) * 100.0:.2f}%"


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    if not _is_finite_number(val):
        return "N/A"
    return f"{float(val):.{decimals}f}"


def _fmt_int(val: int | None) -> str:
    if val is None or isinstance(val, bool):
        return "N/A"
    return str(int(val))


def ewma_sigma(
    close: pd.Series,
    half_life_bars: int,
    downside: bool = False,
    periods_per_year: float = 24.0 * 365.0,
) -> pd.Series:
    """Compute causal annualised EWMA volatility (or downside semideviation) of simple returns.

    Uses only data up to bar ``t``:
      - ``r = close.pct_change(fill_method=None)``
      - ``x = r.clip(upper=0.0) ** 2`` when ``downside=True``, else ``r ** 2``
      - ``s2 = x.ewm(halflife=half_life_bars, adjust=False, min_periods=half_life_bars).mean()``
      - returns ``sqrt(s2) * sqrt(periods_per_year)``
    """
    hl = _check_positive_int(half_life_bars, "half_life_bars")
    if not _is_finite_number(periods_per_year) or float(periods_per_year) <= 0.0:
        raise ValueError(f"periods_per_year must be finite and positive, got {periods_per_year!r}")
    ann_factor = math.sqrt(float(periods_per_year))

    c = close.astype("float64")
    r = c.pct_change(fill_method=None)
    x = (r.clip(upper=0.0) ** 2) if downside else (r ** 2)
    s2 = x.ewm(halflife=hl, adjust=False, min_periods=hl).mean()
    out = np.sqrt(s2) * ann_factor
    out.name = "ewma_sigma_downside" if downside else "ewma_sigma"
    return out


def overlay_weights(
    signal: pd.Series,
    sigma_hat: pd.Series,
    sigma_target: float,
) -> pd.Series:
    """Scale a 0/1 signal by ``min(1, sigma_target / sigma_hat)`` with no leverage.

    Where ``sigma_hat`` is NaN, non-finite, or ``<= 0``, the scaling factor is
    ``1.0`` (overlay inactive during warm-up). Masks before dividing so no
    ``RuntimeWarning`` is emitted.
    """
    if not _is_finite_number(sigma_target) or float(sigma_target) <= 0.0:
        raise ValueError(f"sigma_target must be finite and positive, got {sigma_target!r}")
    target_f = float(sigma_target)

    sig = signal.astype("float64")
    sig_arr = sig.to_numpy(dtype=np.float64)
    if len(sig_arr) > 0:
        if not np.all(np.isfinite(sig_arr)):
            raise ValueError("signal must not contain NaN or Inf")
        if np.any((sig_arr < 0.0) | (sig_arr > 1.0)):
            raise ValueError("signal values must be in [0, 1]")

    sh = sigma_hat.astype("float64") if sigma_hat.index.equals(sig.index) else sigma_hat.reindex(sig.index).astype("float64")
    sh_arr = sh.to_numpy(dtype=np.float64)

    valid = np.isfinite(sh_arr) & (sh_arr > 0.0)
    factor = np.ones(len(sig_arr), dtype=np.float64)
    factor[valid] = np.minimum(1.0, target_f / sh_arr[valid])
    weights = np.clip(sig_arr * factor, 0.0, 1.0)
    return pd.Series(weights, index=sig.index, name="weight", dtype="float64")


def _unpack_loaded_symbol(
    symbol: str,
    interval: str,
    loaded_data: dict[str, Any] | None,
) -> tuple[pd.DataFrame, Path, str]:
    if loaded_data is not None and symbol in loaded_data:
        item = loaded_data[symbol]
        if isinstance(item, pd.DataFrame):
            return item, Path(f"<memory:{symbol}_{interval}>"), ""
        df, p, sha = item
        return df, Path(p), str(sha)
    df = data.load(symbol, interval=interval)
    p = data.processed_path(symbol, interval=interval)
    return df, p, data.file_sha256(p)


def _load_all_symbols(
    base_cfg: dict,
    loaded_data: dict[str, Any] | None = None,
) -> dict[str, tuple[pd.DataFrame, Path, str]]:
    symbols = list(base_cfg["market"]["symbols"])
    interval = str(base_cfg["market"].get("interval", "1d"))
    out: dict[str, tuple[pd.DataFrame, Path, str]] = {}
    for sym in symbols:
        out[sym] = _unpack_loaded_symbol(sym, interval, loaded_data)
    return out


def sigma_targets(
    cfg_base: dict,
    half_life_bars: int,
    loaded_data: dict[str, Any] | None = None,
) -> dict[str, dict[str, float]]:
    """Compute per-symbol Train median EWMA volatility targets for VT and DVT."""
    hl = _check_positive_int(half_life_bars, "half_life_bars")
    symbols = list(cfg_base["market"]["symbols"])
    interval = str(cfg_base["market"].get("interval", "1d"))
    ppy = timeframe.periods_per_year(interval)

    out: dict[str, dict[str, float]] = {"VT": {}, "DVT": {}}
    for sym in symbols:
        df, _, _ = _unpack_loaded_symbol(sym, interval, loaded_data)
        warmup_df, train_df = cli.split(df, cfg_base, "train")
        if train_df.empty:
            raise ValueError(f"No rows for {sym} in split 'train'")

        for overlay, downside in (("VT", False), ("DVT", True)):
            sig_s = ewma_sigma(
                warmup_df["close"],
                hl,
                downside=downside,
                periods_per_year=ppy,
            )
            train_vals = sig_s.loc[train_df.index].dropna()
            train_vals = train_vals[np.isfinite(train_vals)]
            if train_vals.empty:
                raise ValueError(
                    f"No valid {overlay} EWMA sigma values for {sym} in train split "
                    f"(half_life_bars={hl}, train_rows={len(train_df)})"
                )
            med = float(train_vals.median())
            if not math.isfinite(med) or med <= 0.0:
                raise ValueError(
                    f"Non-positive {overlay} median sigma ({med!r}) for {sym} in train split"
                )
            out[overlay][sym] = med

    return out


def format_sigma_targets_yaml(targets: dict[str, dict[str, float]]) -> str:
    """Format sigma_target mapping as a YAML block with 6 significant digits."""
    lines = ["sigma_target:"]
    for overlay in ALLOWED_OVERLAYS:
        if overlay not in targets:
            continue
        lines.append(f"  {overlay}:")
        sym_map = targets[overlay]
        for sym, val in sym_map.items():
            lines.append(f"    {sym}: {_fmt_sig6(float(val))}")
    return "\n".join(lines)


def resolve_base_config_path(
    base_config: str | Path,
    risk_config_path: str | Path | None = None,
) -> Path:
    """Resolve base_config path directly, relative to risk_config_path, or from repo root."""
    p = Path(base_config)
    if p.is_absolute() or p.exists() or risk_config_path is None:
        return p
    rc_dir = Path(risk_config_path).resolve().parent
    for base_dir in (rc_dir, rc_dir.parent):
        alt = base_dir / p
        if alt.exists():
            return alt
    return p


def load_base_config(
    risk_cfg: dict,
    risk_config_path: str | Path | None = None,
) -> dict:
    """Load the base YAML config referenced by a risk overlay config."""
    base_raw = risk_cfg.get("base_config")
    if not isinstance(base_raw, str) or not base_raw.strip():
        raise ValueError("Risk config missing non-empty 'base_config' path")
    p = resolve_base_config_path(base_raw, risk_config_path=risk_config_path)
    return cli.load_config(p)


def _validate_risk_cfg_dict(
    raw: dict[str, Any],
    *,
    require_targets: bool,
    base_cfg: dict | None = None,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Risk config must be a YAML mapping")

    base_config_raw = raw.get("base_config")
    if not isinstance(base_config_raw, str) or not base_config_raw.strip():
        raise ValueError("Risk config 'base_config' must be a non-empty string")

    hl = _check_positive_int(raw.get("half_life_bars"), "half_life_bars")

    band_raw = raw.get("band")
    if not _is_finite_number(band_raw) or float(band_raw) < 0.0 or float(band_raw) >= 1.0:
        raise ValueError(f"Risk config 'band' must be finite and in [0, 1), got {band_raw!r}")
    band_val = float(band_raw)

    overlays_raw = raw.get("overlays")
    if not isinstance(overlays_raw, list) or not overlays_raw:
        raise ValueError("Risk config 'overlays' must be a non-empty list")
    seen_ov: set[str] = set()
    overlays: list[str] = []
    for ov in overlays_raw:
        if not isinstance(ov, str) or ov not in ALLOWED_OVERLAYS:
            raise ValueError(
                f"Unknown overlay {ov!r}; allowed overlays are {list(ALLOWED_OVERLAYS)}"
            )
        if ov in seen_ov:
            raise ValueError(f"Duplicate overlay {ov!r} in risk config")
        seen_ov.add(ov)
        overlays.append(ov)

    signals_raw = raw.get("signals")
    if not isinstance(signals_raw, list) or not signals_raw:
        raise ValueError("Risk config 'signals' must be a non-empty list")

    empty_df = pd.DataFrame(
        {
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
        }
    )
    seen_ids: set[str] = set()
    validated_signals: list[dict[str, Any]] = []
    for idx, entry in enumerate(signals_raw):
        if not isinstance(entry, dict):
            raise ValueError(f"Risk config signal #{idx} must be a mapping")
        sig_id = entry.get("id")
        if not isinstance(sig_id, str) or not sig_id.strip():
            raise ValueError(f"Risk config signal #{idx} must have a non-empty string 'id'")
        if sig_id in seen_ids:
            raise ValueError(f"Duplicate signal id {sig_id!r} in risk config")
        seen_ids.add(sig_id)

        strategy = entry.get("strategy")
        if not isinstance(strategy, str) or strategy not in STRATEGIES:
            raise ValueError(f"Unknown strategy {strategy!r} for signal {sig_id!r}")

        raw_params = entry.get("params", {})
        if raw_params is None:
            raw_params = {}
        if not isinstance(raw_params, dict):
            raise ValueError(f"Signal {sig_id!r} params must be a mapping")
        params = dict(raw_params)

        if strategy == "buy_hold" and params:
            raise ValueError(f"buy_hold signal {sig_id!r} takes no parameters, got {params!r}")

        grid_spec = {k: [v] for k, v in params.items()}
        try:
            accepted = expand_grid(strategy, grid_spec)
        except TypeError as exc:
            raise ValueError(
                f"Invalid parameter signature for {sig_id!r} ({strategy}): {exc}"
            ) from exc
        if not accepted:
            raise ValueError(
                f"Parameters rejected as invalid for {sig_id!r} ({strategy}): {params!r}"
            )
        if not params and strategy != "buy_hold":
            try:
                STRATEGIES[strategy](empty_df, **params)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Missing required parameters for {sig_id!r} ({strategy}): {exc}"
                ) from exc

        validated_signals.append({"id": sig_id, "strategy": strategy, "params": params})

    criteria_raw = raw.get("criteria")
    if not isinstance(criteria_raw, dict):
        raise ValueError("Risk config 'criteria' must be a mapping")

    mdd_min_raw = criteria_raw.get("mdd_rel_reduction_min")
    if not _is_finite_number(mdd_min_raw) or float(mdd_min_raw) < 0.0 or float(mdd_min_raw) > 1.0:
        raise ValueError(
            f"criteria.mdd_rel_reduction_min must be finite and in [0, 1], got {mdd_min_raw!r}"
        )
    sharpe_drop_raw = criteria_raw.get("sharpe_drop_max")
    if not _is_finite_number(sharpe_drop_raw) or float(sharpe_drop_raw) < 0.0:
        raise ValueError(
            f"criteria.sharpe_drop_max must be finite and non-negative, got {sharpe_drop_raw!r}"
        )
    cost_mult_raw = criteria_raw.get("cost_mult_positive")
    if not _is_finite_number(cost_mult_raw) or float(cost_mult_raw) <= 0.0:
        raise ValueError(
            f"criteria.cost_mult_positive must be finite and positive, got {cost_mult_raw!r}"
        )
    criteria = {
        "mdd_rel_reduction_min": float(mdd_min_raw),
        "sharpe_drop_max": float(sharpe_drop_raw),
        "cost_mult_positive": float(cost_mult_raw),
    }

    st_raw = raw.get("sigma_target")
    sigma_target_norm: dict[str, dict[str, float]] = {}
    if require_targets:
        if base_cfg is None:
            raise ValueError("base_cfg is required to validate complete sigma_target entries")
        symbols = list(base_cfg["market"]["symbols"])
        if not symbols:
            raise ValueError("Base config market.symbols must be non-empty")
        if not isinstance(st_raw, dict):
            raise ValueError("Risk config 'sigma_target' must be a mapping")
        for ov in overlays:
            ov_map = st_raw.get(ov)
            if not isinstance(ov_map, dict) or not ov_map:
                raise ValueError(
                    f"Risk config sigma_target.{ov} is empty or missing; "
                    "fill from Train via 'risk-sigma-targets' first"
                )
            norm_sym_map: dict[str, float] = {}
            for sym in symbols:
                if sym not in ov_map:
                    raise ValueError(
                        f"Risk config sigma_target.{ov} missing symbol {sym!r}"
                    )
                val = ov_map[sym]
                if not _is_finite_number(val) or float(val) <= 0.0:
                    raise ValueError(
                        f"Risk config sigma_target.{ov}.{sym} must be a positive finite number, got {val!r}"
                    )
                norm_sym_map[sym] = float(val)
            sigma_target_norm[ov] = norm_sym_map
    else:
        if st_raw is None:
            sigma_target_norm = {ov: {} for ov in overlays}
        elif isinstance(st_raw, dict):
            for ov_key, ov_val in st_raw.items():
                if ov_key not in ALLOWED_OVERLAYS:
                    raise ValueError(
                        f"Unknown overlay {ov_key!r} in sigma_target; allowed {list(ALLOWED_OVERLAYS)}"
                    )
                if ov_val is None:
                    sigma_target_norm[ov_key] = {}
                elif isinstance(ov_val, dict):
                    norm_sym_map = {}
                    for sym, val in ov_val.items():
                        if not _is_finite_number(val) or float(val) <= 0.0:
                            raise ValueError(
                                f"Risk config sigma_target.{ov_key}.{sym} must be a positive finite number, got {val!r}"
                            )
                        norm_sym_map[str(sym)] = float(val)
                    sigma_target_norm[ov_key] = norm_sym_map
                else:
                    raise ValueError(
                        f"Risk config sigma_target.{ov_key} must be a mapping or null, got {ov_val!r}"
                    )
            for ov in overlays:
                sigma_target_norm.setdefault(ov, {})
        else:
            raise ValueError("Risk config 'sigma_target' must be a mapping or null")

    out = dict(raw)
    out["base_config"] = base_config_raw
    out["half_life_bars"] = hl
    out["band"] = band_val
    out["overlays"] = overlays
    out["signals"] = validated_signals
    out["criteria"] = criteria
    out["sigma_target"] = sigma_target_norm
    return out


def load_risk_config(
    path: str | Path,
    require_targets: bool = True,
    base_cfg: dict | None = None,
) -> dict[str, Any]:
    """Load and validate a SPEC 19 risk overlay YAML config."""
    p = Path(path)
    with open(p, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict):
        raise ValueError(f"Risk config at {p} must be a YAML mapping")

    resolved_base_cfg = base_cfg
    if require_targets and resolved_base_cfg is None:
        base_raw = raw.get("base_config")
        if not isinstance(base_raw, str) or not base_raw.strip():
            raise ValueError("Risk config 'base_config' must be a non-empty string")
        resolved_base_cfg = cli.load_config(resolve_base_config_path(base_raw, risk_config_path=p))

    return _validate_risk_cfg_dict(raw, require_targets=require_targets, base_cfg=resolved_base_cfg)


def _prepare_split_data(
    base_cfg: dict,
    split_name: str,
    loaded_data: dict[str, tuple[pd.DataFrame, Path, str]],
) -> dict[str, dict[str, Any]]:
    _check_internal_split(split_name)
    symbols = list(base_cfg["market"]["symbols"])
    prepared: dict[str, dict[str, Any]] = {}
    for sym in symbols:
        df, p, sha = loaded_data[sym]
        warmup_df, split_df = cli.split(df, base_cfg, split_name)
        if split_df.empty:
            raise ValueError(f"No rows for {sym} in split {split_name!r}")
        prepared[sym] = {
            "df": df,
            "path": p,
            "sha": sha,
            "warmup_df": warmup_df,
            "split_df": split_df,
        }
    return prepared


def _run_from_split_weights(
    base_cfg: dict,
    prepared: dict[str, dict[str, Any]],
    split_weights: dict[str, pd.Series],
    *,
    band: float,
    cost_mult: float = 1.0,
    exec_open: dict[str, pd.Series] | None = None,
) -> dict[str, Any]:
    if not _is_finite_number(cost_mult) or float(cost_mult) < 0.0:
        raise ValueError(f"cost_mult must be finite and non-negative, got {cost_mult!r}")

    symbols = list(base_cfg["market"]["symbols"])
    interval = str(base_cfg["market"].get("interval", "1d"))
    ppy = timeframe.periods_per_year(interval)
    mult = float(cost_mult)
    fee_val = float(base_cfg["costs"]["fee_per_side"]) * mult
    slippage_val = float(base_cfg["costs"]["slippage_per_side"]) * mult
    initial = float(base_cfg["capital"]["initial_usdt"])

    symbol_equities: dict[str, pd.Series] = {}
    symbol_trades: dict[str, list[dict[str, Any]]] = {}
    symbol_metrics: dict[str, dict[str, Any]] = {}
    symbol_held_weights: dict[str, pd.Series] = {}
    data_manifest: dict[str, dict[str, Any]] = {}

    for sym in symbols:
        item = prepared[sym]
        df = item["df"]
        split_df = item["split_df"]
        w_slice = split_weights[sym]

        if exec_open is not None and sym in exec_open:
            eo_s = exec_open[sym]
            open_arr = (
                eo_s.to_numpy()
                if eo_s.index.equals(split_df.index)
                else eo_s.reindex(split_df.index).to_numpy()
            )
        else:
            open_arr = split_df["open"].to_numpy()

        eq_arr, raw_trades, hw_arr = engine_frac.run_weights(
            open_arr,
            split_df["close"].to_numpy(),
            w_slice.to_numpy(),
            fee=fee_val,
            slippage=slippage_val,
            initial=initial,
            band=band,
        )
        eq_series = pd.Series(eq_arr, index=split_df.index, name="equity")
        hw_series = pd.Series(hw_arr, index=split_df.index, name="held_weight")

        annotated_trades: list[dict[str, Any]] = []
        for trade in raw_trades:
            row = dict(trade)
            row["date"] = split_df.index[int(trade["index"])].isoformat()
            annotated_trades.append(row)

        symbol_equities[sym] = eq_series
        symbol_trades[sym] = annotated_trades
        symbol_held_weights[sym] = hw_series
        symbol_metrics[sym] = metrics.compute(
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

        data_manifest[sym] = {
            "path": str(item["path"]),
            "sha256": str(item["sha"]),
            "first_date": df.index[0].isoformat(),
            "last_date": df.index[-1].isoformat(),
            "split_first_date": split_df.index[0].isoformat(),
            "split_last_date": split_df.index[-1].isoformat(),
            "split_rows": len(split_df),
            "filled_bars": filled_bars,
            "fills_on_filled_bars": fills_on_filled,
            "split_sha256": cli.split_sha256(split_df),
        }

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

    if symbols and not port_equity.empty:
        aligned_hw = [
            symbol_held_weights[sym]
            .reindex(port_equity.index)
            .fillna(0.0)
            .to_numpy(dtype=np.float64)
            for sym in symbols
        ]
        avg_weight: float | None = float(np.mean(aligned_hw))
    else:
        avg_weight = None

    total_costs_usdt = float(
        sum(
            float(t.get("fee", 0.0)) + float(t.get("slippage_cost", 0.0))
            for t in port_trades
        )
    )
    num_rebalances = int(sum(1 for t in port_trades if t.get("side") == "rebalance"))

    return {
        "symbol_equities": symbol_equities,
        "symbol_trades": symbol_trades,
        "symbol_metrics": symbol_metrics,
        "symbol_held_weights": symbol_held_weights,
        "data_manifest": data_manifest,
        "portfolio_equity": port_equity,
        "portfolio_trades": port_trades,
        "portfolio_metrics": port_metrics,
        "avg_weight": avg_weight,
        "turnover_per_year": port_metrics.get("turnover_per_year"),
        "total_costs_pct": port_metrics.get("total_costs_pct"),
        "total_costs_usdt": total_costs_usdt,
        "num_rebalances": num_rebalances,
    }


def _compute_split_weights_for_signal(
    risk_cfg: dict,
    base_cfg: dict,
    prepared: dict[str, dict[str, Any]],
    signal_entry: dict[str, Any],
    overlay: str | None,
    *,
    precomputed_signals: dict[str, pd.Series] | None = None,
    precomputed_sigmas: dict[str, dict[str, pd.Series]] | None = None,
) -> dict[str, pd.Series]:
    if overlay is not None and overlay not in ALLOWED_OVERLAYS:
        raise ValueError(
            f"Unknown overlay {overlay!r}; expected None or one of {list(ALLOWED_OVERLAYS)}"
        )

    strategy = str(signal_entry["strategy"])
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy {strategy!r}")
    params = dict(signal_entry.get("params") or {})
    strategy_fn = STRATEGIES[strategy]

    symbols = list(base_cfg["market"]["symbols"])
    interval = str(base_cfg["market"].get("interval", "1d"))
    ppy = timeframe.periods_per_year(interval)

    hl = int(risk_cfg["half_life_bars"]) if overlay is not None else None
    st_map: dict[str, Any] = {}
    if overlay is not None:
        st_all = risk_cfg.get("sigma_target")
        if not isinstance(st_all, dict) or not isinstance(st_all.get(overlay), dict):
            raise ValueError(f"Missing sigma_target mapping for overlay {overlay!r}")
        st_map = st_all[overlay]

    split_weights: dict[str, pd.Series] = {}
    for sym in symbols:
        item = prepared[sym]
        warmup_df = item["warmup_df"]
        split_df = item["split_df"]

        if precomputed_signals is not None and sym in precomputed_signals:
            full_sig = precomputed_signals[sym]
        else:
            full_sig = strategy_fn(warmup_df, **params)

        if overlay is None:
            full_w = full_sig.astype("float64")
        else:
            if sym not in st_map or not _is_finite_number(st_map[sym]) or float(st_map[sym]) <= 0.0:
                raise ValueError(
                    f"Missing or invalid sigma_target.{overlay}.{sym} in risk config"
                )
            if (
                precomputed_sigmas is not None
                and overlay in precomputed_sigmas
                and sym in precomputed_sigmas[overlay]
            ):
                sigma_hat = precomputed_sigmas[overlay][sym]
            else:
                sigma_hat = ewma_sigma(
                    warmup_df["close"],
                    hl,  # type: ignore[arg-type]
                    downside=(overlay == "DVT"),
                    periods_per_year=ppy,
                )
            full_w = overlay_weights(full_sig, sigma_hat, float(st_map[sym]))

        split_weights[sym] = full_w.loc[split_df.index]

    return split_weights


def run_config(
    risk_cfg: dict,
    base_cfg: dict,
    split_name: str,
    signal_entry: dict[str, Any],
    overlay: str | None,
    cost_mult: float = 1.0,
    loaded_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one signal with an optional risk overlay on ``train`` or ``validation``."""
    _check_public_split(split_name)
    if overlay is not None and overlay not in ALLOWED_OVERLAYS:
        raise ValueError(
            f"Unknown overlay {overlay!r}; expected None or one of {list(ALLOWED_OVERLAYS)}"
        )

    loaded = _load_all_symbols(base_cfg, loaded_data)
    prepared = _prepare_split_data(base_cfg, split_name, loaded)
    split_weights = _compute_split_weights_for_signal(
        risk_cfg, base_cfg, prepared, signal_entry, overlay
    )
    band = 0.0 if overlay is None else float(risk_cfg["band"])
    return _run_from_split_weights(
        base_cfg,
        prepared,
        split_weights,
        band=band,
        cost_mult=cost_mult,
    )


def stationary_bootstrap_path_indices(
    n: int,
    length: int,
    mean_block: float,
    rng: np.random.Generator,
) -> np.ndarray:
    """Draw a stationary-bootstrap index path of ``length`` over ``range(n)``.

    Block lengths follow a geometric distribution with mean ``mean_block`` and
    indices wrap modulo ``n``. Works for any ``n >= 1`` (including ``n < length``).
    """
    n_int = int(n)
    len_int = int(length)
    mb = float(mean_block)
    if n_int < 0 or len_int < 0:
        raise ValueError("n and length must be non-negative")
    if not math.isfinite(mb) or mb < 1.0:
        raise ValueError("mean_block must be finite and >= 1")
    if n_int == 0 or len_int == 0:
        return np.empty(0, dtype=np.int64)

    p_jump = 1.0 / mb
    jumps = rng.random(len_int) < p_jump
    jumps[0] = True
    rand_idx = rng.integers(0, n_int, size=len_int, dtype=np.int64)
    pos = np.arange(len_int, dtype=np.int64)
    last_jump = np.maximum.accumulate(np.where(jumps, pos, np.int64(0)))
    return (rand_idx[last_jump] + (pos - last_jump)) % n_int


def _max_drawdown_from_returns(returns: np.ndarray) -> float:
    if len(returns) == 0:
        return 0.0
    eq = np.cumprod(1.0 + returns)
    peak = np.maximum.accumulate(np.concatenate(([1.0], eq)))[1:]
    with np.errstate(divide="ignore", invalid="ignore"):
        dd = np.where(peak > 0.0, eq / peak - 1.0, 0.0)
    return float(np.min(dd))


def _worst_window_return(returns: np.ndarray, days: int) -> float | None:
    if days <= 0 or len(returns) < days:
        return None
    eq = np.concatenate(([1.0], np.cumprod(1.0 + returns)))
    if len(eq) <= days:
        return None
    denom = eq[:-days]
    with np.errstate(divide="ignore", invalid="ignore"):
        win = np.where(denom > 0.0, eq[days:] / denom - 1.0, np.nan)
    finite = win[np.isfinite(win)]
    if len(finite) == 0:
        return None
    return float(np.min(finite))


def _daily_sharpe_from_returns(r: np.ndarray) -> float | None:
    if len(r) < 2 or float(np.max(r)) == float(np.min(r)):
        return None
    std_r = float(np.std(r, ddof=1))
    if std_r <= 0.0 or not math.isfinite(std_r):
        return None
    val = float(float(np.mean(r)) / std_r * math.sqrt(365.0))
    return val if math.isfinite(val) else None


def _bootstrap_mdd_1y(
    returns: np.ndarray,
    *,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    n_boot: int | None = None,
    mean_block: float = DEFAULT_MEAN_BLOCK,
    seed: int = 42,
) -> dict[str, float | None]:
    n_boot_eff = DEFAULT_N_BOOT if n_boot is None else int(n_boot)
    r = np.asarray(returns, dtype=np.float64)
    r = r[np.isfinite(r)]
    n = len(r)
    if n == 0 or n_boot_eff <= 0:
        return {"median": None, "q95": None, "q99": None}

    rng = np.random.default_rng(int(seed))
    mdds = np.empty(n_boot_eff, dtype=np.float64)
    for b in range(n_boot_eff):
        idx = stationary_bootstrap_path_indices(n, horizon_days, mean_block, rng)
        mdds[b] = _max_drawdown_from_returns(r[idx])
    return {
        "median": float(np.quantile(mdds, 0.50)),
        "q95": float(np.quantile(mdds, 0.05)),
        "q99": float(np.quantile(mdds, 0.01)),
    }


def risk_metrics(
    port_equity: pd.Series,
    seed: int = 42,
    n_boot: int | None = None,
    mean_block: float = DEFAULT_MEAN_BLOCK,
) -> dict[str, Any]:
    """Compute daily risk metrics from a portfolio equity series.

    Sign convention: ``max_drawdown``, ``worst_30d``, ``cvar_5``, and
    ``boot_mdd_1y`` quantiles are negative numbers (or ``0.0`` when flat).
    """
    n_boot_eff = DEFAULT_N_BOOT if n_boot is None else int(n_boot)
    eq = port_equity.astype("float64")
    if eq.empty:
        total_return: float | None = None
    else:
        start_val = float(eq.iloc[0])
        end_val = float(eq.iloc[-1])
        total_return = (
            float(end_val / start_val - 1.0)
            if (math.isfinite(start_val) and start_val > 0.0 and math.isfinite(end_val))
            else None
        )

    dr = validation.daily_returns(eq)
    r = dr.to_numpy(dtype=np.float64)
    r = r[np.isfinite(r)]
    n = len(r)

    if n == 0:
        return {
            "days": 0,
            "total_return": total_return,
            "sharpe": None,
            "max_drawdown": None,
            "worst_30d": None,
            "cvar_5": None,
            "boot_mdd_1y": {"median": None, "q95": None, "q99": None},
        }

    sharpe = _daily_sharpe_from_returns(r)
    mdd = _max_drawdown_from_returns(r)
    worst_30d = _worst_window_return(r, 30)
    k = max(1, math.ceil(0.05 * n))
    cvar_5 = float(np.mean(np.sort(r)[:k]))
    boot_mdd = _bootstrap_mdd_1y(
        r,
        horizon_days=DEFAULT_HORIZON_DAYS,
        n_boot=n_boot_eff,
        mean_block=mean_block,
        seed=seed,
    )

    return {
        "days": int(n),
        "total_return": total_return,
        "sharpe": sharpe,
        "max_drawdown": mdd,
        "worst_30d": worst_30d,
        "cvar_5": cvar_5,
        "boot_mdd_1y": boot_mdd,
    }


def _bailey_lopez_de_prado(mu_ann: float, sigma_ann: float) -> dict[str, float | None]:
    if not (math.isfinite(mu_ann) and math.isfinite(sigma_ann)) or mu_ann <= 0.0:
        return {"max_ql_95": None, "tuw_95_years": None}
    max_ql = float((Z95 * sigma_ann) ** 2 / (4.0 * mu_ann))
    tuw = float((Z95 * sigma_ann / mu_ann) ** 2)
    return {
        "max_ql_95": max_ql if math.isfinite(max_ql) else None,
        "tuw_95_years": tuw if math.isfinite(tuw) else None,
    }


def kill_switch_table(
    daily_returns: np.ndarray | pd.Series,
    seed: int = 42,
    n_boot: int | None = None,
    mean_block: float = DEFAULT_MEAN_BLOCK,
) -> dict[str, Any]:
    """Compute SPEC 19 Part A kill-switch thresholds from daily simple returns.

    Sign convention:
      - ``warn`` (median 1y MDD), ``stop_new`` (q95 1y MDD), and ``q99`` are
        negative drawdown numbers (``q99 <= stop_new <= warn <= 0``).
      - ``daily_loss_limit = max(0, -quantile(r, 0.005))`` over all days is a
        non-negative positive loss magnitude.
      - Bailey-Lopez de Prado ``max_ql_95`` (positive loss magnitude) and
        ``tuw_95_years`` (years) are report-only diagnostics, ``None`` when
        mean return ``<= 0``.
    """
    n_boot_eff = DEFAULT_N_BOOT if n_boot is None else int(n_boot)
    arr = np.asarray(daily_returns, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError("daily_returns must be a 1D array or Series")
    r = arr[np.isfinite(arr)]
    n = len(r)

    if n == 0:
        return {
            "days": 0,
            "warn": None,
            "stop_new": None,
            "q99": None,
            "daily_loss_limit": None,
            "bailey_lopez_de_prado": {
                "raw_mean": {"max_ql_95": None, "tuw_95_years": None},
                "half_mean": {"max_ql_95": None, "tuw_95_years": None},
            },
            "seed": int(seed),
            "n_boot": int(n_boot_eff),
            "mean_block": float(mean_block),
            "horizon_days": DEFAULT_HORIZON_DAYS,
        }

    boot = _bootstrap_mdd_1y(
        r,
        horizon_days=DEFAULT_HORIZON_DAYS,
        n_boot=n_boot_eff,
        mean_block=mean_block,
        seed=seed,
    )
    daily_loss_limit = float(max(0.0, -float(np.quantile(r, 0.005))))

    if n >= 2:
        mu_ann = float(np.mean(r) * 365.0)
        sigma_ann = float(np.std(r, ddof=1) * math.sqrt(365.0))
        bl_raw = _bailey_lopez_de_prado(mu_ann, sigma_ann)
        bl_half = _bailey_lopez_de_prado(0.5 * mu_ann, sigma_ann)
    else:
        bl_raw = {"max_ql_95": None, "tuw_95_years": None}
        bl_half = {"max_ql_95": None, "tuw_95_years": None}

    return {
        "days": int(n),
        "warn": boot["median"],
        "stop_new": boot["q95"],
        "q99": boot["q99"],
        "daily_loss_limit": daily_loss_limit,
        "bailey_lopez_de_prado": {
            "raw_mean": bl_raw,
            "half_mean": bl_half,
        },
        "seed": int(seed),
        "n_boot": int(n_boot_eff),
        "mean_block": float(mean_block),
        "horizon_days": DEFAULT_HORIZON_DAYS,
    }


def _vol_matched_excess_annualised(
    strat_equity: pd.Series,
    bh_equity: pd.Series,
) -> dict[str, float | int | None]:
    """Annualised mean daily excess return vs volatility-matched buy & hold (forward.py convention)."""
    sr = validation.daily_returns(strat_equity)
    br = validation.daily_returns(bh_equity)
    aligned = pd.concat([sr.rename("strat"), br.rename("bh")], axis=1, join="inner").dropna()
    r_k = aligned["strat"].to_numpy(dtype=np.float64)
    r_bh = aligned["bh"].to_numpy(dtype=np.float64)
    n = len(r_k)
    if n < 2:
        return {"ann_excess": None, "vol_scale": None, "n_days": int(n)}

    std_bh = float(np.std(r_bh, ddof=1))
    std_k = float(np.std(r_k, ddof=1))
    if math.isfinite(std_bh) and std_bh > 0.0 and math.isfinite(std_k):
        vol_scale: float | None = float(std_k / std_bh)
        excess = r_k - r_bh * vol_scale
    else:
        vol_scale = None
        excess = r_k - r_bh

    ann_excess = float(365.0 * float(np.mean(excess)))
    return {
        "ann_excess": ann_excess if math.isfinite(ann_excess) else None,
        "vol_scale": vol_scale,
        "n_days": int(n),
    }


def _precompute_sigmas(
    risk_cfg: dict,
    base_cfg: dict,
    prepared: dict[str, dict[str, Any]],
) -> dict[str, dict[str, pd.Series]]:
    symbols = list(base_cfg["market"]["symbols"])
    interval = str(base_cfg["market"].get("interval", "1d"))
    ppy = timeframe.periods_per_year(interval)
    hl = int(risk_cfg["half_life_bars"])
    overlays = list(risk_cfg["overlays"])

    sigmas: dict[str, dict[str, pd.Series]] = {}
    for ov in overlays:
        downside = ov == "DVT"
        sigmas[ov] = {
            sym: ewma_sigma(
                prepared[sym]["warmup_df"]["close"],
                hl,
                downside=downside,
                periods_per_year=ppy,
            )
            for sym in symbols
        }
    return sigmas


def evaluate(
    risk_cfg: dict,
    base_cfg: dict,
    split_name: str,
    seed: int = 42,
    *,
    n_boot: int | None = None,
    mean_block: float = DEFAULT_MEAN_BLOCK,
    loaded_data: dict[str, Any] | None = None,
    risk_config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate all pre-registered signals and risk overlays on ``train`` or ``validation``."""
    _check_public_split(split_name)
    cfg_norm = _validate_risk_cfg_dict(risk_cfg, require_targets=True, base_cfg=base_cfg)
    n_boot_eff = DEFAULT_N_BOOT if n_boot is None else int(n_boot)

    loaded = _load_all_symbols(base_cfg, loaded_data)
    prepared = _prepare_split_data(base_cfg, split_name, loaded)
    precomputed_sigmas = _precompute_sigmas(cfg_norm, base_cfg, prepared)

    symbols = list(base_cfg["market"]["symbols"])
    interval = str(base_cfg["market"].get("interval", "1d"))
    band = float(cfg_norm["band"])
    overlays = list(cfg_norm["overlays"])
    signals = list(cfg_norm["signals"])
    criteria_cfg = dict(cfg_norm["criteria"])
    pos_mult = float(criteria_cfg["cost_mult_positive"])
    pos_mult_key = _cost_mult_key(pos_mult)

    cost_mults = sorted({1.0, 2.0, 3.0, pos_mult})

    # Buy & hold reference on the same split.
    bh_entry = {"id": "bh", "strategy": "buy_hold", "params": {}}
    bh_weights = _compute_split_weights_for_signal(
        cfg_norm, base_cfg, prepared, bh_entry, overlay=None
    )
    bh_res = _run_from_split_weights(base_cfg, prepared, bh_weights, band=0.0, cost_mult=1.0)
    bh_rm = risk_metrics(
        bh_res["portfolio_equity"],
        seed=seed,
        n_boot=n_boot_eff,
        mean_block=mean_block,
    )
    buy_hold_ref = {
        "total_return": bh_rm["total_return"],
        "sharpe": bh_rm["sharpe"],
        "max_drawdown": bh_rm["max_drawdown"],
        "risk_metrics": bh_rm,
    }

    configs_out: list[dict[str, Any]] = []
    criteria_out: list[dict[str, Any]] = []

    for sig_entry in signals:
        sig_id = str(sig_entry["id"])
        strategy = str(sig_entry["strategy"])
        params = dict(sig_entry.get("params") or {})
        strategy_fn = STRATEGIES[strategy]

        # Compute base 0/1 signal once per symbol.
        base_signals_full = {
            sym: strategy_fn(prepared[sym]["warmup_df"], **params) for sym in symbols
        }

        variant_map: dict[str | None, dict[str, Any]] = {}
        variants: list[str | None] = [None] + overlays

        for ov in variants:
            config_id = sig_id if ov is None else f"{sig_id}_{ov}"
            w_band = 0.0 if ov is None else band
            split_w = _compute_split_weights_for_signal(
                cfg_norm,
                base_cfg,
                prepared,
                sig_entry,
                ov,
                precomputed_signals=base_signals_full,
                precomputed_sigmas=precomputed_sigmas,
            )

            cost_runs: dict[str, dict[str, Any]] = {}
            res_1x: dict[str, Any] | None = None
            res_2x: dict[str, Any] | None = None

            for m in cost_mults:
                m_key = _cost_mult_key(m)
                run_res = _run_from_split_weights(
                    base_cfg, prepared, split_w, band=w_band, cost_mult=m
                )
                dr_m = validation.daily_returns(run_res["portfolio_equity"]).to_numpy(
                    dtype=np.float64
                )
                dr_m = dr_m[np.isfinite(dr_m)]
                cost_runs[m_key] = {
                    "cost_mult": float(m),
                    "total_return": run_res["portfolio_metrics"].get("total_return"),
                    "sharpe_daily": _daily_sharpe_from_returns(dr_m),
                    "total_costs_pct": run_res["total_costs_pct"],
                    "total_costs_usdt": run_res["total_costs_usdt"],
                }
                if m == 1.0:
                    res_1x = run_res
                if m == 2.0:
                    res_2x = run_res

            assert res_1x is not None and res_2x is not None
            rm_1x = risk_metrics(
                res_1x["portfolio_equity"],
                seed=seed,
                n_boot=n_boot_eff,
                mean_block=mean_block,
            )
            vs_bh = _vol_matched_excess_annualised(
                res_1x["portfolio_equity"],
                bh_res["portfolio_equity"],
            )
            ks_2x = kill_switch_table(
                validation.daily_returns(res_2x["portfolio_equity"]),
                seed=seed,
                n_boot=n_boot_eff,
                mean_block=mean_block,
            )

            entry_summary = {
                "config_id": config_id,
                "signal_id": sig_id,
                "strategy": strategy,
                "params": params,
                "overlay": ov,
                "risk_metrics": rm_1x,
                "portfolio_metrics_1x": res_1x["portfolio_metrics"],
                "avg_weight": res_1x["avg_weight"],
                "exposure": res_1x["portfolio_metrics"].get("exposure"),
                "turnover_per_year": res_1x["turnover_per_year"],
                "total_costs_pct": res_1x["total_costs_pct"],
                "total_costs_usdt": res_1x["total_costs_usdt"],
                "num_trades": res_1x["portfolio_metrics"].get("num_trades"),
                "num_rebalances": res_1x["num_rebalances"],
                "vs_buy_hold_vol_matched": vs_bh,
                "cost_sensitivity": cost_runs,
                "kill_switch_2x": ks_2x,
            }
            variant_map[ov] = entry_summary
            configs_out.append(entry_summary)

        base_entry = variant_map[None]
        base_rm = base_entry["risk_metrics"]
        base_mdd = base_rm["max_drawdown"]
        base_mdd_mag = abs(float(base_mdd)) if _is_finite_number(base_mdd) else None
        base_sharpe = base_rm["sharpe"]

        mdd_min = float(criteria_cfg["mdd_rel_reduction_min"])
        sharpe_max = float(criteria_cfg["sharpe_drop_max"])

        for ov in overlays:
            ov_entry = variant_map[ov]
            ov_rm = ov_entry["risk_metrics"]
            ov_mdd = ov_rm["max_drawdown"]
            ov_mdd_mag = abs(float(ov_mdd)) if _is_finite_number(ov_mdd) else None
            ov_sharpe = ov_rm["sharpe"]

            if (
                base_mdd_mag is not None
                and base_mdd_mag > 0.0
                and ov_mdd_mag is not None
            ):
                mdd_rel_reduction: float | None = float(1.0 - ov_mdd_mag / base_mdd_mag)
            else:
                mdd_rel_reduction = None

            if _is_finite_number(base_sharpe) and _is_finite_number(ov_sharpe):
                sharpe_drop: float | None = float(float(base_sharpe) - float(ov_sharpe))
            else:
                sharpe_drop = None

            ret_pos_raw = ov_entry["cost_sensitivity"][pos_mult_key]["total_return"]
            ret_2x = float(ret_pos_raw) if _is_finite_number(ret_pos_raw) else None

            pass_mdd = mdd_rel_reduction is not None and mdd_rel_reduction >= mdd_min
            pass_sharpe = sharpe_drop is not None and sharpe_drop <= sharpe_max
            pass_ret_2x = ret_2x is not None and ret_2x > 0.0
            pass_split = bool(pass_mdd and pass_sharpe and pass_ret_2x)

            criteria_out.append(
                {
                    "config_id": ov_entry["config_id"],
                    "signal_id": sig_id,
                    "overlay": ov,
                    "mdd_base": base_mdd,
                    "mdd_overlay": ov_mdd,
                    "mdd_rel_reduction": mdd_rel_reduction,
                    "sharpe_base": base_sharpe,
                    "sharpe_overlay": ov_sharpe,
                    "sharpe_drop": sharpe_drop,
                    "cost_mult_positive": pos_mult,
                    "ret_2x": ret_2x,
                    "pass_mdd": pass_mdd,
                    "pass_sharpe": pass_sharpe,
                    "pass_ret_2x": pass_ret_2x,
                    "pass_split": pass_split,
                }
            )

    risk_sha = (
        forward.registry_sha256(risk_config_path)
        if (risk_config_path is not None and Path(risk_config_path).exists())
        else None
    )
    now_utc = datetime.now(timezone.utc)
    n_part_b = len(signals) * len(overlays)

    return {
        "timestamp_utc": now_utc.isoformat(),
        "split": split_name,
        "base_config_path": str(cfg_norm["base_config"]),
        "risk_config_path": str(risk_config_path) if risk_config_path is not None else None,
        "risk_config_sha256": risk_sha,
        "base_config_sha256": report.config_sha256(base_cfg),
        "git_commit": report._git_commit(),
        "git_dirty": report._git_dirty(),
        "interval": interval,
        "half_life_bars": int(cfg_norm["half_life_bars"]),
        "band": band,
        "sigma_target": cfg_norm["sigma_target"],
        "criteria_thresholds": criteria_cfg,
        "n_partB": int(n_part_b),
        "seed": int(seed),
        "n_boot": int(n_boot_eff),
        "mean_block": float(mean_block),
        "buy_hold": buy_hold_ref,
        "configs": configs_out,
        "criteria": criteria_out,
        "data_manifest": bh_res["data_manifest"],
    }


def kill_switch_report(
    risk_cfg: dict,
    base_cfg: dict,
    cost_mult: float = 2.0,
    seed: int = 42,
    *,
    n_boot: int | None = None,
    mean_block: float = DEFAULT_MEAN_BLOCK,
    loaded_data: dict[str, Any] | None = None,
    risk_config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run SPEC 19 Part A kill-switch calibration on pooled Train + Validation (``trainval``).

    Holdout is never accessed. Evaluates every base signal and overlay at ``cost_mult``
    (default 2x costs per SPEC 19.3).
    """
    cfg_norm = _validate_risk_cfg_dict(risk_cfg, require_targets=True, base_cfg=base_cfg)
    if not _is_finite_number(cost_mult) or float(cost_mult) < 0.0:
        raise ValueError(f"cost_mult must be finite and non-negative, got {cost_mult!r}")
    n_boot_eff = DEFAULT_N_BOOT if n_boot is None else int(n_boot)

    split_name = "trainval"
    loaded = _load_all_symbols(base_cfg, loaded_data)
    prepared = _prepare_split_data(base_cfg, split_name, loaded)
    precomputed_sigmas = _precompute_sigmas(cfg_norm, base_cfg, prepared)

    symbols = list(base_cfg["market"]["symbols"])
    interval = str(base_cfg["market"].get("interval", "1d"))
    band = float(cfg_norm["band"])
    overlays = list(cfg_norm["overlays"])
    signals = list(cfg_norm["signals"])

    entries_out: list[dict[str, Any]] = []
    data_manifest: dict[str, Any] | None = None

    for sig_entry in signals:
        sig_id = str(sig_entry["id"])
        strategy = str(sig_entry["strategy"])
        params = dict(sig_entry.get("params") or {})
        strategy_fn = STRATEGIES[strategy]
        base_signals_full = {
            sym: strategy_fn(prepared[sym]["warmup_df"], **params) for sym in symbols
        }

        variants: list[str | None] = [None] + overlays
        for ov in variants:
            config_id = sig_id if ov is None else f"{sig_id}_{ov}"
            w_band = 0.0 if ov is None else band
            split_w = _compute_split_weights_for_signal(
                cfg_norm,
                base_cfg,
                prepared,
                sig_entry,
                ov,
                precomputed_signals=base_signals_full,
                precomputed_sigmas=precomputed_sigmas,
            )
            run_res = _run_from_split_weights(
                base_cfg, prepared, split_w, band=w_band, cost_mult=float(cost_mult)
            )
            if data_manifest is None:
                data_manifest = run_res["data_manifest"]

            dr = validation.daily_returns(run_res["portfolio_equity"])
            r_arr = dr.to_numpy(dtype=np.float64)
            r_arr = r_arr[np.isfinite(r_arr)]
            ks = kill_switch_table(
                r_arr,
                seed=seed,
                n_boot=n_boot_eff,
                mean_block=mean_block,
            )
            realised_mdd = _max_drawdown_from_returns(r_arr) if len(r_arr) > 0 else None

            entries_out.append(
                {
                    "config_id": config_id,
                    "signal_id": sig_id,
                    "strategy": strategy,
                    "params": params,
                    "overlay": ov,
                    "total_return": run_res["portfolio_metrics"].get("total_return"),
                    "realised_mdd": realised_mdd,
                    "kill_switch": ks,
                }
            )

    risk_sha = (
        forward.registry_sha256(risk_config_path)
        if (risk_config_path is not None and Path(risk_config_path).exists())
        else None
    )
    now_utc = datetime.now(timezone.utc)

    return {
        "timestamp_utc": now_utc.isoformat(),
        "split": split_name,
        "cost_mult": float(cost_mult),
        "base_config_path": str(cfg_norm["base_config"]),
        "risk_config_path": str(risk_config_path) if risk_config_path is not None else None,
        "risk_config_sha256": risk_sha,
        "base_config_sha256": report.config_sha256(base_cfg),
        "git_commit": report._git_commit(),
        "git_dirty": report._git_dirty(),
        "interval": interval,
        "half_life_bars": int(cfg_norm["half_life_bars"]),
        "band": band,
        "n_partB": int(len(signals) * len(overlays)),
        "seed": int(seed),
        "n_boot": int(n_boot_eff),
        "mean_block": float(mean_block),
        "entries": entries_out,
        "data_manifest": data_manifest or {},
    }


def render_markdown(result: dict[str, Any]) -> str:
    """Render SPEC 19 Part B evaluation results as Markdown."""
    split_name = result.get("split", "unknown")
    n_part_b = result.get("n_partB")
    if n_part_b is None:
        configs = result.get("configs") or []
        n_part_b = sum(1 for c in configs if c.get("overlay") is not None)

    risk_sha = result.get("risk_config_sha256") or "N/A"
    git_commit = result.get("git_commit") or "unknown"
    git_dirty = result.get("git_dirty")
    dirty_str = "unknown" if git_dirty is None else ("true" if git_dirty else "false")

    crit_th = result.get("criteria_thresholds") or {}
    mdd_min_str = _fmt_pct(crit_th.get("mdd_rel_reduction_min"))
    sharpe_max_str = _fmt_num(crit_th.get("sharpe_drop_max"))
    pos_mult = crit_th.get("cost_mult_positive", 2)
    pos_mult_key = _cost_mult_key(float(pos_mult))

    bh = result.get("buy_hold") or {}

    lines: list[str] = [
        f"# Risk Overlay Evaluation — `{split_name}` (SPEC 19 Part B)",
        "",
        "> Diagnostics on already-seen data (SPEC 8.1.1), not evidence; holdout never run.",
        "> A single-split PASS is not approval: SPEC 19.4 requires PASS on both `train` and `validation`.",
        "",
        f"- **Timestamp (UTC):** {result.get('timestamp_utc', 'N/A')}",
        f"- **Split:** `{split_name}`",
        f"- **Base config:** `{result.get('base_config_path', 'N/A')}`",
        f"- **Risk config:** `{result.get('risk_config_path') or 'N/A'}`",
        f"- **Risk config SHA-256 (LF-normalised):** `{risk_sha}`",
        f"- **Git commit:** `{git_commit}` (dirty: `{dirty_str}`)",
        f"- **Trial count for DSR:** `N_partB = {int(n_part_b)}` overlays (pre-registered)",
        f"- **Overlay settings:** `half_life_bars = {result.get('half_life_bars')}`, `band = {result.get('band')}`",
        f"- **Bootstrap:** `seed = {result.get('seed')}`, `n_boot = {result.get('n_boot')}`, `mean_block = {result.get('mean_block')}`",
        f"- **Buy & hold reference (`{split_name}`, 1x costs):** Total Return {_fmt_pct(bh.get('total_return'))}, Daily Sharpe {_fmt_num(bh.get('sharpe'))}, Daily Max DD {_fmt_pct(bh.get('max_drawdown'))}",
        "",
        "**Methodology & Sign Convention:**",
        "- Criteria use `risk_metrics` values: daily Sharpe (`sqrt(365)`) and max drawdown of the daily-close portfolio equity (as in SPEC 19.2).",
        "- Drawdowns (`Max DD`, `Boot 1y MDD`, `Warn`, `Stop New`, `q99`), `Worst 30d`, and `CVaR 5%` are **negative** numbers. `Daily Loss Limit` (99.5%) and Bailey-Lopez de Prado `MaxQL95` (report-only) are **positive** loss magnitudes; `TuW95` is in years (report-only).",
        "",
        "## Per-Config Metrics (1x Costs, with 2x/3x Return Sensitivity)",
        "",
        "| Config | Overlay | Ret (1x) | Ret (2x) | Ret (3x) | Sharpe (daily) | Excess vs Vol-Matched B&H (ann.) | Max DD (daily) | Worst 30d | CVaR 5% | Boot 1y MDD (med / q95 / q99) | Avg Weight | Exposure | Turnover/Yr | Costs (% Init) | Rebalances |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|",
    ]

    for cfg_item in result.get("configs") or []:
        rm = cfg_item.get("risk_metrics") or {}
        bm = rm.get("boot_mdd_1y") or {}
        cs = cfg_item.get("cost_sensitivity") or {}
        vs_bh = cfg_item.get("vs_buy_hold_vol_matched") or {}
        ov_label = cfg_item.get("overlay") or "base"
        boot_str = (
            f"{_fmt_pct(bm.get('median'))} / {_fmt_pct(bm.get('q95'))} / {_fmt_pct(bm.get('q99'))}"
        )
        lines.append(
            "| {cid} | {ov} | {r1} | {r2} | {r3} | {shp} | {exc} | {mdd} | {w30} | {cvar} | {boot} | {aw} | {exp} | {to} | {cp} | {reb} |".format(
                cid=cfg_item.get("config_id", ""),
                ov=ov_label,
                r1=_fmt_pct((cs.get("1x") or {}).get("total_return")),
                r2=_fmt_pct((cs.get("2x") or {}).get("total_return")),
                r3=_fmt_pct((cs.get("3x") or {}).get("total_return")),
                shp=_fmt_num(rm.get("sharpe")),
                exc=_fmt_pct(vs_bh.get("ann_excess")),
                mdd=_fmt_pct(rm.get("max_drawdown")),
                w30=_fmt_pct(rm.get("worst_30d")),
                cvar=_fmt_pct(rm.get("cvar_5")),
                boot=boot_str,
                aw=_fmt_pct(cfg_item.get("avg_weight")),
                exp=_fmt_pct(cfg_item.get("exposure")),
                to=_fmt_num(cfg_item.get("turnover_per_year")),
                cp=_fmt_pct(cfg_item.get("total_costs_pct")),
                reb=_fmt_int(cfg_item.get("num_rebalances")),
            )
        )

    lines.extend(
        [
            "",
            f"## Overlay Criteria vs Base (`{split_name}`)",
            "",
            f"Thresholds: relative MDD reduction >= {mdd_min_str}, daily Sharpe drop <= {sharpe_max_str}, net return at {pos_mult_key} costs > 0.",
            "Remember: single-split `PASS` is diagnostic only and is not approval; SPEC 19.4 requires `PASS` on both `train` and `validation`.",
            "",
            f"| Signal | Overlay | Base MDD | Overlay MDD | MDD Rel Reduction | Base Sharpe | Overlay Sharpe | Sharpe Drop | Ret ({pos_mult_key}) | Split Status |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
    )

    for cr in result.get("criteria") or []:
        verdict = "PASS" if cr.get("pass_split") else "FAIL"
        lines.append(
            "| {sig} | {ov} | {mb} | {mo} | {mr} | {sb} | {so} | {sd} | {r2} | **{v}** |".format(
                sig=cr.get("signal_id", ""),
                ov=cr.get("overlay", ""),
                mb=_fmt_pct(cr.get("mdd_base")),
                mo=_fmt_pct(cr.get("mdd_overlay")),
                mr=_fmt_pct(cr.get("mdd_rel_reduction")),
                sb=_fmt_num(cr.get("sharpe_base")),
                so=_fmt_num(cr.get("sharpe_overlay")),
                sd=_fmt_num(cr.get("sharpe_drop")),
                r2=_fmt_pct(cr.get("ret_2x")),
                v=verdict,
            )
        )

    lines.extend(
        [
            "",
            f"## Kill-Switch Table (`{split_name}`, 2x Costs)",
            "",
            "| Config | Days | Warn (Median 1y MDD) | Stop New (q95 1y MDD) | q99 1y MDD | Daily Loss Limit (99.5%) | BL MaxQL95 (raw / half) | BL TuW95 yrs (raw / half) |",
            "|---|---:|---:|---:|---:|---:|---|---|",
        ]
    )

    for cfg_item in result.get("configs") or []:
        ks = cfg_item.get("kill_switch_2x") or {}
        bl = ks.get("bailey_lopez_de_prado") or {}
        bl_raw = bl.get("raw_mean") or {}
        bl_half = bl.get("half_mean") or {}
        max_ql_str = f"{_fmt_pct(bl_raw.get('max_ql_95'))} / {_fmt_pct(bl_half.get('max_ql_95'))}"
        tuw_str = (
            f"{_fmt_num(bl_raw.get('tuw_95_years'))} / {_fmt_num(bl_half.get('tuw_95_years'))}"
        )
        lines.append(
            "| {cid} | {days} | {warn} | {stop} | {q99} | {dll} | {ql} | {tuw} |".format(
                cid=cfg_item.get("config_id", ""),
                days=_fmt_int(ks.get("days")),
                warn=_fmt_pct(ks.get("warn")),
                stop=_fmt_pct(ks.get("stop_new")),
                q99=_fmt_pct(ks.get("q99")),
                dll=_fmt_pct(ks.get("daily_loss_limit")),
                ql=max_ql_str,
                tuw=tuw_str,
            )
        )

    lines.append("")
    return "\n".join(lines)


def render_kill_switch_markdown(result: dict[str, Any]) -> str:
    """Render SPEC 19 Part A pooled Train + Validation kill-switch calibration report."""
    risk_sha = result.get("risk_config_sha256") or "N/A"
    git_commit = result.get("git_commit") or "unknown"
    git_dirty = result.get("git_dirty")
    dirty_str = "unknown" if git_dirty is None else ("true" if git_dirty else "false")
    cost_mult_key = _cost_mult_key(float(result.get("cost_mult", 2.0)))

    lines: list[str] = [
        "# Kill-Switch Calibration — Pooled `trainval` (SPEC 19 Part A)",
        "",
        "> Calibrated on pooled Train + Validation (`trainval`); holdout never run.",
        "",
        f"- **Timestamp (UTC):** {result.get('timestamp_utc', 'N/A')}",
        f"- **Split:** `{result.get('split', 'trainval')}` (Train + Validation pooled)",
        f"- **Cost multiplier:** `{cost_mult_key}`",
        f"- **Base config:** `{result.get('base_config_path', 'N/A')}`",
        f"- **Risk config:** `{result.get('risk_config_path') or 'N/A'}`",
        f"- **Risk config SHA-256 (LF-normalised):** `{risk_sha}`",
        f"- **Git commit:** `{git_commit}` (dirty: `{dirty_str}`)",
        f"- **Bootstrap:** `seed = {result.get('seed')}`, `n_boot = {result.get('n_boot')}`, `mean_block = {result.get('mean_block')}`",
        "",
        "**Sign Convention:** Drawdowns (`Realised MDD`, `Warn`, `Stop New`, `q99`) are **negative** numbers. "
        "`Daily Loss Limit` (99.5% over all days) and Bailey-Lopez de Prado `MaxQL95` (report-only) are **positive** loss magnitudes; "
        "`TuW95` is in years (report-only, not used as a trigger).",
        "",
        "| Config | Days | Realised MDD | Warn (Median 1y MDD) | Stop New (q95 1y MDD) | q99 1y MDD | Daily Loss Limit (99.5%) | BL MaxQL95 (raw / half) | BL TuW95 yrs (raw / half) |",
        "|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]

    for entry in result.get("entries") or []:
        ks = entry.get("kill_switch") or {}
        bl = ks.get("bailey_lopez_de_prado") or {}
        bl_raw = bl.get("raw_mean") or {}
        bl_half = bl.get("half_mean") or {}
        max_ql_str = f"{_fmt_pct(bl_raw.get('max_ql_95'))} / {_fmt_pct(bl_half.get('max_ql_95'))}"
        tuw_str = (
            f"{_fmt_num(bl_raw.get('tuw_95_years'))} / {_fmt_num(bl_half.get('tuw_95_years'))}"
        )
        lines.append(
            "| {cid} | {days} | {rmdd} | {warn} | {stop} | {q99} | {dll} | {ql} | {tuw} |".format(
                cid=entry.get("config_id", ""),
                days=_fmt_int(ks.get("days")),
                rmdd=_fmt_pct(entry.get("realised_mdd")),
                warn=_fmt_pct(ks.get("warn")),
                stop=_fmt_pct(ks.get("stop_new")),
                q99=_fmt_pct(ks.get("q99")),
                dll=_fmt_pct(ks.get("daily_loss_limit")),
                ql=max_ql_str,
                tuw=tuw_str,
            )
        )

    lines.append("")
    return "\n".join(lines)
