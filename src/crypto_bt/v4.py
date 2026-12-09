"""SPEC section 21 (v4): 15m volatility measurement, execution latency diagnostics, and Donchian ensemble E0/E1."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from crypto_bt import cli, data, forward, report, risk, timeframe, validation
from crypto_bt.strategies import STRATEGIES, donchian, expand_grid

DEFAULT_V4_CONFIG = "configs/v4.yaml"
ALLOWED_CONFIGS = ("E0", "E1")
ALLOWED_LATENCIES = ("L0", "L15", "L30")
PUBLIC_SPLITS = ("train", "validation")
HOLDOUT_INTERVAL_KEY = "1h+15m"
BREAK_EVEN_N_ITER = 30
PERIODS_PER_YEAR_15M = 4.0 * 24.0 * 365.0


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
            f"v4 evaluation only allows splits {list(PUBLIC_SPLITS)} "
            f"(holdout/test/trainval never allowed), got {split_name!r}"
        )


def _cost_mult_key(mult: float) -> str:
    m = float(mult)
    return f"{int(m)}x" if m.is_integer() else f"{m:g}x"


def _fmt_pct(val: float | None) -> str:
    if not _is_finite_number(val):
        return "N/A"
    return f"{float(val) * 100.0:.2f}%"


def _fmt_bps(val: float | None) -> str:
    if not _is_finite_number(val):
        return "N/A"
    return f"{float(val) * 10000.0:.2f} bps"


def _fmt_num(val: float | None, decimals: int = 2) -> str:
    if not _is_finite_number(val):
        return "N/A"
    return f"{float(val):.{decimals}f}"


def _fmt_int(val: int | None) -> str:
    if val is None or isinstance(val, bool):
        return "N/A"
    return str(int(val))


def _fmt_bool(val: bool | None) -> str:
    if val is None:
        return "N/A"
    return "PASS" if val else "FAIL"


def _align_index_tz(idx: pd.Index, target_index: pd.Index) -> pd.Index:
    if isinstance(target_index, pd.DatetimeIndex) and isinstance(idx, pd.DatetimeIndex):
        if target_index.tz is not None and idx.tz is None:
            return idx.tz_localize(target_index.tz)
        if target_index.tz is None and idx.tz is not None:
            return idx.tz_localize(None)
        if target_index.tz is not None and idx.tz is not None:
            return idx.tz_convert(target_index.tz)
    return idx


def _validate_v4_cfg_dict(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("v4 config must be a YAML mapping")

    base_config_raw = raw.get("base_config")
    if not isinstance(base_config_raw, str) or not base_config_raw.strip():
        raise ValueError("v4 config 'base_config' must be a non-empty string")

    # ensemble
    ens_raw = raw.get("ensemble")
    if not isinstance(ens_raw, dict):
        raise ValueError("v4 config 'ensemble' must be a mapping")
    windows_raw = ens_raw.get("windows_days")
    if not isinstance(windows_raw, list) or not windows_raw:
        raise ValueError("v4 config 'ensemble.windows_days' must be a non-empty list")
    windows_days: list[int] = []
    for idx, w in enumerate(windows_raw):
        w_int = _check_positive_int(w, f"ensemble.windows_days[{idx}]")
        if windows_days and w_int <= windows_days[-1]:
            raise ValueError(
                f"ensemble.windows_days must be strictly increasing, got {windows_raw!r}"
            )
        windows_days.append(w_int)

    exit_ratio_raw = ens_raw.get("exit_ratio")
    if (
        not _is_finite_number(exit_ratio_raw)
        or float(exit_ratio_raw) <= 0.0
        or float(exit_ratio_raw) >= 1.0
    ):
        raise ValueError(
            f"ensemble.exit_ratio must be finite and in (0, 1), got {exit_ratio_raw!r}"
        )
    exit_ratio = float(exit_ratio_raw)

    for d in windows_days:
        n_entry = 24 * d
        n_exit = int(24 * d * exit_ratio)
        if not (0 < n_exit < n_entry):
            raise ValueError(
                f"Invalid Donchian window for {d} days with exit_ratio={exit_ratio}: "
                f"n_entry={n_entry}, n_exit={n_exit} (require 0 < n_exit < n_entry)"
            )

    # band
    band_raw = raw.get("band")
    if not _is_finite_number(band_raw) or float(band_raw) < 0.0 or float(band_raw) >= 1.0:
        raise ValueError(f"v4 config 'band' must be finite and in [0, 1), got {band_raw!r}")
    band_val = float(band_raw)

    # sigma
    sig_raw = raw.get("sigma")
    if not isinstance(sig_raw, dict):
        raise ValueError("v4 config 'sigma' must be a mapping")
    sig_interval = sig_raw.get("interval")
    if not isinstance(sig_interval, str) or sig_interval.strip() != "15m":
        raise ValueError(f"sigma.interval must be '15m', got {sig_interval!r}")
    hl_bars = _check_positive_int(sig_raw.get("half_life_bars"), "sigma.half_life_bars")
    star_window_days = _check_positive_int(
        sig_raw.get("star_window_days"), "sigma.star_window_days"
    )
    star_min_valid_days = _check_positive_int(
        sig_raw.get("star_min_valid_days"), "sigma.star_min_valid_days"
    )
    if star_min_valid_days > star_window_days:
        raise ValueError(
            f"sigma.star_min_valid_days ({star_min_valid_days}) must be <= "
            f"sigma.star_window_days ({star_window_days})"
        )

    # configs
    configs_raw = raw.get("configs")
    if not isinstance(configs_raw, list) or not configs_raw:
        raise ValueError("v4 config 'configs' must be a non-empty list")
    configs: list[str] = []
    seen_cfgs: set[str] = set()
    for c in configs_raw:
        if not isinstance(c, str) or c not in ALLOWED_CONFIGS:
            raise ValueError(
                f"Unknown v4 config {c!r}; allowed configs are {list(ALLOWED_CONFIGS)}"
            )
        if c in seen_cfgs:
            raise ValueError(f"Duplicate v4 config {c!r}")
        seen_cfgs.add(c)
        configs.append(c)
    if "E1" in seen_cfgs and "E0" not in seen_cfgs:
        raise ValueError("v4 config 'E0' must be present whenever 'E1' is present")

    # latency
    latency_raw = raw.get("latency")
    if not isinstance(latency_raw, list) or not latency_raw:
        raise ValueError("v4 config 'latency' must be a non-empty list")
    latency: list[str] = []
    seen_lat: set[str] = set()
    for lat in latency_raw:
        if not isinstance(lat, str) or lat not in ALLOWED_LATENCIES:
            raise ValueError(
                f"Unknown latency {lat!r}; allowed latencies are {list(ALLOWED_LATENCIES)}"
            )
        if lat in seen_lat:
            raise ValueError(f"Duplicate latency {lat!r}")
        seen_lat.add(lat)
        latency.append(lat)
    if "L0" not in seen_lat or "L15" not in seen_lat:
        raise ValueError("v4 config 'latency' must include both 'L0' and 'L15'")

    # baselines (list of {id, strategy, params}, like configs/risk_overlays.yaml)
    baselines_raw = raw.get("baselines")
    if not isinstance(baselines_raw, list) or not baselines_raw:
        raise ValueError("v4 config 'baselines' must be a non-empty list")
    empty_df = pd.DataFrame(
        {
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
        }
    )
    seen_bids: set[str] = set()
    validated_baselines: list[dict[str, Any]] = []
    for idx, entry in enumerate(baselines_raw):
        if not isinstance(entry, dict):
            raise ValueError(f"v4 config baseline #{idx} must be a mapping")
        bid = entry.get("id")
        if not isinstance(bid, str) or not bid.strip():
            raise ValueError(f"v4 config baseline #{idx} must have a non-empty string 'id'")
        if bid in seen_bids or bid in ALLOWED_CONFIGS or bid == "buy_hold":
            raise ValueError(f"Duplicate or reserved baseline id {bid!r}")
        seen_bids.add(bid)

        strategy = entry.get("strategy")
        if not isinstance(strategy, str) or strategy not in STRATEGIES:
            raise ValueError(f"Unknown strategy {strategy!r} for baseline {bid!r}")

        raw_params = entry.get("params", {})
        if raw_params is None:
            raw_params = {}
        if not isinstance(raw_params, dict):
            raise ValueError(f"Baseline {bid!r} params must be a mapping")
        params = dict(raw_params)

        if strategy == "buy_hold" and params:
            raise ValueError(f"buy_hold baseline {bid!r} takes no parameters, got {params!r}")

        grid_spec = {k: [v] for k, v in params.items()}
        try:
            accepted = expand_grid(strategy, grid_spec)
        except TypeError as exc:
            raise ValueError(
                f"Invalid parameter signature for baseline {bid!r} ({strategy}): {exc}"
            ) from exc
        if not accepted:
            raise ValueError(
                f"Parameters rejected as invalid for baseline {bid!r} ({strategy}): {params!r}"
            )
        if not params and strategy != "buy_hold":
            try:
                STRATEGIES[strategy](empty_df, **params)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Missing required parameters for baseline {bid!r} ({strategy}): {exc}"
                ) from exc

        validated_baselines.append({"id": bid, "strategy": strategy, "params": params})

    # criteria
    criteria_raw = raw.get("criteria")
    if not isinstance(criteria_raw, dict):
        raise ValueError("v4 config 'criteria' must be a mapping")
    max_tpy_raw = criteria_raw.get("max_trades_per_coin_year")
    if not _is_finite_number(max_tpy_raw) or float(max_tpy_raw) <= 0.0:
        raise ValueError(
            f"criteria.max_trades_per_coin_year must be finite and positive, got {max_tpy_raw!r}"
        )
    e1_raw = criteria_raw.get("e1_vs_e0")
    if not isinstance(e1_raw, dict):
        raise ValueError("criteria.e1_vs_e0 must be a mapping")
    mdd_min_raw = e1_raw.get("mdd_rel_reduction_min")
    if not _is_finite_number(mdd_min_raw) or float(mdd_min_raw) < 0.0 or float(mdd_min_raw) > 1.0:
        raise ValueError(
            f"criteria.e1_vs_e0.mdd_rel_reduction_min must be finite and in [0, 1], got {mdd_min_raw!r}"
        )
    sharpe_drop_raw = e1_raw.get("sharpe_drop_max")
    if not _is_finite_number(sharpe_drop_raw) or float(sharpe_drop_raw) < 0.0:
        raise ValueError(
            f"criteria.e1_vs_e0.sharpe_drop_max must be finite and non-negative, got {sharpe_drop_raw!r}"
        )
    cost_mult_raw = e1_raw.get("cost_mult_positive")
    if not _is_finite_number(cost_mult_raw) or float(cost_mult_raw) <= 0.0:
        raise ValueError(
            f"criteria.e1_vs_e0.cost_mult_positive must be finite and positive, got {cost_mult_raw!r}"
        )
    criteria = {
        "max_trades_per_coin_year": float(max_tpy_raw),
        "e1_vs_e0": {
            "mdd_rel_reduction_min": float(mdd_min_raw),
            "sharpe_drop_max": float(sharpe_drop_raw),
            "cost_mult_positive": float(cost_mult_raw),
        },
    }

    # n_trials
    nt_raw = raw.get("n_trials")
    if not isinstance(nt_raw, dict):
        raise ValueError("v4 config 'n_trials' must be a mapping")
    nt_v4 = _check_positive_int(nt_raw.get("v4"), "n_trials.v4")
    nt_project = _check_positive_int(nt_raw.get("project"), "n_trials.project")
    if nt_project < nt_v4:
        raise ValueError(
            f"n_trials.project ({nt_project}) must be >= n_trials.v4 ({nt_v4})"
        )

    out = dict(raw)
    out["base_config"] = base_config_raw
    out["ensemble"] = {"windows_days": windows_days, "exit_ratio": exit_ratio}
    out["band"] = band_val
    out["sigma"] = {
        "interval": "15m",
        "half_life_bars": hl_bars,
        "star_window_days": star_window_days,
        "star_min_valid_days": star_min_valid_days,
    }
    out["configs"] = configs
    out["latency"] = latency
    out["baselines"] = validated_baselines
    out["criteria"] = criteria
    out["n_trials"] = {"v4": nt_v4, "project": nt_project}
    return out


def load_v4_config(path: str | Path) -> dict[str, Any]:
    """Load and validate a SPEC 21 (v4) YAML config."""
    p = Path(path)
    with open(p, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict):
        raise ValueError(f"v4 config at {p} must be a YAML mapping")
    return _validate_v4_cfg_dict(raw)


def load_base_config(
    v4_cfg: dict[str, Any],
    v4_config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load the base YAML config referenced by a v4 config."""
    base_raw = v4_cfg.get("base_config")
    if not isinstance(base_raw, str) or not base_raw.strip():
        raise ValueError("v4 config missing non-empty 'base_config' path")
    p = risk.resolve_base_config_path(base_raw, risk_config_path=v4_config_path)
    return cli.load_config(p)


def ensemble_weight(
    df_1h: pd.DataFrame,
    windows_days: Sequence[int],
    exit_ratio: float = 0.5,
) -> pd.Series:
    """Compute equal-weight Donchian ensemble in {0, 1/K, ..., 1} on 1h bars.

    Each sub-signal ``k`` uses ``donchian.signals(df_1h, n_entry=24*d, n_exit=int(24*d*exit_ratio), band=0.0)``.
    Sub-signals with insufficient history remain flat (0).
    """
    if not windows_days:
        raise ValueError("windows_days must be non-empty")
    if not _is_finite_number(exit_ratio) or float(exit_ratio) <= 0.0 or float(exit_ratio) >= 1.0:
        raise ValueError(f"exit_ratio must be finite and in (0, 1), got {exit_ratio!r}")
    er = float(exit_ratio)

    windows: list[tuple[int, int]] = []
    for idx, d in enumerate(windows_days):
        d_int = _check_positive_int(d, f"windows_days[{idx}]")
        n_entry = 24 * d_int
        n_exit = int(24 * d_int * er)
        if not (0 < n_exit < n_entry):
            raise ValueError(
                f"Invalid Donchian window for {d_int} days (n_entry={n_entry}, n_exit={n_exit})"
            )
        windows.append((n_entry, n_exit))

    if df_1h.empty:
        return pd.Series(dtype="float64", index=df_1h.index, name="ensemble_weight")

    total = np.zeros(len(df_1h), dtype=np.int64)
    for n_entry, n_exit in windows:
        sig = donchian.signals(df_1h, n_entry=n_entry, n_exit=n_exit, band=0.0)
        total += sig.to_numpy(dtype=np.int64)

    weights = total.astype(np.float64) / float(len(windows))
    return pd.Series(weights, index=df_1h.index, dtype="float64", name="ensemble_weight")


def sigma_hat_15m(
    m15: pd.DataFrame,
    half_life_bars: int = 2880,
    periods_per_year: float = PERIODS_PER_YEAR_15M,
) -> pd.Series:
    """Causal annualised EWMA volatility of 15m simple returns excluding gap-filled bars.

    Returns touching a filled 15m bar (current or previous bar ``filled == True``)
    are masked to NaN and ignored by ``ewm(halflife=hl, adjust=False, ignore_na=True,
    min_periods=hl).mean()`` so weight decays only over real returns and the last
    valid value carries forward across gaps (SPEC 21.4). Emits no RuntimeWarning.
    """
    hl = _check_positive_int(half_life_bars, "half_life_bars")
    if not _is_finite_number(periods_per_year) or float(periods_per_year) <= 0.0:
        raise ValueError(
            f"periods_per_year must be finite and positive, got {periods_per_year!r}"
        )
    if m15.empty:
        return pd.Series(dtype="float64", index=m15.index, name="sigma_hat_15m")

    close = m15["close"].astype("float64")
    r = close.pct_change(fill_method=None)
    if "filled" in m15.columns:
        filled = m15["filled"].astype(bool)
        touch_filled = filled | filled.shift(1, fill_value=False)
        r = r.mask(touch_filled, np.nan)

    r2 = r.replace([np.inf, -np.inf], np.nan) ** 2
    s2 = r2.ewm(halflife=hl, adjust=False, ignore_na=True, min_periods=hl).mean()
    s2_safe = s2.clip(lower=0.0)
    out = np.sqrt(s2_safe) * math.sqrt(float(periods_per_year))
    out.name = "sigma_hat_15m"
    return out


def hourly_sigma(sig15: pd.Series, hourly_index: pd.DatetimeIndex) -> pd.Series:
    """Extract causal hourly volatility at the last 15m bar of each hour (``H + 45min``).

    Uses only 15m data up to the end of hour ``H``; missing ``H + 45min`` bars yield NaN.
    """
    if len(hourly_index) == 0:
        return pd.Series(dtype="float64", index=hourly_index, name="sigma_hat")
    if sig15.empty:
        return pd.Series(np.nan, index=hourly_index, dtype="float64", name="sigma_hat")

    target_ts = _align_index_tz(hourly_index + pd.Timedelta(minutes=45), sig15.index)
    vals = sig15.reindex(target_ts).to_numpy(dtype=np.float64)
    return pd.Series(vals, index=hourly_index, dtype="float64", name="sigma_hat")


def sigma_star(
    sig_h: pd.Series,
    window_days: int = 365,
    min_valid_days: int = 180,
) -> pd.Series:
    """Causal rolling median of hourly ``sigma_hat`` over the past ``window_days`` days.

    Requires at least ``min_valid_days * 24`` finite non-NaN hourly ``sigma_hat``
    observations within the trailing window; otherwise returns NaN (SPEC 21.4).
    """
    win_d = _check_positive_int(window_days, "window_days")
    min_d = _check_positive_int(min_valid_days, "min_valid_days")
    if min_d > win_d:
        raise ValueError(f"min_valid_days ({min_d}) must be <= window_days ({win_d})")

    if sig_h.empty:
        return pd.Series(dtype="float64", index=sig_h.index, name="sigma_star")

    s = sig_h.astype("float64").replace([np.inf, -np.inf], np.nan)
    out = s.rolling(window=win_d * 24, min_periods=min_d * 24).median()
    out.name = "sigma_star"
    return out


def adaptive_overlay_weights(
    e_weight: pd.Series,
    sig_hat: pd.Series,
    sig_star: pd.Series,
) -> pd.Series:
    """Scale ensemble weights by ``min(1, sigma_star / sigma_hat)`` with no leverage.

    Where either ``sigma_hat`` or ``sigma_star`` is NaN, non-finite, or ``<= 0``,
    the scaling factor is ``1.0`` (overlay inactive during warm-up). Masks before
    dividing so no ``RuntimeWarning`` is emitted.
    """
    e_s = e_weight.astype("float64")
    e_arr = e_s.to_numpy(dtype=np.float64)
    if len(e_arr) > 0:
        if not np.all(np.isfinite(e_arr)):
            raise ValueError("ensemble weight must not contain NaN or Inf")
        if np.any((e_arr < 0.0) | (e_arr > 1.0)):
            raise ValueError("ensemble weight must be in [0, 1]")

    sh = (
        sig_hat.astype("float64")
        if sig_hat.index.equals(e_s.index)
        else sig_hat.reindex(e_s.index).astype("float64")
    )
    ss = (
        sig_star.astype("float64")
        if sig_star.index.equals(e_s.index)
        else sig_star.reindex(e_s.index).astype("float64")
    )
    sh_arr = sh.to_numpy(dtype=np.float64)
    ss_arr = ss.to_numpy(dtype=np.float64)

    valid = np.isfinite(sh_arr) & (sh_arr > 0.0) & np.isfinite(ss_arr) & (ss_arr > 0.0)
    factor = np.ones(len(e_arr), dtype=np.float64)
    factor[valid] = np.minimum(1.0, ss_arr[valid] / sh_arr[valid])
    weights = np.clip(e_arr * factor, 0.0, 1.0)
    return pd.Series(weights, index=e_s.index, dtype="float64", name="weight")


def exec_open(
    m15: pd.DataFrame | None,
    df_1h: pd.DataFrame,
    latency: str,
) -> pd.Series:
    """Build hourly execution open prices for ``L0``, ``L15``, or ``L30`` (SPEC 21.2, 21.5).

    Unfillable bars are encoded as ``0.0`` (keeping ``w_target`` unmodified):
      - Any bar where the 1h candle has ``filled == True`` is unfillable (all latencies).
      - ``L0`` uses the 1h ``open`` on real 1h bars.
      - ``L15`` uses the ``open`` of the first non-filled 15m bar in ``{H+15m, H+30m, H+45m}``.
      - ``L30`` uses the ``open`` of the first non-filled 15m bar in ``{H+30m, H+45m}``.
      - If no non-filled 15m bar exists at or after the latency offset within hour ``H``,
        ``exec_open[H] = 0.0``.

    IMPORTANT: Encoding unfillable bars as ``0.0`` relies on ``engine_frac.run_weights``'s
    ``if equity_open > 0.0 and p > 0.0:`` guard: when ``p <= 0.0``, ``engine_frac`` skips
    every buy, sell, and rebalance on that bar while still marking equity at ``close[t]``.
    Pending entries, exits, and rebalances then execute at the next fillable bar with the
    latest target weight (for ``L15``/``L30`` at ``H'+15m`` / ``H'+30m`` of the next real hour).
    """
    if latency not in ALLOWED_LATENCIES:
        raise ValueError(
            f"Unknown latency {latency!r}; expected one of {list(ALLOWED_LATENCIES)}"
        )

    idx_1h = df_1h.index
    n = len(idx_1h)
    if n == 0:
        return pd.Series(dtype="float64", index=idx_1h, name=f"exec_open_{latency}")

    h1_filled = (
        df_1h["filled"].to_numpy(dtype=bool)
        if "filled" in df_1h.columns
        else np.zeros(n, dtype=bool)
    )

    if latency == "L0":
        open_1h = df_1h["open"].to_numpy(dtype=np.float64)
        out = np.where(h1_filled, 0.0, open_1h)
        return pd.Series(out, index=idx_1h, dtype="float64", name="exec_open_L0")

    offsets_min = (15, 30, 45) if latency == "L15" else (30, 45)
    out = np.zeros(n, dtype=np.float64)
    if m15 is not None and not m15.empty:
        if "filled" in m15.columns:
            valid_15m_open = m15["open"].astype("float64").where(~m15["filled"].astype(bool), np.nan)
        else:
            valid_15m_open = m15["open"].astype("float64")

        base_idx = _align_index_tz(idx_1h, valid_15m_open.index)
        chosen = np.full(n, np.nan, dtype=np.float64)
        for mins in offsets_min:
            cand = valid_15m_open.reindex(base_idx + pd.Timedelta(minutes=mins)).to_numpy(
                dtype=np.float64
            )
            take = np.isnan(chosen) & np.isfinite(cand) & (cand > 0.0)
            chosen[take] = cand[take]

        fillable = (~h1_filled) & np.isfinite(chosen) & (chosen > 0.0)
        out[fillable] = chosen[fillable]

    return pd.Series(out, index=idx_1h, dtype="float64", name=f"exec_open_{latency}")


def _annotate_trade_causes(
    run_res: dict[str, Any],
    split_weights: dict[str, pd.Series],
    band: float,
) -> None:
    """Add per-trade 'cause' ('target' vs 'drift') to symbol_trades and portfolio_trades.

    Rule:
      - ``buy`` and ``sell`` -> ``"target"``.
      - ``rebalance`` -> ``"target"`` if ``abs(w_target[i-1] - target_at_previous_trade) > band``
        (or if no previous trade exists for that coin), else ``"drift"``
        (where ``i`` is the trade bar index and ``i - 1`` is the decision bar).
    """
    band_f = float(band)
    cause_by_sym_date: dict[tuple[str, str], str] = {}

    for sym, sym_trades in run_res["symbol_trades"].items():
        w_arr = split_weights[sym].to_numpy(dtype=np.float64)
        prev_target: float | None = None
        for trade in sym_trades:
            idx = int(trade["index"])
            decision_target = float(w_arr[idx - 1])
            side = trade.get("side")
            if side in ("buy", "sell"):
                cause = "target"
            elif side == "rebalance":
                if prev_target is None or abs(decision_target - prev_target) > band_f:
                    cause = "target"
                else:
                    cause = "drift"
            else:
                cause = "target"
            trade["cause"] = cause
            cause_by_sym_date[(sym, str(trade["date"]))] = cause
            prev_target = decision_target

    for pt in run_res["portfolio_trades"]:
        key = (str(pt["symbol"]), str(pt["date"]))
        if key in cause_by_sym_date:
            pt["cause"] = cause_by_sym_date[key]


def run_portfolio(
    base_cfg: dict[str, Any],
    prepared: dict[str, dict[str, Any]],
    split_weights: dict[str, pd.Series],
    *,
    band: float,
    cost_mult: float = 1.0,
    exec_open_map: dict[str, pd.Series] | None = None,
) -> dict[str, Any]:
    """Run portfolio via ``risk._run_from_split_weights`` with optional ``exec_open`` and cause labels."""
    res = risk._run_from_split_weights(
        base_cfg,
        prepared,
        split_weights,
        band=band,
        cost_mult=cost_mult,
        exec_open=exec_open_map,
    )
    _annotate_trade_causes(res, split_weights, band=band)
    return res


def implicit_slippage(
    symbol_trades: dict[str, list[dict[str, Any]]],
    prepared: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compute implicit slippage diagnostic: ``trade['price']`` (exec_open) vs 1h open.

    Signed as adverse cost:
      - buys (``buy`` + ``rebalance`` with ``direction == 'up'``): ``+(exec - open_1h) / open_1h``
      - sells (``sell`` + ``rebalance`` with ``direction == 'down'``): ``-(exec - open_1h) / open_1h``
    """
    buy_abs: list[float] = []
    buy_adv: list[float] = []
    sell_abs: list[float] = []
    sell_adv: list[float] = []

    for sym, trades in symbol_trades.items():
        open_1h_arr = prepared[sym]["split_df"]["open"].to_numpy(dtype=np.float64)
        for trade in trades:
            idx = int(trade["index"])
            if idx < 0 or idx >= len(open_1h_arr):
                continue
            o1h = float(open_1h_arr[idx])
            exec_p = float(trade["price"])
            if not (math.isfinite(o1h) and o1h > 0.0 and math.isfinite(exec_p) and exec_p > 0.0):
                continue
            rel = (exec_p - o1h) / o1h
            abs_rel = abs(rel)
            side = trade.get("side")
            direction = trade.get("direction")
            if side == "buy" or (side == "rebalance" and direction == "up"):
                buy_abs.append(abs_rel)
                buy_adv.append(rel)
            elif side == "sell" or (side == "rebalance" and direction == "down"):
                sell_abs.append(abs_rel)
                sell_adv.append(-rel)

    def _summarize(abs_vals: list[float], adv_vals: list[float]) -> dict[str, float | int | None]:
        n = len(abs_vals)
        if n == 0:
            return {"n_trades": 0, "mean_abs": None, "mean_adverse": None}
        return {
            "n_trades": int(n),
            "mean_abs": float(np.mean(abs_vals)),
            "mean_adverse": float(np.mean(adv_vals)),
        }

    all_abs = buy_abs + sell_abs
    all_adv = buy_adv + sell_adv
    return {
        "all": _summarize(all_abs, all_adv),
        "buy": _summarize(buy_abs, buy_adv),
        "sell": _summarize(sell_abs, sell_adv),
    }


def _equity_years(eq: pd.Series, bpd: float = 24.0) -> float:
    n = len(eq)
    if n < 2:
        return 0.0
    if isinstance(eq.index, pd.DatetimeIndex):
        days = (eq.index[-1] - eq.index[0]).total_seconds() / 86400.0
    else:
        days = float(n - 1) / float(bpd)
    return float(days / 365.0)


def trade_frequency_stats(
    symbol_equities: dict[str, pd.Series],
    symbol_trades: dict[str, list[dict[str, Any]]],
    bpd: float = 24.0,
) -> dict[str, Any]:
    """Compute per-coin q5 trade frequency (sells + rebalances per coin-year) and target/drift split."""
    per_coin: dict[str, dict[str, Any]] = {}
    tpy_vals: list[tuple[str, float]] = []
    all_coins_valid = bool(symbol_equities)

    tot_buys = 0
    tot_sells = 0
    tot_rebal = 0
    tot_rebal_target = 0
    tot_rebal_drift = 0
    tot_q5 = 0
    tot_q5_target = 0
    tot_q5_drift = 0
    tot_fills = 0
    tot_fills_target = 0
    tot_fills_drift = 0

    for sym, eq in symbol_equities.items():
        trades = symbol_trades.get(sym) or []
        years = _equity_years(eq, bpd=bpd)

        n_buys = sum(1 for t in trades if t.get("side") == "buy")
        sells = [t for t in trades if t.get("side") == "sell"]
        rebalances = [t for t in trades if t.get("side") == "rebalance"]
        n_sells = len(sells)
        n_rebal = len(rebalances)
        n_rebal_target = sum(1 for t in rebalances if t.get("cause") == "target")
        n_rebal_drift = sum(1 for t in rebalances if t.get("cause") == "drift")

        q5_trades = sells + rebalances
        n_q5 = len(q5_trades)
        n_q5_target = sum(1 for t in q5_trades if t.get("cause") == "target")
        n_q5_drift = sum(1 for t in q5_trades if t.get("cause") == "drift")

        n_fills = len(trades)
        n_fills_target = sum(1 for t in trades if t.get("cause") == "target")
        n_fills_drift = sum(1 for t in trades if t.get("cause") == "drift")

        if years > 0.0:
            tpy_q5: float | None = float(n_q5 / years)
            tpy_target: float | None = float(n_q5_target / years)
            tpy_drift: float | None = float(n_q5_drift / years)
            tpy_vals.append((sym, tpy_q5))
        else:
            tpy_q5 = None
            tpy_target = None
            tpy_drift = None
            all_coins_valid = False

        per_coin[sym] = {
            "years": years,
            "buys": int(n_buys),
            "sells": int(n_sells),
            "rebalances": int(n_rebal),
            "rebalances_target": int(n_rebal_target),
            "rebalances_drift": int(n_rebal_drift),
            "q5_trades": int(n_q5),
            "q5_target": int(n_q5_target),
            "q5_drift": int(n_q5_drift),
            "total_fills": int(n_fills),
            "fills_target": int(n_fills_target),
            "fills_drift": int(n_fills_drift),
            "trades_per_year_q5": tpy_q5,
            "target_per_year_q5": tpy_target,
            "drift_per_year_q5": tpy_drift,
        }

        tot_buys += n_buys
        tot_sells += n_sells
        tot_rebal += n_rebal
        tot_rebal_target += n_rebal_target
        tot_rebal_drift += n_rebal_drift
        tot_q5 += n_q5
        tot_q5_target += n_q5_target
        tot_q5_drift += n_q5_drift
        tot_fills += n_fills
        tot_fills_target += n_fills_target
        tot_fills_drift += n_fills_drift

    if all_coins_valid and tpy_vals:
        max_sym, max_tpy = max(tpy_vals, key=lambda kv: kv[1])
    else:
        max_sym, max_tpy = None, None

    return {
        "per_coin": per_coin,
        "all_coins_valid": all_coins_valid,
        "max_trades_per_coin_year": max_tpy,
        "max_trades_coin": max_sym,
        "totals": {
            "buys": int(tot_buys),
            "sells": int(tot_sells),
            "rebalances": int(tot_rebal),
            "rebalances_target": int(tot_rebal_target),
            "rebalances_drift": int(tot_rebal_drift),
            "q5_trades": int(tot_q5),
            "q5_target": int(tot_q5_target),
            "q5_drift": int(tot_q5_drift),
            "total_fills": int(tot_fills),
            "fills_target": int(tot_fills_target),
            "fills_drift": int(tot_fills_drift),
        },
    }


def _load_interval_symbols(
    base_cfg: dict[str, Any],
    interval: str,
    loaded_data: dict[str, Any] | None = None,
) -> dict[str, tuple[pd.DataFrame, Path, str]]:
    symbols = list(base_cfg["market"]["symbols"])
    out: dict[str, tuple[pd.DataFrame, Path, str]] = {}
    for sym in symbols:
        out[sym] = risk._unpack_loaded_symbol(sym, interval, loaded_data)
    return out


def _prepare_v4_split(
    base_cfg: dict[str, Any],
    split_name: str,
    loaded_1h: dict[str, tuple[pd.DataFrame, Path, str]],
    loaded_15m: dict[str, tuple[pd.DataFrame, Path, str]],
) -> dict[str, dict[str, Any]]:
    """Slice BOTH 1h and 15m data using ``cli.split`` directly (supports train, validation, holdout)."""
    symbols = list(base_cfg["market"]["symbols"])
    prepared: dict[str, dict[str, Any]] = {}
    for sym in symbols:
        df_1h, p_1h, sha_1h = loaded_1h[sym]
        warmup_1h, split_1h = cli.split(df_1h, base_cfg, split_name)
        if split_1h.empty:
            raise ValueError(f"No 1h rows for {sym} in split {split_name!r}")

        df_15m, p_15m, sha_15m = loaded_15m[sym]
        warmup_15m, split_15m = cli.split(df_15m, base_cfg, split_name)
        if split_15m.empty:
            raise ValueError(f"No 15m rows for {sym} in split {split_name!r}")

        prepared[sym] = {
            "df": df_1h,
            "path": p_1h,
            "sha": sha_1h,
            "warmup_df": warmup_1h,
            "split_df": split_1h,
            "df_15m": df_15m,
            "path_15m": p_15m,
            "sha_15m": sha_15m,
            "warmup_15m": warmup_15m,
            "split_15m": split_15m,
        }
    return prepared


def _build_dual_data_manifest(
    prepared: dict[str, dict[str, Any]],
    manifest_1h: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Build combined data manifest keyed ``f'{sym}_1h'`` and ``f'{sym}_15m'``."""
    out: dict[str, dict[str, Any]] = {}
    for sym, item in prepared.items():
        if sym in manifest_1h:
            out[f"{sym}_1h"] = dict(manifest_1h[sym])
        df_15m = item["df_15m"]
        split_15m = item["split_15m"]
        filled_15m = int(df_15m["filled"].sum()) if "filled" in df_15m.columns else 0
        out[f"{sym}_15m"] = {
            "path": str(item["path_15m"]),
            "sha256": str(item["sha_15m"]),
            "first_date": df_15m.index[0].isoformat(),
            "last_date": df_15m.index[-1].isoformat(),
            "split_first_date": split_15m.index[0].isoformat(),
            "split_last_date": split_15m.index[-1].isoformat(),
            "split_rows": len(split_15m),
            "filled_bars": filled_15m,
            "split_sha256": cli.split_sha256(split_15m),
        }
    return out


def _precompute_exec_opens(
    prepared: dict[str, dict[str, Any]],
    latencies: Sequence[str],
) -> dict[str, dict[str, pd.Series]]:
    out: dict[str, dict[str, pd.Series]] = {}
    for lat in latencies:
        out[lat] = {
            sym: exec_open(item["split_15m"], item["split_df"], lat)
            for sym, item in prepared.items()
        }
    return out


def _precompute_ensemble_split_weights(
    cfg_norm: dict[str, Any],
    prepared: dict[str, dict[str, Any]],
    requested_configs: Sequence[str],
) -> dict[str, dict[str, pd.Series]]:
    windows_days = list(cfg_norm["ensemble"]["windows_days"])
    exit_ratio = float(cfg_norm["ensemble"]["exit_ratio"])
    hl_bars = int(cfg_norm["sigma"]["half_life_bars"])
    star_win = int(cfg_norm["sigma"]["star_window_days"])
    star_min = int(cfg_norm["sigma"]["star_min_valid_days"])
    need_e1 = "E1" in requested_configs

    e0_split: dict[str, pd.Series] = {}
    e1_split: dict[str, pd.Series] = {}

    for sym, item in prepared.items():
        warmup_1h = item["warmup_df"]
        split_idx = item["split_df"].index
        e_full = ensemble_weight(warmup_1h, windows_days=windows_days, exit_ratio=exit_ratio)
        e0_split[sym] = e_full.loc[split_idx]

        if need_e1:
            sig15 = sigma_hat_15m(item["warmup_15m"], half_life_bars=hl_bars)
            sig_h = hourly_sigma(sig15, warmup_1h.index)
            sig_s = sigma_star(sig_h, window_days=star_win, min_valid_days=star_min)
            w_e1_full = adaptive_overlay_weights(e_full, sig_h, sig_s)
            e1_split[sym] = w_e1_full.loc[split_idx]

    out: dict[str, dict[str, pd.Series]] = {}
    if "E0" in requested_configs:
        out["E0"] = e0_split
    if "E1" in requested_configs:
        out["E1"] = e1_split
    return out


def _daily_stats_from_equity(eq: pd.Series) -> tuple[float | None, float | None]:
    dr = validation.daily_returns(eq).to_numpy(dtype=np.float64)
    dr = dr[np.isfinite(dr)]
    if len(dr) == 0:
        return None, None
    return risk._daily_sharpe_from_returns(dr), risk._max_drawdown_from_returns(dr)


def _evaluate_one_config(
    *,
    config_id: str,
    role: str,
    strategy_label: str,
    params: dict[str, Any],
    base_cfg: dict[str, Any],
    prepared: dict[str, dict[str, Any]],
    split_weights: dict[str, pd.Series],
    band: float,
    exec_opens: dict[str, dict[str, pd.Series]],
    latencies: Sequence[str],
    cost_mults_l0: Sequence[float],
    bh_res: dict[str, Any],
    seed: int,
    n_boot: int,
    mean_block: float,
    break_even_n_iter: int,
    min_round_trips: int,
    n_trials_cfg: dict[str, int] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run L0 cost sweep, latency diagnostics, risk metrics, gate, yearly, break-even, and DSR."""
    symbols = list(base_cfg["market"]["symbols"])
    interval = str(base_cfg["market"].get("interval", "1h"))
    ppy = timeframe.periods_per_year(interval)
    bpd = timeframe.bars_per_day(interval)
    fee = float(base_cfg["costs"]["fee_per_side"])
    slippage = float(base_cfg["costs"]["slippage_per_side"])
    initial = float(base_cfg["capital"]["initial_usdt"])

    cost_runs: dict[str, dict[str, Any]] = {}
    res_l0_1x: dict[str, Any] | None = None
    res_l0_2x: dict[str, Any] | None = None

    for m in cost_mults_l0:
        m_key = _cost_mult_key(m)
        run_res = run_portfolio(
            base_cfg,
            prepared,
            split_weights,
            band=band,
            cost_mult=m,
            exec_open_map=exec_opens["L0"],
        )
        shp_d, mdd_d = _daily_stats_from_equity(run_res["portfolio_equity"])
        cost_runs[m_key] = {
            "cost_mult": float(m),
            "total_return": run_res["portfolio_metrics"].get("total_return"),
            "sharpe_daily": shp_d,
            "sharpe_hourly": run_res["portfolio_metrics"].get("sharpe"),
            "max_drawdown_daily": mdd_d,
            "max_drawdown_hourly": run_res["portfolio_metrics"].get("max_drawdown"),
            "total_costs_pct": run_res["total_costs_pct"],
            "total_costs_usdt": run_res["total_costs_usdt"],
        }
        if m == 1.0:
            res_l0_1x = run_res
        if m == 2.0:
            res_l0_2x = run_res

    assert res_l0_1x is not None and res_l0_2x is not None

    rm_1x = risk.risk_metrics(
        res_l0_1x["portfolio_equity"],
        seed=seed,
        n_boot=n_boot,
        mean_block=mean_block,
    )
    vs_bh = risk._vol_matched_excess_annualised(
        res_l0_1x["portfolio_equity"],
        bh_res["portfolio_equity"],
    )
    yearly = validation.yearly_table(
        res_l0_1x["portfolio_equity"],
        res_l0_1x["portfolio_trades"],
        initial=initial * len(symbols),
    )
    cc_l0 = validation.coin_contribution(
        res_l0_1x["symbol_equities"],
        bh_res["symbol_equities"],
        initial=initial,
        periods_per_year=ppy,
    )
    gate_l0 = validation.holdout_gate(
        portfolio=res_l0_1x["portfolio_metrics"],
        bh_portfolio=bh_res["portfolio_metrics"],
        return_2x_portfolio=res_l0_2x["portfolio_metrics"].get("total_return"),
        coin_contrib=cc_l0,
        min_round_trips=min_round_trips,
    )
    tstats = trade_frequency_stats(
        res_l0_1x["symbol_equities"],
        res_l0_1x["symbol_trades"],
        bpd=bpd,
    )

    def _ret_at_mult(m: float) -> float:
        r = run_portfolio(
            base_cfg,
            prepared,
            split_weights,
            band=band,
            cost_mult=m,
            exec_open_map=exec_opens["L0"],
        )
        tr = r["portfolio_metrics"].get("total_return")
        return 0.0 if tr is None else float(tr)

    be_raw = validation.break_even_multiplier_from_fn(
        _ret_at_mult,
        fee=fee,
        slippage=slippage,
        n_iter=int(break_even_n_iter),
    )
    m_be = be_raw["multiplier"]
    break_even = {
        **be_raw,
        "cost_per_side": (
            float(m_be * (fee + slippage))
            if be_raw["status"] == "break_even" and m_be is not None
            else None
        ),
    }

    dsr_block: dict[str, Any] | None = None
    if n_trials_cfg is not None:
        dr_1x = validation.daily_returns(res_l0_1x["portfolio_equity"])
        dsr_block = {
            "v4": validation.deflated_sharpe(dr_1x, n_trials=int(n_trials_cfg["v4"]), var_sr=None),
            "project": validation.deflated_sharpe(
                dr_1x, n_trials=int(n_trials_cfg["project"]), var_sr=None
            ),
        }

    # Latency diagnostics (L0, L15, L30 at 1x and 2x)
    l0_ret_1x = res_l0_1x["portfolio_metrics"].get("total_return")
    l0_shp_d_1x = rm_1x["sharpe"]
    l0_mdd_d_1x = rm_1x["max_drawdown"]
    l0_mdd_h_1x = res_l0_1x["portfolio_metrics"].get("max_drawdown")

    latency_out: dict[str, dict[str, Any]] = {}
    for lat in latencies:
        if lat == "L0":
            r1 = res_l0_1x
            r2 = res_l0_2x
            cc_lat = cc_l0
            gate_lat = gate_l0
            shp_d_1x, mdd_d_1x = l0_shp_d_1x, l0_mdd_d_1x
            shp_d_2x = cost_runs["2x"]["sharpe_daily"]
        else:
            r1 = run_portfolio(
                base_cfg,
                prepared,
                split_weights,
                band=band,
                cost_mult=1.0,
                exec_open_map=exec_opens[lat],
            )
            r2 = run_portfolio(
                base_cfg,
                prepared,
                split_weights,
                band=band,
                cost_mult=2.0,
                exec_open_map=exec_opens[lat],
            )
            shp_d_1x, mdd_d_1x = _daily_stats_from_equity(r1["portfolio_equity"])
            shp_d_2x, _ = _daily_stats_from_equity(r2["portfolio_equity"])
            cc_lat = validation.coin_contribution(
                r1["symbol_equities"],
                bh_res["symbol_equities"],
                initial=initial,
                periods_per_year=ppy,
            )
            gate_lat = validation.holdout_gate(
                portfolio=r1["portfolio_metrics"],
                bh_portfolio=bh_res["portfolio_metrics"],
                return_2x_portfolio=r2["portfolio_metrics"].get("total_return"),
                coin_contrib=cc_lat,
                min_round_trips=min_round_trips,
            )

        ret_1x = r1["portfolio_metrics"].get("total_return")
        ret_2x = r2["portfolio_metrics"].get("total_return")
        mdd_h_1x = r1["portfolio_metrics"].get("max_drawdown")
        shp_h_1x = r1["portfolio_metrics"].get("sharpe")
        fills_on_filled = int(
            sum(
                int(info.get("fills_on_filled_bars", 0) or 0)
                for info in r1["data_manifest"].values()
            )
        )

        def _delta(cur: float | None, ref: float | None) -> float | None:
            if _is_finite_number(cur) and _is_finite_number(ref):
                return float(float(cur) - float(ref))
            return None

        latency_out[lat] = {
            "total_return_1x": ret_1x,
            "total_return_2x": ret_2x,
            "sharpe_daily_1x": shp_d_1x,
            "sharpe_daily_2x": shp_d_2x,
            "sharpe_hourly_1x": shp_h_1x,
            "max_drawdown_daily_1x": mdd_d_1x,
            "max_drawdown_hourly_1x": mdd_h_1x,
            "delta_return_1x_vs_L0": _delta(ret_1x, l0_ret_1x),
            "delta_sharpe_daily_1x_vs_L0": _delta(shp_d_1x, l0_shp_d_1x),
            "delta_mdd_daily_1x_vs_L0": _delta(mdd_d_1x, l0_mdd_d_1x),
            "delta_mdd_hourly_1x_vs_L0": _delta(mdd_h_1x, l0_mdd_h_1x),
            "gate": gate_lat,
            "implicit_slippage": implicit_slippage(r1["symbol_trades"], prepared),
            "fills_on_filled_bars": fills_on_filled,
        }

    fills_on_filled_l0 = int(
        sum(
            int(info.get("fills_on_filled_bars", 0) or 0)
            for info in res_l0_1x["data_manifest"].values()
        )
    )

    entry: dict[str, Any] = {
        "config_id": config_id,
        "role": role,
        "strategy": strategy_label,
        "params": params,
        "band": float(band),
        "risk_metrics": rm_1x,
        "portfolio_metrics_1x": res_l0_1x["portfolio_metrics"],
        "symbol_metrics_1x": res_l0_1x["symbol_metrics"],
        "avg_weight": res_l0_1x["avg_weight"],
        "exposure": res_l0_1x["portfolio_metrics"].get("exposure"),
        "turnover_per_year": res_l0_1x["turnover_per_year"],
        "total_costs_pct": res_l0_1x["total_costs_pct"],
        "total_costs_usdt": res_l0_1x["total_costs_usdt"],
        "num_trades": res_l0_1x["portfolio_metrics"].get("num_trades"),
        "num_rebalances": res_l0_1x["num_rebalances"],
        "fills_on_filled_bars": fills_on_filled_l0,
        "trade_stats": tstats,
        "vs_buy_hold_vol_matched": vs_bh,
        "cost_sensitivity": cost_runs,
        "break_even": break_even,
        "yearly": yearly,
        "coin_contribution": cc_l0,
        "gate": gate_l0,
        "dsr": dsr_block,
        "latency": latency_out,
    }
    return entry, res_l0_1x


def evaluate(
    v4_cfg: dict[str, Any],
    base_cfg: dict[str, Any],
    split_name: str,
    seed: int | None = None,
    *,
    n_boot: int | None = None,
    mean_block: float | None = None,
    break_even_n_iter: int = BREAK_EVEN_N_ITER,
    loaded_1h: dict[str, Any] | None = None,
    loaded_15m: dict[str, Any] | None = None,
    v4_config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate v4 configs (E0, E1), frozen baselines, and buy & hold on ``train`` or ``validation``."""
    _check_public_split(split_name)
    cfg_norm = _validate_v4_cfg_dict(v4_cfg)

    val_cfg = {**validation.DEFAULT_VALIDATION_CFG, **(base_cfg.get("validation") or {})}
    seed_eff = int(val_cfg["seed"]) if seed is None else int(seed)
    n_boot_eff = risk.DEFAULT_N_BOOT if n_boot is None else int(n_boot)
    mean_block_eff = (
        float(val_cfg.get("bootstrap_mean_block", risk.DEFAULT_MEAN_BLOCK))
        if mean_block is None
        else float(mean_block)
    )
    min_rt = int(val_cfg.get("min_round_trips", validation.DEFAULT_VALIDATION_CFG["min_round_trips"]))

    interval_1h = str(base_cfg["market"].get("interval", "1h"))
    interval_15m = str(cfg_norm["sigma"]["interval"])
    symbols = list(base_cfg["market"]["symbols"])
    band = float(cfg_norm["band"])
    e_configs = list(cfg_norm["configs"])
    latencies = list(cfg_norm["latency"])
    baselines = list(cfg_norm["baselines"])
    criteria_cfg = dict(cfg_norm["criteria"])
    pos_mult = float(criteria_cfg["e1_vs_e0"]["cost_mult_positive"])
    cost_mults_l0 = sorted({1.0, 2.0, 3.0, pos_mult})
    n_trials_cfg = dict(cfg_norm["n_trials"])

    l1h = _load_interval_symbols(base_cfg, interval_1h, loaded_1h)
    l15m = _load_interval_symbols(base_cfg, interval_15m, loaded_15m)
    prepared = _prepare_v4_split(base_cfg, split_name, l1h, l15m)

    # Precompute execution open arrays and all strategy/ensemble weights once per split.
    exec_opens = _precompute_exec_opens(prepared, latencies)
    ensemble_weights = _precompute_ensemble_split_weights(cfg_norm, prepared, e_configs)

    # Buy & hold reference (L0, same no-fill-on-filled-bar rule as E0/E1 and baselines).
    bh_weights = {
        sym: STRATEGIES["buy_hold"](prepared[sym]["warmup_df"]).astype("float64").loc[
            prepared[sym]["split_df"].index
        ]
        for sym in symbols
    }
    bh_res = run_portfolio(
        base_cfg,
        prepared,
        bh_weights,
        band=0.0,
        cost_mult=1.0,
        exec_open_map=exec_opens["L0"],
    )
    bh_rm = risk.risk_metrics(
        bh_res["portfolio_equity"],
        seed=seed_eff,
        n_boot=n_boot_eff,
        mean_block=mean_block_eff,
    )
    buy_hold_ref = {
        "total_return": bh_rm["total_return"],
        "sharpe_daily": bh_rm["sharpe"],
        "max_drawdown_daily": bh_rm["max_drawdown"],
        "sharpe_hourly": bh_res["portfolio_metrics"].get("sharpe"),
        "max_drawdown_hourly": bh_res["portfolio_metrics"].get("max_drawdown"),
        "risk_metrics": bh_rm,
        "portfolio_metrics": bh_res["portfolio_metrics"],
        "fills_on_filled_bars": int(
            sum(
                int(info.get("fills_on_filled_bars", 0) or 0)
                for info in bh_res["data_manifest"].values()
            )
        ),
    }

    configs_out: list[dict[str, Any]] = []

    for cid in e_configs:
        entry, _ = _evaluate_one_config(
            config_id=cid,
            role="v4",
            strategy_label="donchian_ensemble" if cid == "E0" else "donchian_ensemble_adaptive_vt",
            params={
                "windows_days": list(cfg_norm["ensemble"]["windows_days"]),
                "exit_ratio": float(cfg_norm["ensemble"]["exit_ratio"]),
                "band": band,
                **(
                    {"sigma": dict(cfg_norm["sigma"])}
                    if cid == "E1"
                    else {}
                ),
            },
            base_cfg=base_cfg,
            prepared=prepared,
            split_weights=ensemble_weights[cid],
            band=band,
            exec_opens=exec_opens,
            latencies=latencies,
            cost_mults_l0=cost_mults_l0,
            bh_res=bh_res,
            seed=seed_eff,
            n_boot=n_boot_eff,
            mean_block=mean_block_eff,
            break_even_n_iter=break_even_n_iter,
            min_round_trips=min_rt,
            n_trials_cfg=n_trials_cfg,
        )
        configs_out.append(entry)

    for b_entry in baselines:
        bid = str(b_entry["id"])
        strat = str(b_entry["strategy"])
        params = dict(b_entry.get("params") or {})
        strat_fn = STRATEGIES[strat]
        b_weights = {
            sym: strat_fn(prepared[sym]["warmup_df"], **params)
            .astype("float64")
            .loc[prepared[sym]["split_df"].index]
            for sym in symbols
        }
        entry, _ = _evaluate_one_config(
            config_id=bid,
            role="baseline",
            strategy_label=strat,
            params=params,
            base_cfg=base_cfg,
            prepared=prepared,
            split_weights=b_weights,
            band=0.0,
            exec_opens=exec_opens,
            latencies=latencies,
            cost_mults_l0=cost_mults_l0,
            bh_res=bh_res,
            seed=seed_eff,
            n_boot=n_boot_eff,
            mean_block=mean_block_eff,
            break_even_n_iter=break_even_n_iter,
            min_round_trips=min_rt,
            n_trials_cfg=None,
        )
        configs_out.append(entry)

    v4_sha = (
        forward.registry_sha256(v4_config_path)
        if (v4_config_path is not None and Path(v4_config_path).exists())
        else None
    )
    dual_manifest = _build_dual_data_manifest(prepared, bh_res["data_manifest"])
    now_utc = datetime.now(timezone.utc)

    return {
        "timestamp_utc": now_utc.isoformat(),
        "split": split_name,
        "base_config_path": str(cfg_norm["base_config"]),
        "v4_config_path": str(v4_config_path) if v4_config_path is not None else None,
        "v4_config_sha256": v4_sha,
        "base_config_sha256": report.config_sha256(base_cfg),
        "git_commit": report._git_commit(),
        "git_dirty": report._git_dirty(),
        "interval": interval_1h,
        "sigma_interval": interval_15m,
        "ensemble": dict(cfg_norm["ensemble"]),
        "band": band,
        "sigma": dict(cfg_norm["sigma"]),
        "e_configs": e_configs,
        "baseline_ids": [str(b["id"]) for b in baselines],
        "latencies": latencies,
        "criteria_thresholds": criteria_cfg,
        "n_trials": n_trials_cfg,
        "seed": seed_eff,
        "n_boot": n_boot_eff,
        "mean_block": mean_block_eff,
        "buy_hold": buy_hold_ref,
        "configs": configs_out,
        "data_manifest": dual_manifest,
    }


def _config_by_id(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(c["config_id"]): c for c in (result.get("configs") or [])}


def verdict(train_result: dict[str, Any], val_result: dict[str, Any]) -> dict[str, Any]:
    """Compute SPEC 21.6 criteria verdict (q1-q5 and E1-vs-E0) from Train and Validation results."""
    if train_result.get("split") != "train":
        raise ValueError(f"train_result must have split='train', got {train_result.get('split')!r}")
    if val_result.get("split") != "validation":
        raise ValueError(
            f"val_result must have split='validation', got {val_result.get('split')!r}"
        )

    tr_map = _config_by_id(train_result)
    va_map = _config_by_id(val_result)
    don_tr = tr_map.get("donchian_v21")
    don_va = va_map.get("donchian_v21")

    crit_th = val_result.get("criteria_thresholds") or train_result.get("criteria_thresholds") or {}
    max_tpy_limit = float(crit_th.get("max_trades_per_coin_year", 60.0))
    e1_th = crit_th.get("e1_vs_e0") or {}
    mdd_min = float(e1_th.get("mdd_rel_reduction_min", 0.20))
    sharpe_max = float(e1_th.get("sharpe_drop_max", 0.10))
    pos_mult = float(e1_th.get("cost_mult_positive", 2.0))
    pos_mult_key = _cost_mult_key(pos_mult)

    e_ids = [cid for cid in (val_result.get("e_configs") or []) if cid in tr_map and cid in va_map]

    # E1-vs-E0 risk overlay verdict (daily metrics from risk_metrics, SPEC 19.4 & 21.6).
    e1_vs_e0: dict[str, Any] | None = None
    if "E0" in tr_map and "E1" in tr_map and "E0" in va_map and "E1" in va_map:
        split_checks: dict[str, dict[str, Any]] = {}
        for sp_name, sp_map in (("train", tr_map), ("validation", va_map)):
            e0 = sp_map["E0"]
            e1 = sp_map["E1"]
            mdd_e0 = (e0.get("risk_metrics") or {}).get("max_drawdown")
            mdd_e1 = (e1.get("risk_metrics") or {}).get("max_drawdown")
            mdd_e0_mag = abs(float(mdd_e0)) if _is_finite_number(mdd_e0) else None
            mdd_e1_mag = abs(float(mdd_e1)) if _is_finite_number(mdd_e1) else None
            if mdd_e0_mag is not None and mdd_e0_mag > 0.0 and mdd_e1_mag is not None:
                mdd_rel_red: float | None = float(1.0 - mdd_e1_mag / mdd_e0_mag)
            else:
                mdd_rel_red = None

            shp_e0 = (e0.get("risk_metrics") or {}).get("sharpe")
            shp_e1 = (e1.get("risk_metrics") or {}).get("sharpe")
            if _is_finite_number(shp_e0) and _is_finite_number(shp_e1):
                shp_drop: float | None = float(float(shp_e0) - float(shp_e1))
            else:
                shp_drop = None

            ret_pos_raw = ((e1.get("cost_sensitivity") or {}).get(pos_mult_key) or {}).get(
                "total_return"
            )
            ret_pos = float(ret_pos_raw) if _is_finite_number(ret_pos_raw) else None

            pass_mdd = mdd_rel_red is not None and mdd_rel_red >= mdd_min
            pass_sharpe = shp_drop is not None and shp_drop <= sharpe_max
            pass_ret_pos = ret_pos is not None and ret_pos > 0.0
            pass_split = bool(pass_mdd and pass_sharpe and pass_ret_pos)

            split_checks[sp_name] = {
                "mdd_e0_daily": mdd_e0,
                "mdd_e1_daily": mdd_e1,
                "mdd_rel_reduction": mdd_rel_red,
                "sharpe_e0_daily": shp_e0,
                "sharpe_e1_daily": shp_e1,
                "sharpe_drop": shp_drop,
                "cost_mult_positive": pos_mult,
                "ret_pos": ret_pos,
                "pass_mdd": pass_mdd,
                "pass_sharpe": pass_sharpe,
                "pass_ret_pos": pass_ret_pos,
                "pass_split": pass_split,
            }
        e1_vs_e0_passed = bool(
            split_checks["train"]["pass_split"] and split_checks["validation"]["pass_split"]
        )
        e1_vs_e0 = {
            "thresholds": {
                "mdd_rel_reduction_min": mdd_min,
                "sharpe_drop_max": sharpe_max,
                "cost_mult_positive": pos_mult,
            },
            "splits": split_checks,
            "passed": e1_vs_e0_passed,
        }

    per_config: dict[str, dict[str, Any]] = {}
    eligible: list[str] = []

    for cid in e_ids:
        tr = tr_map[cid]
        va = va_map[cid]

        # q1: gate h1-h4 on BOTH train and validation (hourly MDD for h2 via holdout_gate).
        q1_train = bool((tr.get("gate") or {}).get("passed"))
        q1_val = bool((va.get("gate") or {}).get("passed"))
        q1 = bool(q1_train and q1_val)

        # q2: Validation ONLY — daily Sharpe >= donchian_v21 at 1x AND 2x.
        va_s1 = ((va.get("cost_sensitivity") or {}).get("1x") or {}).get("sharpe_daily")
        va_s2 = ((va.get("cost_sensitivity") or {}).get("2x") or {}).get("sharpe_daily")
        don_va_s1 = (
            ((don_va.get("cost_sensitivity") or {}).get("1x") or {}).get("sharpe_daily")
            if don_va is not None
            else None
        )
        don_va_s2 = (
            ((don_va.get("cost_sensitivity") or {}).get("2x") or {}).get("sharpe_daily")
            if don_va is not None
            else None
        )
        q2_1x = (
            _is_finite_number(va_s1)
            and _is_finite_number(don_va_s1)
            and float(va_s1) >= float(don_va_s1)
        )
        q2_2x = (
            _is_finite_number(va_s2)
            and _is_finite_number(don_va_s2)
            and float(va_s2) >= float(don_va_s2)
        )
        q2 = bool(q2_1x and q2_2x)

        # Diagnostic Train Sharpe values (not part of q2 pass/fail).
        tr_s1 = ((tr.get("cost_sensitivity") or {}).get("1x") or {}).get("sharpe_daily")
        don_tr_s1 = (
            ((don_tr.get("cost_sensitivity") or {}).get("1x") or {}).get("sharpe_daily")
            if don_tr is not None
            else None
        )

        # q3: Validation ONLY — daily-close MDD not worse than donchian_v21 (mdd >= don_mdd).
        va_mdd = (va.get("risk_metrics") or {}).get("max_drawdown")
        don_va_mdd = (
            (don_va.get("risk_metrics") or {}).get("max_drawdown")
            if don_va is not None
            else None
        )
        q3 = bool(
            _is_finite_number(va_mdd)
            and _is_finite_number(don_va_mdd)
            and float(va_mdd) >= float(don_va_mdd)
        )

        tr_mdd = (tr.get("risk_metrics") or {}).get("max_drawdown")
        don_tr_mdd = (
            (don_tr.get("risk_metrics") or {}).get("max_drawdown")
            if don_tr is not None
            else None
        )

        # q4: Both splits — with L15, h1 and h3 hold.
        l15_tr_checks = (((tr.get("latency") or {}).get("L15") or {}).get("gate") or {}).get(
            "checks"
        ) or {}
        l15_va_checks = (((va.get("latency") or {}).get("L15") or {}).get("gate") or {}).get(
            "checks"
        ) or {}
        q4_train = bool(l15_tr_checks.get("h1") and l15_tr_checks.get("h3"))
        q4_val = bool(l15_va_checks.get("h1") and l15_va_checks.get("h3"))
        q4 = bool(q4_train and q4_val)

        # q5: Both splits — max over coins of (sells + rebalances)/coin-year <= limit.
        ts_tr = tr.get("trade_stats") or {}
        ts_va = va.get("trade_stats") or {}
        tpy_tr = ts_tr.get("max_trades_per_coin_year")
        tpy_va = ts_va.get("max_trades_per_coin_year")
        q5_train = bool(
            ts_tr.get("all_coins_valid")
            and _is_finite_number(tpy_tr)
            and float(tpy_tr) <= max_tpy_limit
        )
        q5_val = bool(
            ts_va.get("all_coins_valid")
            and _is_finite_number(tpy_va)
            and float(tpy_va) <= max_tpy_limit
        )
        q5 = bool(q5_train and q5_val)

        q_passed = bool(q1 and q2 and q3 and q4 and q5)
        if cid == "E1":
            e1_ok = bool(e1_vs_e0 is not None and e1_vs_e0["passed"])
            is_eligible = bool(q_passed and e1_ok)
        else:
            e1_ok = None
            is_eligible = q_passed

        if is_eligible:
            eligible.append(cid)

        per_config[cid] = {
            "checks": {"q1": q1, "q2": q2, "q3": q3, "q4": q4, "q5": q5},
            "details": {
                "q1_train": q1_train,
                "q1_validation": q1_val,
                "q2_val_1x": q2_1x,
                "q2_val_2x": q2_2x,
                "val_sharpe_daily_1x": va_s1,
                "donchian_val_sharpe_daily_1x": don_va_s1,
                "val_sharpe_daily_2x": va_s2,
                "donchian_val_sharpe_daily_2x": don_va_s2,
                "train_sharpe_daily_1x_diag": tr_s1,
                "donchian_train_sharpe_daily_1x_diag": don_tr_s1,
                "val_mdd_daily": va_mdd,
                "donchian_val_mdd_daily": don_va_mdd,
                "train_mdd_daily_diag": tr_mdd,
                "donchian_train_mdd_daily_diag": don_tr_mdd,
                "q4_train": q4_train,
                "q4_validation": q4_val,
                "q5_train": q5_train,
                "q5_validation": q5_val,
                "train_max_trades_per_coin_year": tpy_tr,
                "val_max_trades_per_coin_year": tpy_va,
                "max_trades_per_coin_year_limit": max_tpy_limit,
            },
            "q_all_passed": q_passed,
            "e1_vs_e0_passed": e1_ok,
            "eligible": is_eligible,
        }

    if eligible:
        summary = (
            f"Eligible for soft holdout / forward (diagnostic only, not evidence): "
            f"{', '.join(eligible)}"
        )
    else:
        summary = "No v4 config eligible (no evidence); latency diagnostics retained."

    return {
        "per_config": per_config,
        "e1_vs_e0": e1_vs_e0,
        "eligible_configs": eligible,
        "summary": summary,
        "note": (
            "Passing SPEC 21.6 on Train/Validation is diagnostic only and not evidence; "
            "it only gates eligibility for soft holdout / Forward."
        ),
    }


def _require_eligible_for_holdout(
    v4_cfg: dict[str, Any],
    base_cfg: dict[str, Any],
    config_id: str,
    *,
    loaded_1h: dict[str, Any],
    loaded_15m: dict[str, Any],
    v4_config_path: str | Path | None,
    seed: int | None,
    n_boot: int | None,
    mean_block: float | None,
    break_even_n_iter: int,
) -> dict[str, Any]:
    """Refuse the soft holdout unless ``config_id`` passes SPEC 21.6 on Train and Validation.

    The verdict is recomputed here from the data (never read from a file), so it cannot be
    stale or edited. Only Train and Validation are evaluated; no holdout row is touched.
    Raises ``RuntimeError`` naming the failed criteria. Must run before anything is written.
    """
    results: dict[str, dict[str, Any]] = {}
    for split_name in ("train", "validation"):
        results[split_name] = evaluate(
            v4_cfg,
            base_cfg,
            split_name,
            seed,
            n_boot=n_boot,
            mean_block=mean_block,
            break_even_n_iter=break_even_n_iter,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            v4_config_path=v4_config_path,
        )
    verd = verdict(results["train"], results["validation"])
    info = (verd.get("per_config") or {}).get(config_id)
    if info is None:
        raise RuntimeError(
            f"Refusing to run v4-holdout because {config_id} has no SPEC 21.6 verdict "
            "(it is not eligible)."
        )
    if bool(info.get("eligible")):
        return verd

    failed = [name for name, ok in (info.get("checks") or {}).items() if ok is not True]
    if info.get("e1_vs_e0_passed") is False:
        failed.append("E1 vs E0")
    detail = ", ".join(failed) if failed else "see v4-backtest report"
    raise RuntimeError(
        f"Refusing to run v4-holdout because {config_id} is not eligible under SPEC 21.6 "
        f"on Train and Validation (failed: {detail}). The soft holdout is only for configs "
        "that passed 21.6, and it runs once per config."
    )


def holdout_run(
    v4_cfg: dict[str, Any],
    base_cfg: dict[str, Any],
    config_id: str,
    *,
    runs_dir: str | Path | None = None,
    seed: int | None = None,
    n_boot: int | None = None,
    mean_block: float | None = None,
    break_even_n_iter: int = BREAK_EVEN_N_ITER,
    loaded_1h: dict[str, Any] | None = None,
    loaded_15m: dict[str, Any] | None = None,
    v4_config_path: str | Path | None = None,
    allow_dirty: bool = False,
    timestamp: datetime | None = None,
) -> dict[str, Any]:
    """ONE-SHOT soft holdout run for ``E0`` or ``E1`` (SPEC 21.8 B4).

    Guardrails (matching ``validate --split holdout``):
      - ``config_id`` must be ``E0`` or ``E1`` (and enabled in ``v4_cfg``).
      - Clean git working tree required unless ``allow_dirty=True`` (tests only).
      - ``base_cfg['split']['holdout_end']`` must exist and be a valid timestamp.
      - ``cli.check_holdout_lock(f'v4_{config_id}', interval='1h+15m', runs_dir=runs_dir)``
        must pass before execution.
      - Both 1h and 15m data must cover ``holdout_end`` (1h last bar >= ``holdout_end + 1d - 1h``;
        15m last bar >= ``holdout_end + 1d - 15m``).
      - The config must be eligible under SPEC 21.6 on Train and Validation: the verdict is
        recomputed here and the run is refused (before any file is written) if it is not.
      - Slices with ``cli.split(..., 'holdout')`` directly (never ``risk._prepare_split_data``).
      - Writes ``runs/<ts>_v4_holdout_<config_id>/holdout.md`` and ``holdout.json``, then
        records ``holdout_lock.json`` with combined config hash and dual 1h+15m data manifest.
    """
    cfg_norm = _validate_v4_cfg_dict(v4_cfg)
    if config_id not in ALLOWED_CONFIGS or config_id not in cfg_norm["configs"]:
        raise ValueError(
            f"v4 holdout config_id must be one of {cfg_norm['configs']}, got {config_id!r}"
        )

    git_dirty = report._git_dirty()
    if git_dirty is not False and not allow_dirty:
        reason = (
            "git status is unknown (not a git repo or git unavailable)"
            if git_dirty is None
            else "git working tree has uncommitted changes"
        )
        raise RuntimeError(
            f"Refusing to run v4-holdout because {reason}. "
            "Commit changes first, or pass --allow-dirty (tests only)."
        )

    holdout_end_raw = (base_cfg.get("split") or {}).get("holdout_end")
    if holdout_end_raw is None or str(holdout_end_raw).strip() == "":
        raise ValueError(
            "v4-holdout requires split.holdout_end in base config "
            "(SPEC 8.1.1 rule 5: holdout end date must be frozen)."
        )
    try:
        pd.Timestamp(holdout_end_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid split.holdout_end {holdout_end_raw!r}: {exc}") from exc

    resolved_runs_dir = cli._resolve_runs_dir(runs_dir)
    strategy_lock_name = f"v4_{config_id}"
    cli.check_holdout_lock(strategy_lock_name, interval=HOLDOUT_INTERVAL_KEY, runs_dir=resolved_runs_dir)

    interval_1h = str(base_cfg["market"].get("interval", "1h"))
    interval_15m = str(cfg_norm["sigma"]["interval"])
    symbols = list(base_cfg["market"]["symbols"])
    l1h = _load_interval_symbols(base_cfg, interval_1h, loaded_1h)
    l15m = _load_interval_symbols(base_cfg, interval_15m, loaded_15m)

    # Coverage checks for both 1h and 15m up to holdout_end.
    td_1h = timeframe.interval_timedelta(interval_1h)
    td_15m = timeframe.interval_timedelta(interval_15m)
    for sym in symbols:
        df_1h, _, _ = l1h[sym]
        if df_1h.empty:
            raise ValueError(
                f"No {interval_1h} data loaded for {sym}; cannot cover split.holdout_end={holdout_end_raw!r}."
            )
        he_1h = cli._match_tz(pd.Timestamp(holdout_end_raw), df_1h.index)
        req_1h = he_1h + pd.Timedelta(days=1) - td_1h
        if df_1h.index[-1] < req_1h:
            raise ValueError(
                f"1h data for {sym} ends at {df_1h.index[-1].isoformat()}, earlier than required "
                f"last bar {req_1h.isoformat()} for split.holdout_end={holdout_end_raw!r}."
            )

        df_15m, _, _ = l15m[sym]
        if df_15m.empty:
            raise ValueError(
                f"No {interval_15m} data loaded for {sym}; cannot cover split.holdout_end={holdout_end_raw!r}."
            )
        he_15m = cli._match_tz(pd.Timestamp(holdout_end_raw), df_15m.index)
        req_15m = he_15m + pd.Timedelta(days=1) - td_15m
        if df_15m.index[-1] < req_15m:
            raise ValueError(
                f"15m data for {sym} ends at {df_15m.index[-1].isoformat()}, earlier than required "
                f"last bar {req_15m.isoformat()} for split.holdout_end={holdout_end_raw!r}."
            )

    # SPEC 21.6 / 21.8 B4: only configs that passed 21.6 may use the soft holdout.
    # Refuse here, before the holdout slice is prepared and before any file is written.
    _require_eligible_for_holdout(
        v4_cfg,
        base_cfg,
        config_id,
        loaded_1h=l1h,
        loaded_15m=l15m,
        v4_config_path=v4_config_path,
        seed=seed,
        n_boot=n_boot,
        mean_block=mean_block,
        break_even_n_iter=break_even_n_iter,
    )

    prepared = _prepare_v4_split(base_cfg, "holdout", l1h, l15m)

    val_cfg = {**validation.DEFAULT_VALIDATION_CFG, **(base_cfg.get("validation") or {})}
    seed_eff = int(val_cfg["seed"]) if seed is None else int(seed)
    n_boot_eff = risk.DEFAULT_N_BOOT if n_boot is None else int(n_boot)
    mean_block_eff = (
        float(val_cfg.get("bootstrap_mean_block", risk.DEFAULT_MEAN_BLOCK))
        if mean_block is None
        else float(mean_block)
    )
    min_rt = int(val_cfg.get("min_round_trips", validation.DEFAULT_VALIDATION_CFG["min_round_trips"]))

    band = float(cfg_norm["band"])
    latencies = list(cfg_norm["latency"])
    pos_mult = float(cfg_norm["criteria"]["e1_vs_e0"]["cost_mult_positive"])
    cost_mults_l0 = sorted({1.0, 2.0, 3.0, pos_mult})
    n_trials_cfg = dict(cfg_norm["n_trials"])

    exec_opens = _precompute_exec_opens(prepared, latencies)
    ensemble_weights = _precompute_ensemble_split_weights(cfg_norm, prepared, [config_id])

    bh_weights = {
        sym: STRATEGIES["buy_hold"](prepared[sym]["warmup_df"]).astype("float64").loc[
            prepared[sym]["split_df"].index
        ]
        for sym in symbols
    }
    bh_res = run_portfolio(
        base_cfg,
        prepared,
        bh_weights,
        band=0.0,
        cost_mult=1.0,
        exec_open_map=exec_opens["L0"],
    )
    bh_rm = risk.risk_metrics(
        bh_res["portfolio_equity"],
        seed=seed_eff,
        n_boot=n_boot_eff,
        mean_block=mean_block_eff,
    )
    buy_hold_ref = {
        "total_return": bh_rm["total_return"],
        "sharpe_daily": bh_rm["sharpe"],
        "max_drawdown_daily": bh_rm["max_drawdown"],
        "sharpe_hourly": bh_res["portfolio_metrics"].get("sharpe"),
        "max_drawdown_hourly": bh_res["portfolio_metrics"].get("max_drawdown"),
        "risk_metrics": bh_rm,
        "portfolio_metrics": bh_res["portfolio_metrics"],
        "fills_on_filled_bars": int(
            sum(
                int(info.get("fills_on_filled_bars", 0) or 0)
                for info in bh_res["data_manifest"].values()
            )
        ),
    }

    cfg_params = {
        "config_id": config_id,
        "windows_days": list(cfg_norm["ensemble"]["windows_days"]),
        "exit_ratio": float(cfg_norm["ensemble"]["exit_ratio"]),
        "band": band,
        **({"sigma": dict(cfg_norm["sigma"])} if config_id == "E1" else {}),
    }
    cfg_entry, res_l0_1x = _evaluate_one_config(
        config_id=config_id,
        role="v4",
        strategy_label="donchian_ensemble" if config_id == "E0" else "donchian_ensemble_adaptive_vt",
        params=cfg_params,
        base_cfg=base_cfg,
        prepared=prepared,
        split_weights=ensemble_weights[config_id],
        band=band,
        exec_opens=exec_opens,
        latencies=latencies,
        cost_mults_l0=cost_mults_l0,
        bh_res=bh_res,
        seed=seed_eff,
        n_boot=n_boot_eff,
        mean_block=mean_block_eff,
        break_even_n_iter=break_even_n_iter,
        min_round_trips=min_rt,
        n_trials_cfg=n_trials_cfg,
    )

    dual_manifest = _build_dual_data_manifest(prepared, res_l0_1x["data_manifest"])
    lock_config = {
        "split": dict(base_cfg.get("split") or {}),
        "base_config": base_cfg,
        "v4_config": cfg_norm,
    }

    now_utc = timestamp or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    ts_slug = now_utc.strftime("%Y%m%dT%H%M%SZ")
    out_dir = report.create_unique_dir(
        resolved_runs_dir / f"{ts_slug}_v4_holdout_{config_id}"
    )

    v4_sha = (
        forward.registry_sha256(v4_config_path)
        if (v4_config_path is not None and Path(v4_config_path).exists())
        else None
    )

    result: dict[str, Any] = {
        "timestamp_utc": now_utc.isoformat(),
        "split": "holdout",
        "config_id": config_id,
        "lock_key": cli.holdout_lock_key(strategy_lock_name, HOLDOUT_INTERVAL_KEY),
        "holdout_end": str(holdout_end_raw),
        "base_config_path": str(cfg_norm["base_config"]),
        "v4_config_path": str(v4_config_path) if v4_config_path is not None else None,
        "v4_config_sha256": v4_sha,
        "combined_config_sha256": report.config_sha256(lock_config),
        "git_commit": report._git_commit(),
        "git_dirty": git_dirty,
        "interval": interval_1h,
        "sigma_interval": interval_15m,
        "ensemble": dict(cfg_norm["ensemble"]),
        "band": band,
        "sigma": dict(cfg_norm["sigma"]),
        "n_trials": n_trials_cfg,
        "seed": seed_eff,
        "n_boot": n_boot_eff,
        "mean_block": mean_block_eff,
        "buy_hold": buy_hold_ref,
        "result": cfg_entry,
        "gate": cfg_entry["gate"],
        "data_manifest": dual_manifest,
        "output_dir": str(out_dir),
    }

    (out_dir / "holdout.md").write_text(render_holdout_markdown(result), encoding="utf-8")
    with open(out_dir / "holdout.json", "w", encoding="utf-8") as f:
        json.dump(validation.sanitize_json(result), f, indent=2, allow_nan=False)

    cli.record_holdout_lock(
        strategy=strategy_lock_name,
        interval=HOLDOUT_INTERVAL_KEY,
        params=cfg_params,
        config=lock_config,
        runs_dir=resolved_runs_dir,
        timestamp=now_utc,
        data_manifest=dual_manifest,
    )

    return result


def _render_split_sections(res: dict[str, Any], *, heading_level: int = 2) -> list[str]:
    h = "#" * heading_level
    h_sub = "#" * (heading_level + 1)
    split_name = str(res.get("split", "unknown"))
    bh = res.get("buy_hold") or {}
    nt = res.get("n_trials") or {"v4": 2, "project": 150}
    n_v4 = int(nt.get("v4", 2))
    n_proj = int(nt.get("project", 150))

    lines: list[str] = [
        f"{h} Split: `{split_name}`",
        "",
        f"- **Buy & hold reference (`{split_name}`, L0, 1x costs):** "
        f"Total Return {_fmt_pct(bh.get('total_return'))}, "
        f"Daily Sharpe {_fmt_num(bh.get('sharpe_daily'))}, "
        f"MDD (daily) {_fmt_pct(bh.get('max_drawdown_daily'))}, "
        f"MDD (hourly) {_fmt_pct(bh.get('max_drawdown_hourly'))}, "
        f"Fills on filled bars: {_fmt_int(bh.get('fills_on_filled_bars'))}",
        "",
        f"{h_sub} Per-Config Metrics (L0, 1x Costs, with 2x/3x Return Sensitivity)",
        "",
        f"| Config | Role | Ret (1x) | Ret (2x) | Ret (3x) | Break-Even | Sharpe (daily) | Excess vs Vol-Matched B&H (ann.) | MDD (daily) | MDD (hourly) | Worst 30d | CVaR 5% | Boot 1y MDD (med / q95 / q99) | Avg Weight | Exposure | Turnover/Yr | Costs (% Init) | DSR (N={n_v4}) | DSR (N={n_proj}) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|",
    ]

    for item in res.get("configs") or []:
        rm = item.get("risk_metrics") or {}
        pm = item.get("portfolio_metrics_1x") or {}
        bm = rm.get("boot_mdd_1y") or {}
        cs = item.get("cost_sensitivity") or {}
        vs_bh = item.get("vs_buy_hold_vol_matched") or {}
        be = item.get("break_even") or {}
        if be.get("status") == "break_even":
            be_str = f"{_fmt_num(be.get('multiplier'))}x"
        elif be.get("status") == "above_max":
            be_str = f">{_fmt_num(be.get('m_max'))}x"
        elif be.get("status") == "unprofitable_at_zero_cost":
            be_str = "<=0x"
        else:
            be_str = "N/A"
        dsr = item.get("dsr") or {}
        dsr_v4 = (dsr.get("v4") or {}).get("dsr") if isinstance(dsr, dict) else None
        dsr_pr = (dsr.get("project") or {}).get("dsr") if isinstance(dsr, dict) else None
        boot_str = f"{_fmt_pct(bm.get('median'))} / {_fmt_pct(bm.get('q95'))} / {_fmt_pct(bm.get('q99'))}"

        lines.append(
            "| {cid} | {role} | {r1} | {r2} | {r3} | {be} | {shp} | {exc} | {mdd_d} | {mdd_h} | {w30} | {cvar} | {boot} | {aw} | {exp} | {to} | {cp} | {d1} | {d2} |".format(
                cid=item.get("config_id", ""),
                role=item.get("role", ""),
                r1=_fmt_pct((cs.get("1x") or {}).get("total_return")),
                r2=_fmt_pct((cs.get("2x") or {}).get("total_return")),
                r3=_fmt_pct((cs.get("3x") or {}).get("total_return")),
                be=be_str,
                shp=_fmt_num(rm.get("sharpe")),
                exc=_fmt_pct(vs_bh.get("ann_excess")),
                mdd_d=_fmt_pct(rm.get("max_drawdown")),
                mdd_h=_fmt_pct(pm.get("max_drawdown")),
                w30=_fmt_pct(rm.get("worst_30d")),
                cvar=_fmt_pct(rm.get("cvar_5")),
                boot=boot_str,
                aw=_fmt_pct(item.get("avg_weight")),
                exp=_fmt_pct(item.get("exposure")),
                to=_fmt_num(item.get("turnover_per_year")),
                cp=_fmt_pct(item.get("total_costs_pct")),
                d1=_fmt_num(dsr_v4, 3),
                d2=_fmt_num(dsr_pr, 3),
            )
        )

    # Gate h1-h4 table
    lines.extend(
        [
            "",
            f"{h_sub} Gate h1-h4 (L0, Hourly MDD for h2)",
            "",
            "| Config | h1 (Ret 1x > 0) | h2 (Hourly MDD >= B&H) | h3 (Ret 2x > 0) | h4 (Best Coin Share <= 70%) | Best Coin Share | Round Trips | Low Sample | Verdict |",
            "|---|---|---|---|---|---:|---:|---|---|",
        ]
    )
    for item in res.get("configs") or []:
        g = item.get("gate") or {}
        ch = g.get("checks") or {}
        lines.append(
            "| {cid} | {h1} | {h2} | {h3} | {h4} | {bcs} | {rt} | {lsw} | **{v}** |".format(
                cid=item.get("config_id", ""),
                h1=_fmt_bool(ch.get("h1")),
                h2=_fmt_bool(ch.get("h2")),
                h3=_fmt_bool(ch.get("h3")),
                h4=_fmt_bool(ch.get("h4")),
                bcs=_fmt_pct(g.get("best_coin_share")),
                rt=_fmt_int(g.get("num_trades")),
                lsw="YES" if g.get("low_sample_warning") else "NO",
                v=g.get("verdict", "N/A"),
            )
        )

    # Trade frequency & target/drift split table
    lines.extend(
        [
            "",
            f"{h_sub} Trade Frequency (q5: Sells + Rebalances per Coin-Year) and Target vs Drift Split (L0, 1x Costs)",
            "",
            "| Config | Max Trades/Coin-Yr | Max Coin | Total Sells | Total Rebalances | Rebal (Target) | Rebal (Drift) | Max Coin Target/Yr | Max Coin Drift/Yr | Fills on Filled Bars |",
            "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for item in res.get("configs") or []:
        ts = item.get("trade_stats") or {}
        tot = ts.get("totals") or {}
        max_sym = ts.get("max_trades_coin")
        max_pc = (ts.get("per_coin") or {}).get(max_sym, {}) if max_sym else {}
        lines.append(
            "| {cid} | {mtpy} | {mc} | {sells} | {reb} | {rt} | {rd} | {mct} | {mcd} | {fof} |".format(
                cid=item.get("config_id", ""),
                mtpy=_fmt_num(ts.get("max_trades_per_coin_year")),
                mc=max_sym or "N/A",
                sells=_fmt_int(tot.get("sells")),
                reb=_fmt_int(tot.get("rebalances")),
                rt=_fmt_int(tot.get("rebalances_target")),
                rd=_fmt_int(tot.get("rebalances_drift")),
                mct=_fmt_num(max_pc.get("target_per_year_q5")),
                mcd=_fmt_num(max_pc.get("drift_per_year_q5")),
                fof=_fmt_int(item.get("fills_on_filled_bars")),
            )
        )

    # Execution latency sensitivity table
    lines.extend(
        [
            "",
            f"{h_sub} Execution Latency Sensitivity (L0 vs L15 vs L30, 1x & 2x Costs)",
            "",
            "| Config | Latency | Ret (1x) | Delta Ret vs L0 | Ret (2x) | Sharpe (daily, 1x) | Delta Sharpe vs L0 | MDD (daily, 1x) | Delta MDD (daily) vs L0 | MDD (hourly, 1x) | L-Gate h1 | L-Gate h3 | Fills on Filled |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---:|",
        ]
    )
    for item in res.get("configs") or []:
        lat_map = item.get("latency") or {}
        for lat in res.get("latencies") or list(lat_map.keys()):
            ld = lat_map.get(lat)
            if not isinstance(ld, dict):
                continue
            g_ch = ((ld.get("gate") or {}).get("checks")) or {}
            lines.append(
                "| {cid} | {lat} | {r1} | {dr1} | {r2} | {sd} | {dsd} | {md} | {dmd} | {mh} | {h1} | {h3} | {fof} |".format(
                    cid=item.get("config_id", ""),
                    lat=lat,
                    r1=_fmt_pct(ld.get("total_return_1x")),
                    dr1=_fmt_pct(ld.get("delta_return_1x_vs_L0")),
                    r2=_fmt_pct(ld.get("total_return_2x")),
                    sd=_fmt_num(ld.get("sharpe_daily_1x")),
                    dsd=_fmt_num(ld.get("delta_sharpe_daily_1x_vs_L0")),
                    md=_fmt_pct(ld.get("max_drawdown_daily_1x")),
                    dmd=_fmt_pct(ld.get("delta_mdd_daily_1x_vs_L0")),
                    mh=_fmt_pct(ld.get("max_drawdown_hourly_1x")),
                    h1=_fmt_bool(g_ch.get("h1")),
                    h3=_fmt_bool(g_ch.get("h3")),
                    fof=_fmt_int(ld.get("fills_on_filled_bars")),
                )
            )

    # Implicit slippage diagnostic table (non-L0 latencies)
    non_l0_lats = [lat for lat in (res.get("latencies") or []) if lat != "L0"]
    if non_l0_lats:
        lines.extend(
            [
                "",
                f"{h_sub} Implicit Slippage Diagnostic (exec_open vs 1h open, 1x Costs)",
                "",
                "Positive adverse means worse than 1h open (buy/rebalance-up higher, sell/rebalance-down lower).",
                "",
                "| Config | Latency | Buy N | Buy Mean Abs | Buy Mean Adverse | Sell N | Sell Mean Abs | Sell Mean Adverse | All N | All Mean Abs | All Mean Adverse |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for item in res.get("configs") or []:
            lat_map = item.get("latency") or {}
            for lat in non_l0_lats:
                ld = lat_map.get(lat) or {}
                isl = ld.get("implicit_slippage") or {}
                b = isl.get("buy") or {}
                s = isl.get("sell") or {}
                a = isl.get("all") or {}
                lines.append(
                    "| {cid} | {lat} | {bn} | {ba} | {badv} | {sn} | {sa} | {sadv} | {an} | {aa} | {aadv} |".format(
                        cid=item.get("config_id", ""),
                        lat=lat,
                        bn=_fmt_int(b.get("n_trades")),
                        ba=_fmt_bps(b.get("mean_abs")),
                        badv=_fmt_bps(b.get("mean_adverse")),
                        sn=_fmt_int(s.get("n_trades")),
                        sa=_fmt_bps(s.get("mean_abs")),
                        sadv=_fmt_bps(s.get("mean_adverse")),
                        an=_fmt_int(a.get("n_trades")),
                        aa=_fmt_bps(a.get("mean_abs")),
                        aadv=_fmt_bps(a.get("mean_adverse")),
                    )
                )

    # Yearly performance table
    lines.extend(
        [
            "",
            f"{h_sub} Yearly Performance (L0, 1x Costs, Within-Year Hourly MDD)",
            "",
            "| Config | Year | Return | Within-Year MDD (hourly) | Round Trips |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for item in res.get("configs") or []:
        for yr_row in item.get("yearly") or []:
            lines.append(
                "| {cid} | {yr} | {ret} | {mdd} | {nt} |".format(
                    cid=item.get("config_id", ""),
                    yr=_fmt_int(yr_row.get("year")),
                    ret=_fmt_pct(yr_row.get("return")),
                    mdd=_fmt_pct(yr_row.get("max_drawdown")),
                    nt=_fmt_int(yr_row.get("num_trades")),
                )
            )

    lines.append("")
    return lines


def _render_verdict_sections(verd: dict[str, Any]) -> list[str]:
    lines: list[str] = [
        "## SPEC 21.6 Criteria Verdict (Train + Validation)",
        "",
        f"> {verd.get('note', '')}",
        "",
        f"- **Summary:** {verd.get('summary', 'N/A')}",
        f"- **Eligible configs:** `{verd.get('eligible_configs', [])}`",
        "",
        "| Config | q1 (Gate both) | q2 (Val Daily Sharpe >= donchian_v21, 1x & 2x) | q3 (Val Daily MDD >= donchian_v21) | q4 (L15 h1 & h3 both) | q5 (Max Trades/Coin-Yr <= limit both) | q1-q5 | E1 vs E0 | Eligible |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for cid, entry in (verd.get("per_config") or {}).items():
        ch = entry.get("checks") or {}
        e1_str = "N/A" if entry.get("e1_vs_e0_passed") is None else _fmt_bool(entry.get("e1_vs_e0_passed"))
        lines.append(
            "| {cid} | {q1} | {q2} | {q3} | {q4} | {q5} | {qa} | {e1} | **{elig}** |".format(
                cid=cid,
                q1=_fmt_bool(ch.get("q1")),
                q2=_fmt_bool(ch.get("q2")),
                q3=_fmt_bool(ch.get("q3")),
                q4=_fmt_bool(ch.get("q4")),
                q5=_fmt_bool(ch.get("q5")),
                qa=_fmt_bool(entry.get("q_all_passed")),
                e1=e1_str,
                elig="YES" if entry.get("eligible") else "NO",
            )
        )

    e1_block = verd.get("e1_vs_e0")
    if isinstance(e1_block, dict):
        th = e1_block.get("thresholds") or {}
        pos_key = _cost_mult_key(float(th.get("cost_mult_positive", 2.0)))
        lines.extend(
            [
                "",
                "## E1 vs E0 Adaptive Sizing Verdict (SPEC 19.4 / 21.6, Daily Metrics)",
                "",
                f"Thresholds (required on BOTH Train and Validation): "
                f"relative daily MDD reduction >= {_fmt_pct(th.get('mdd_rel_reduction_min'))}, "
                f"daily Sharpe drop <= {_fmt_num(th.get('sharpe_drop_max'))}, "
                f"net return at {pos_key} costs > 0. "
                f"Overall E1 vs E0: **{_fmt_bool(e1_block.get('passed'))}**.",
                "",
                f"| Split | E0 MDD (daily) | E1 MDD (daily) | MDD Rel Reduction | E0 Sharpe (daily) | E1 Sharpe (daily) | Sharpe Drop | E1 Ret ({pos_key}) | Split Status |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---|",
            ]
        )
        for sp_name in ("train", "validation"):
            sp = (e1_block.get("splits") or {}).get(sp_name)
            if not isinstance(sp, dict):
                continue
            lines.append(
                "| {sp} | {m0} | {m1} | {mr} | {s0} | {s1} | {sd} | {rp} | **{st}** |".format(
                    sp=sp_name,
                    m0=_fmt_pct(sp.get("mdd_e0_daily")),
                    m1=_fmt_pct(sp.get("mdd_e1_daily")),
                    mr=_fmt_pct(sp.get("mdd_rel_reduction")),
                    s0=_fmt_num(sp.get("sharpe_e0_daily")),
                    s1=_fmt_num(sp.get("sharpe_e1_daily")),
                    sd=_fmt_num(sp.get("sharpe_drop")),
                    rp=_fmt_pct(sp.get("ret_pos")),
                    st=_fmt_bool(sp.get("pass_split")),
                )
            )
    lines.append("")
    return lines


def render_markdown(result: dict[str, Any]) -> str:
    """Render v4 single-split or combined (train + validation + verdict) report as Markdown."""
    split_mode = str(result.get("split", "unknown"))
    ref = result["train"] if split_mode == "both" else result

    git_commit = ref.get("git_commit") or "unknown"
    git_dirty = ref.get("git_dirty")
    dirty_str = "unknown" if git_dirty is None else ("true" if git_dirty else "false")
    ens = ref.get("ensemble") or {}
    sig = ref.get("sigma") or {}
    nt = ref.get("n_trials") or {}

    lines: list[str] = [
        f"# v4 Evaluation — `{split_mode}` (SPEC 21)",
        "",
        "> Diagnostics on already-seen data; holdout never run.",
        "",
        f"- **Timestamp (UTC):** {result.get('timestamp_utc', ref.get('timestamp_utc', 'N/A'))}",
        f"- **Split:** `{split_mode}`",
        f"- **Base config:** `{ref.get('base_config_path', 'N/A')}`",
        f"- **v4 config:** `{ref.get('v4_config_path') or 'N/A'}`",
        f"- **v4 config SHA-256 (LF-normalised):** `{ref.get('v4_config_sha256') or 'N/A'}`",
        f"- **Git commit:** `{git_commit}` (dirty: `{dirty_str}`)",
        f"- **Ensemble:** `windows_days = {ens.get('windows_days')}`, `exit_ratio = {ens.get('exit_ratio')}`, `band = {ref.get('band')}`",
        f"- **15m Sigma:** `interval = {sig.get('interval')}`, `half_life_bars = {sig.get('half_life_bars')}`, `star_window_days = {sig.get('star_window_days')}`, `star_min_valid_days = {sig.get('star_min_valid_days')}`",
        f"- **Trial counts for DSR (analytic var_sr = 1/T):** `N_v4 = {nt.get('v4')}`, `N_project = {nt.get('project')}`",
        f"- **Bootstrap:** `seed = {ref.get('seed')}`, `n_boot = {ref.get('n_boot')}`, `mean_block = {ref.get('mean_block')}`",
        "",
        "**Methodology & Metric Conventions:**",
        "- `q2`, `q3`, and `E1 vs E0` use **daily** metrics from `risk.risk_metrics` (daily Sharpe `sqrt(365)` and daily-close MDD).",
        "- Gate `h1-h4` uses `portfolio_metrics` (**hourly** MDD for `h2`), matching `cli.py` and `forward.py`.",
        "- All tables label **MDD (daily)** vs **MDD (hourly)** explicitly. Drawdowns, Worst 30d, and CVaR 5% are negative numbers.",
        "- Filled-bar rule (SPEC 21.2): no trades fill on gap-filled 1h bars (or unfillable 15m latency hours) for E0, E1, baselines, or buy & hold.",
        "",
    ]

    if split_mode == "both":
        if "verdict" in result and isinstance(result["verdict"], dict):
            lines.extend(_render_verdict_sections(result["verdict"]))
        lines.extend(_render_split_sections(result["train"], heading_level=2))
        lines.extend(_render_split_sections(result["validation"], heading_level=2))
    else:
        lines.extend(_render_split_sections(result, heading_level=2))

    return "\n".join(lines)


def render_holdout_markdown(result: dict[str, Any]) -> str:
    """Render one-shot soft holdout report (SPEC 21.8 B4)."""
    config_id = str(result.get("config_id", "unknown"))
    git_commit = result.get("git_commit") or "unknown"
    git_dirty = result.get("git_dirty")
    dirty_str = "unknown" if git_dirty is None else ("true" if git_dirty else "false")
    item = result.get("result") or {}
    bh = result.get("buy_hold") or {}
    g = result.get("gate") or item.get("gate") or {}
    ch = g.get("checks") or {}
    rm = item.get("risk_metrics") or {}
    pm = item.get("portfolio_metrics_1x") or {}
    cs = item.get("cost_sensitivity") or {}
    ts = item.get("trade_stats") or {}
    tot = ts.get("totals") or {}
    dsr = item.get("dsr") or {}
    nt = result.get("n_trials") or {"v4": 2, "project": 150}

    lines: list[str] = [
        f"# v4 Soft Holdout Report — `{config_id}` (Holdout soft, run once, SPEC 21.8 B4)",
        "",
        "> Holdout soft, run once, SPEC 21.8 B4. Passing the h1-h4 gate means 'not eliminated yet', not evidence.",
        "",
        f"- **Timestamp (UTC):** {result.get('timestamp_utc', 'N/A')}",
        f"- **Config ID:** `{config_id}`",
        f"- **Lock key:** `{result.get('lock_key', 'N/A')}`",
        f"- **Holdout end:** `{result.get('holdout_end', 'N/A')}`",
        f"- **Base config:** `{result.get('base_config_path', 'N/A')}`",
        f"- **v4 config:** `{result.get('v4_config_path') or 'N/A'}`",
        f"- **v4 config SHA-256 (LF-normalised):** `{result.get('v4_config_sha256') or 'N/A'}`",
        f"- **Combined config SHA-256 (lock):** `{result.get('combined_config_sha256') or 'N/A'}`",
        f"- **Git commit:** `{git_commit}` (dirty: `{dirty_str}`)",
        f"- **Buy & hold reference (holdout, L0, 1x costs):** Total Return {_fmt_pct(bh.get('total_return'))}, Daily Sharpe {_fmt_num(bh.get('sharpe_daily'))}, MDD (daily) {_fmt_pct(bh.get('max_drawdown_daily'))}, MDD (hourly) {_fmt_pct(bh.get('max_drawdown_hourly'))}",
        "",
        "## Holdout Gate h1-h4 (L0, Hourly MDD for h2)",
        "",
        "| Config | h1 (Ret 1x > 0) | h2 (Hourly MDD >= B&H) | h3 (Ret 2x > 0) | h4 (Best Coin Share <= 70%) | Best Coin Share | Round Trips | Low Sample | Verdict |",
        "|---|---|---|---|---|---:|---:|---|---|",
        "| {cid} | {h1} | {h2} | {h3} | {h4} | {bcs} | {rt} | {lsw} | **{v}** |".format(
            cid=config_id,
            h1=_fmt_bool(ch.get("h1")),
            h2=_fmt_bool(ch.get("h2")),
            h3=_fmt_bool(ch.get("h3")),
            h4=_fmt_bool(ch.get("h4")),
            bcs=_fmt_pct(g.get("best_coin_share")),
            rt=_fmt_int(g.get("num_trades")),
            lsw="YES" if g.get("low_sample_warning") else "NO",
            v=g.get("verdict", "N/A"),
        ),
        "",
        "## Summary Metrics (L0, 1x Costs, Daily vs Hourly MDD Labeled)",
        "",
        f"| Config | Ret (1x) | Ret (2x) | Ret (3x) | Sharpe (daily) | MDD (daily) | MDD (hourly) | Avg Weight | Exposure | Turnover/Yr | Costs (% Init) | Max Trades/Coin-Yr (q5) | Rebal Target / Drift | DSR (N={nt.get('v4')}) | DSR (N={nt.get('project')}) | Fills on Filled |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|",
        "| {cid} | {r1} | {r2} | {r3} | {sd} | {md} | {mh} | {aw} | {exp} | {to} | {cp} | {mtpy} | {rtd} | {d1} | {d2} | {fof} |".format(
            cid=config_id,
            r1=_fmt_pct((cs.get("1x") or {}).get("total_return")),
            r2=_fmt_pct((cs.get("2x") or {}).get("total_return")),
            r3=_fmt_pct((cs.get("3x") or {}).get("total_return")),
            sd=_fmt_num(rm.get("sharpe")),
            md=_fmt_pct(rm.get("max_drawdown")),
            mh=_fmt_pct(pm.get("max_drawdown")),
            aw=_fmt_pct(item.get("avg_weight")),
            exp=_fmt_pct(item.get("exposure")),
            to=_fmt_num(item.get("turnover_per_year")),
            cp=_fmt_pct(item.get("total_costs_pct")),
            mtpy=_fmt_num(ts.get("max_trades_per_coin_year")),
            rtd=f"{_fmt_int(tot.get('rebalances_target'))} / {_fmt_int(tot.get('rebalances_drift'))}",
            d1=_fmt_num((dsr.get("v4") or {}).get("dsr"), 3),
            d2=_fmt_num((dsr.get("project") or {}).get("dsr"), 3),
            fof=_fmt_int(item.get("fills_on_filled_bars")),
        ),
        "",
        "## Data Coverage (1h and 15m Holdout Slices)",
        "",
        "| Key | Split First Date | Split Last Date | Split Bars | SHA-256 (prefix) | Split SHA-256 (prefix) |",
        "|---|---|---|---:|---|---|",
    ]
    for key, info in (result.get("data_manifest") or {}).items():
        lines.append(
            f"| {key} | {info.get('split_first_date', 'N/A')} | {info.get('split_last_date', 'N/A')} | "
            f"{_fmt_int(info.get('split_rows'))} | `{str(info.get('sha256') or '')[:12]}` | "
            f"`{str(info.get('split_sha256') or '')[:12]}` |"
        )
    lines.append("")
    return "\n".join(lines)
