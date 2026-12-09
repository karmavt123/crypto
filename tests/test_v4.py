"""Offline tests for SPEC section 21 (v4: 15m sigma, latency L0/L15/L30, ensemble E0/E1, holdout lock)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any
import warnings

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import cli, data, engine, engine_frac, report, risk, v4
from crypto_bt.strategies import donchian

SYMBOLS = ["SYMAUSDT", "SYMBUSDT"]


def _make_15m_and_1h(
    start_iso: str,
    n_hours: int,
    seed: int,
    base_price: float = 100.0,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Create aligned, validated synthetic 15m and 1h OHLCV DataFrames with varying volatility."""
    rng = np.random.default_rng(seed)
    n_15m = 4 * n_hours
    idx_15m = pd.date_range(start_iso, periods=n_15m, freq="15min", tz="UTC")
    t = np.arange(n_15m, dtype=np.float64)

    # Multi-day swings plus slow volatility regime variation so adaptive overlay activates.
    vol_scale = 0.0025 * (1.0 + 0.65 * np.sin(2.0 * np.pi * t / 640.0))
    step_ret = 0.0008 * np.sin(2.0 * np.pi * t / 288.0) + rng.normal(0.00004, vol_scale)
    close_15m = base_price * np.exp(np.cumsum(step_ret))
    open_15m = np.empty_like(close_15m)
    open_15m[0] = base_price
    open_15m[1:] = close_15m[:-1]

    spread = rng.uniform(0.0003, 0.0025, size=n_15m)
    high_15m = np.maximum(open_15m, close_15m) * (1.0 + spread)
    low_15m = np.minimum(open_15m, close_15m) * (1.0 - spread)
    vol_15m = rng.uniform(15.0, 150.0, size=n_15m)
    qvol_15m = vol_15m * close_15m
    trades_15m = rng.integers(5, 120, size=n_15m, dtype=np.int64)

    df_15m = pd.DataFrame(
        {
            "open": open_15m.astype("float64"),
            "high": high_15m.astype("float64"),
            "low": low_15m.astype("float64"),
            "close": close_15m.astype("float64"),
            "volume": vol_15m.astype("float64"),
            "quote_volume": qvol_15m.astype("float64"),
            "trades": trades_15m,
            "filled": np.zeros(n_15m, dtype=np.bool_),
        },
        index=idx_15m,
    )
    df_15m.index.name = "open_time"
    data.validate(df_15m, interval="15m")

    idx_1h = pd.date_range(start_iso, periods=n_hours, freq="1h", tz="UTC")
    df_1h = pd.DataFrame(
        {
            "open": open_15m.reshape(n_hours, 4)[:, 0].astype("float64"),
            "high": high_15m.reshape(n_hours, 4).max(axis=1).astype("float64"),
            "low": low_15m.reshape(n_hours, 4).min(axis=1).astype("float64"),
            "close": close_15m.reshape(n_hours, 4)[:, 3].astype("float64"),
            "volume": vol_15m.reshape(n_hours, 4).sum(axis=1).astype("float64"),
            "quote_volume": qvol_15m.reshape(n_hours, 4).sum(axis=1).astype("float64"),
            "trades": trades_15m.reshape(n_hours, 4).sum(axis=1).astype("int64"),
            "filled": np.zeros(n_hours, dtype=np.bool_),
        },
        index=idx_1h,
    )
    df_1h.index.name = "open_time"
    data.validate(df_1h, interval="1h")
    return df_15m, df_1h


def _mark_filled_hours(
    df_15m: pd.DataFrame,
    df_1h: pd.DataFrame,
    hour_indices: list[int],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return copies with the given 1h bars (and their 4 constituent 15m bars) gap-filled."""
    out_15m = df_15m.copy()
    out_1h = df_1h.copy()
    for h in sorted(hour_indices):
        assert h >= 1
        prev_c = float(out_1h["close"].iloc[h - 1])
        ts_1h = out_1h.index[h]
        out_1h.loc[ts_1h, ["open", "high", "low", "close"]] = prev_c
        out_1h.loc[ts_1h, ["volume", "quote_volume"]] = 0.0
        out_1h.loc[ts_1h, "trades"] = 0
        out_1h.loc[ts_1h, "filled"] = True
        for k in range(4):
            ts_15 = out_15m.index[4 * h + k]
            out_15m.loc[ts_15, ["open", "high", "low", "close"]] = prev_c
            out_15m.loc[ts_15, ["volume", "quote_volume"]] = 0.0
            out_15m.loc[ts_15, "trades"] = 0
            out_15m.loc[ts_15, "filled"] = True
    data.validate(out_15m, interval="15m")
    data.validate(out_1h, interval="1h")
    return out_15m, out_1h


def _make_base_cfg(
    symbols: list[str] | None = None,
    train_end: str = "2024-01-31",
    validation_end: str = "2024-02-20",
    holdout_end: str | None = None,
) -> dict[str, Any]:
    split_cfg: dict[str, Any] = {
        "train_end": train_end,
        "validation_end": validation_end,
        "final_split": "holdout",
    }
    if holdout_end is not None:
        split_cfg["holdout_end"] = holdout_end
    return {
        "market": {
            "symbols": list(SYMBOLS if symbols is None else symbols),
            "interval": "1h",
        },
        "costs": {
            "fee_per_side": 0.001,
            "slippage_per_side": 0.0005,
        },
        "capital": {
            "initial_usdt": 1000.0,
        },
        "split": split_cfg,
    }


def _make_v4_cfg(
    base_config_path: str | Path,
    *,
    windows_days: list[int] | None = None,
    exit_ratio: float = 0.5,
    band: float = 0.1,
    half_life_bars: int = 16,
    star_window_days: int = 10,
    star_min_valid_days: int = 5,
    configs: list[str] | None = None,
    latency: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "base_config": str(base_config_path),
        "ensemble": {
            "windows_days": [1, 2, 3, 4, 5, 6] if windows_days is None else list(windows_days),
            "exit_ratio": exit_ratio,
        },
        "band": band,
        "sigma": {
            "interval": "15m",
            "half_life_bars": half_life_bars,
            "star_window_days": star_window_days,
            "star_min_valid_days": star_min_valid_days,
        },
        "configs": ["E0", "E1"] if configs is None else list(configs),
        "latency": ["L0", "L15", "L30"] if latency is None else list(latency),
        "baselines": [
            {
                "id": "donchian_v21",
                "strategy": "donchian",
                "params": {"n_entry": 48, "n_exit": 24, "band": 0.0},
            },
            {
                "id": "sma_v21",
                "strategy": "sma_cross",
                "params": {"fast": 12, "slow": 48, "band": 0.01},
            },
        ],
        "criteria": {
            "max_trades_per_coin_year": 60,
            "e1_vs_e0": {
                "mdd_rel_reduction_min": 0.20,
                "sharpe_drop_max": 0.10,
                "cost_mult_positive": 2,
            },
        },
        "n_trials": {
            "v4": 2,
            "project": 150,
        },
    }


def _write_yaml(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return path


def _write_dual_parquets(
    data_dir: Path,
    dfs_1h: dict[str, pd.DataFrame],
    dfs_15m: dict[str, pd.DataFrame],
) -> tuple[
    dict[str, tuple[pd.DataFrame, Path, str]],
    dict[str, tuple[pd.DataFrame, Path, str]],
]:
    proc = data_dir / "processed"
    proc.mkdir(parents=True, exist_ok=True)
    loaded_1h: dict[str, tuple[pd.DataFrame, Path, str]] = {}
    loaded_15m: dict[str, tuple[pd.DataFrame, Path, str]] = {}
    for sym, df in dfs_1h.items():
        p = proc / f"{sym}_1h.parquet"
        df.to_parquet(p)
        loaded_1h[sym] = (df, p, data.file_sha256(p))
    for sym, df in dfs_15m.items():
        p = proc / f"{sym}_15m.parquet"
        df.to_parquet(p)
        loaded_15m[sym] = (df, p, data.file_sha256(p))
    return loaded_1h, loaded_15m


def _make_simple_df(
    start_iso: str,
    opens: list[float],
    closes: list[float],
    freq: str = "1h",
    filled: list[bool] | None = None,
) -> pd.DataFrame:
    n = len(opens)
    assert len(closes) == n
    o = np.asarray(opens, dtype=np.float64)
    c = np.asarray(closes, dtype=np.float64)
    hi = np.maximum(o, c)
    lo = np.minimum(o, c)
    fl = np.zeros(n, dtype=np.bool_) if filled is None else np.asarray(filled, dtype=np.bool_)
    vol = np.where(fl, 0.0, 100.0)
    idx = pd.date_range(start_iso, periods=n, freq=freq, tz="UTC")
    df = pd.DataFrame(
        {
            "open": o,
            "high": hi,
            "low": lo,
            "close": c,
            "volume": vol,
            "quote_volume": vol * c,
            "trades": np.where(fl, 0, 10).astype(np.int64),
            "filled": fl,
        },
        index=idx,
    )
    df.index.name = "open_time"
    return df


def _prepared_from_dfs(dfs_1h: dict[str, pd.DataFrame]) -> dict[str, dict[str, Any]]:
    return {
        sym: {
            "df": df,
            "path": Path(f"<memory:{sym}_1h>"),
            "sha": "",
            "warmup_df": df,
            "split_df": df,
        }
        for sym, df in dfs_1h.items()
    }


# 1. No look-ahead: truncating after t leaves e_t, sigma_hat_t, sigma_star_t, w_t unchanged
#    (including 15m granularity at 1st and 4th 15m bar of an hour: H+00m and H+45m).
def test_no_lookahead_1h_and_15m_boundaries() -> None:
    df_15m, df_1h = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=480, seed=17)
    windows = [1, 2, 4]
    hl = 16
    star_win = 10
    star_min = 4

    full_e = v4.ensemble_weight(df_1h, windows_days=windows, exit_ratio=0.5)
    full_sig15 = v4.sigma_hat_15m(df_15m, half_life_bars=hl)
    full_sig_h = v4.hourly_sigma(full_sig15, df_1h.index)
    full_star = v4.sigma_star(full_sig_h, window_days=star_win, min_valid_days=star_min)
    full_w = v4.adaptive_overlay_weights(full_e, full_sig_h, full_star)

    # Sanity check: warm-up completed well before end of series.
    assert full_sig_h.iloc[10:].notna().all()
    assert full_star.iloc[150:].notna().all()

    # Cut points span pre/at/post EWMA warm-up, ensemble warm-up, sigma_star warm-up, steady state.
    for cut_h in (3, 4, 24, 98, 99, 100, 200, 350):
        sub_1h = df_1h.iloc[: cut_h + 1]
        t_e = v4.ensemble_weight(sub_1h, windows_days=windows, exit_ratio=0.5)
        pd.testing.assert_series_equal(t_e, full_e.iloc[: cut_h + 1])

        # 4th 15m bar of hour cut_h (H + 45m): unchanged up to and including hour cut_h.
        n15_end = 4 * (cut_h + 1)
        t_sig15_45 = v4.sigma_hat_15m(df_15m.iloc[:n15_end], half_life_bars=hl)
        pd.testing.assert_series_equal(t_sig15_45, full_sig15.iloc[:n15_end])
        t_sig_h_45 = v4.hourly_sigma(t_sig15_45, sub_1h.index)
        pd.testing.assert_series_equal(t_sig_h_45, full_sig_h.iloc[: cut_h + 1])
        t_star_45 = v4.sigma_star(t_sig_h_45, window_days=star_win, min_valid_days=star_min)
        pd.testing.assert_series_equal(t_star_45, full_star.iloc[: cut_h + 1])
        t_w_45 = v4.adaptive_overlay_weights(t_e, t_sig_h_45, t_star_45)
        pd.testing.assert_series_equal(t_w_45, full_w.iloc[: cut_h + 1])

        # 1st 15m bar of hour cut_h (H + 00m): hourly sigma at H is NaN, earlier hours unchanged.
        n15_start = 4 * cut_h + 1
        t_sig15_00 = v4.sigma_hat_15m(df_15m.iloc[:n15_start], half_life_bars=hl)
        pd.testing.assert_series_equal(t_sig15_00, full_sig15.iloc[:n15_start])
        t_sig_h_00 = v4.hourly_sigma(t_sig15_00, sub_1h.index)
        assert math.isnan(float(t_sig_h_00.iloc[cut_h]))
        pd.testing.assert_series_equal(t_sig_h_00.iloc[:cut_h], full_sig_h.iloc[:cut_h])
        t_star_00 = v4.sigma_star(t_sig_h_00, window_days=star_win, min_valid_days=star_min)
        pd.testing.assert_series_equal(t_star_00.iloc[:cut_h], full_star.iloc[:cut_h])
        t_w_00 = v4.adaptive_overlay_weights(t_e, t_sig_h_00, t_star_00)
        pd.testing.assert_series_equal(t_w_00.iloc[:cut_h], full_w.iloc[:cut_h])
        assert float(t_w_00.iloc[cut_h]) == float(t_e.iloc[cut_h])

    # Mid-hour cut (H + 15m) also leaves hour H hourly_sigma as NaN and prior hours unchanged.
    cut_mid = 200
    t_sig15_15 = v4.sigma_hat_15m(df_15m.iloc[: 4 * cut_mid + 2], half_life_bars=hl)
    t_sig_h_15 = v4.hourly_sigma(t_sig15_15, df_1h.index[: cut_mid + 1])
    assert math.isnan(float(t_sig_h_15.iloc[cut_mid]))
    pd.testing.assert_series_equal(t_sig_h_15.iloc[:cut_mid], full_sig_h.iloc[:cut_mid])


# 2. Ensemble with K=1 equals single Donchian via engine.run exactly; K=6 takes only j/6 values
#    and sub-signals stay 0 until enough history exists.
def test_ensemble_k1_equals_donchian_and_k6_levels_and_warmup() -> None:
    _, df_1h = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=720, seed=23)

    # K = 1 exact match against donchian.signals + engine.run.
    w_k1 = v4.ensemble_weight(df_1h, windows_days=[2], exit_ratio=0.5)
    sig_d = donchian.signals(df_1h, n_entry=48, n_exit=24, band=0.0)
    assert np.array_equal(w_k1.to_numpy(), sig_d.to_numpy(dtype=np.float64))

    open_arr = df_1h["open"].to_numpy()
    close_arr = df_1h["close"].to_numpy()
    eq_ref, trades_ref = engine.run(
        open_arr, close_arr, sig_d.to_numpy(), fee=0.001, slippage=0.0005, initial=1000.0
    )
    eq_frac, trades_frac, _ = engine_frac.run_weights(
        open_arr, close_arr, w_k1.to_numpy(), fee=0.001, slippage=0.0005, initial=1000.0, band=0.0
    )
    assert np.array_equal(eq_frac, eq_ref)
    assert trades_frac == trades_ref

    # K = 1 through v4.run_portfolio (L0, no filled bars, band=0) matches cli.backtest exactly.
    base_cfg = _make_base_cfg(symbols=[SYMBOLS[0]], train_end="2024-01-31", validation_end="2024-02-15")
    loaded = {SYMBOLS[0]: (df_1h, Path("<mem>"), "")}
    bt_res = cli.backtest(
        "donchian", {"n_entry": 48, "n_exit": 24, "band": 0.0}, base_cfg, "train", loaded_data=loaded
    )
    prepared = _prepared_from_dfs({SYMBOLS[0]: df_1h})
    eo_l0 = {SYMBOLS[0]: v4.exec_open(None, df_1h, "L0")}
    v4_res = v4.run_portfolio(
        base_cfg, prepared, {SYMBOLS[0]: w_k1}, band=0.0, cost_mult=1.0, exec_open_map=eo_l0
    )
    pd.testing.assert_series_equal(v4_res["portfolio_equity"], bt_res["portfolio_equity"])
    assert v4_res["portfolio_metrics"] == bt_res["portfolio_metrics"]
    stripped = [{k: v for k, v in tr.items() if k != "cause"} for tr in v4_res["symbol_trades"][SYMBOLS[0]]]
    assert stripped == bt_res["symbol_trades"][SYMBOLS[0]]

    # K = 6 weights only in {0, 1/6, 2/6, 3/6, 4/6, 5/6, 1}.
    windows_6 = [1, 2, 3, 4, 5, 6]
    w_k6 = v4.ensemble_weight(df_1h, windows_days=windows_6, exit_ratio=0.5)
    allowed = np.arange(7, dtype=np.float64) / 6.0
    vals = w_k6.to_numpy()
    assert np.all(np.min(np.abs(vals[:, None] - allowed[None, :]), axis=1) < 1e-12)

    # Monotonically rising series: each sub-signal stays 0 until n_entry = 24*d bars exist, then turns 1.
    n_up = 200
    up_idx = pd.date_range("2024-01-01T00:00:00Z", periods=n_up, freq="1h", tz="UTC")
    up_close = 100.0 * (1.001 ** np.arange(n_up, dtype=np.float64))
    up_df = pd.DataFrame(
        {
            "open": up_close,
            "high": up_close * 1.0001,
            "low": up_close * 0.9999,
            "close": up_close,
            "volume": np.full(n_up, 100.0),
            "filled": np.zeros(n_up, dtype=np.bool_),
        },
        index=up_idx,
    )
    w_up = v4.ensemble_weight(up_df, windows_days=windows_6, exit_ratio=0.5)
    expected_steps = np.zeros(n_up, dtype=np.float64)
    for d in windows_6:
        expected_steps[24 * d :] += 1.0 / 6.0
    np.testing.assert_allclose(w_up.to_numpy(), expected_steps, rtol=0.0, atol=1e-12)


# 3. Warm-up: sigma_star requires min_valid_days AFTER EWMA warm-up; factor is 1.0 before that
#    and on NaN / <=0 sigma with zero RuntimeWarnings.
def test_warmup_sigma_star_and_adaptive_overlay_no_warnings() -> None:
    df_15m, df_1h = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=360, seed=31)
    hl = 48  # 12 hours of 15m bars -> first valid sig15 at 15m index 48 (hour 12, 12:00)
    star_win = 10
    star_min = 5  # 120 valid hourly observations -> first valid sigma_star at hour 12 + 120 - 1 = 131

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        sig15 = v4.sigma_hat_15m(df_15m, half_life_bars=hl)
        sig_h = v4.hourly_sigma(sig15, df_1h.index)
        sig_s = v4.sigma_star(sig_h, window_days=star_win, min_valid_days=star_min)
        e_w = v4.ensemble_weight(df_1h, windows_days=[1, 2], exit_ratio=0.5)
        w = v4.adaptive_overlay_weights(e_w, sig_h, sig_s)

    assert sig15.iloc[:48].isna().all()
    assert sig15.iloc[48:].notna().all()
    assert sig_h.iloc[:12].isna().all()
    assert sig_h.iloc[12:].notna().all()
    assert sig_s.iloc[:131].isna().all()
    assert sig_s.iloc[131:].notna().all()

    # Before 180 (here 5) valid days of sigma_hat, overlay factor is 1.0 so w == e exactly.
    pd.testing.assert_series_equal(w.iloc[:131], e_w.iloc[:131], check_names=False)
    assert (w >= 0.0).all() and (w <= 1.0).all()
    assert (w <= e_w + 1e-12).all()

    # Hand-crafted edge cases: NaN, 0, negative sigma_hat/sigma_star, no leverage when star > hat.
    idx = pd.date_range("2024-01-01T00:00:00Z", periods=9, freq="1h", tz="UTC")
    e_hand = pd.Series([0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 1.0, 0.5, 0.0], index=idx)
    hat_hand = pd.Series([np.nan, 0.0, -0.1, 0.4, 0.5, 1.0, 2.0, 0.5, 2.0], index=idx)
    star_hand = pd.Series([0.5, 0.5, 0.5, np.nan, 0.0, 0.5, 0.5, 1.0, 0.5], index=idx)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        w_hand = v4.adaptive_overlay_weights(e_hand, hat_hand, star_hand)
    expected_hand = np.array([0.5, 0.5, 0.5, 0.5, 0.5, 0.25, 0.25, 0.5, 0.0], dtype=np.float64)
    np.testing.assert_allclose(w_hand.to_numpy(), expected_hand, rtol=0.0, atol=1e-12)


# 4. Filled bars excluded from sigma_hat_15m and match a hand-computed ignore_na=True EWMA.
def test_sigma_hat_15m_excludes_filled_and_matches_hand_ewma() -> None:
    closes = [100.0, 102.0, 102.0, 105.0, 103.0, 106.0, 108.0, 108.0, 108.0, 110.0, 112.0, 109.0]
    filled = [False, False, True, False, False, False, False, True, True, False, False, False]
    m15 = _make_simple_df("2024-01-01T00:00:00Z", opens=closes, closes=closes, freq="15min", filled=filled)

    hl = 3
    ppy = v4.PERIODS_PER_YEAR_15M
    alpha = 1.0 - math.exp(-math.log(2.0) / float(hl))

    # Hand-compute ignore_na=True, adjust=False, min_periods=hl EWMA over returns not touching filled bars.
    expected = np.full(len(closes), np.nan, dtype=np.float64)
    state: float | None = None
    real_count = 0
    for i in range(len(closes)):
        valid = i > 0 and (not filled[i]) and (not filled[i - 1])
        if valid:
            r_i = (closes[i] - closes[i - 1]) / closes[i - 1]
            x = r_i * r_i
            state = x if state is None else (1.0 - alpha) * state + alpha * x
            real_count += 1
        if real_count >= hl and state is not None:
            expected[i] = math.sqrt(state) * math.sqrt(ppy)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        got = v4.sigma_hat_15m(m15, half_life_bars=hl, periods_per_year=ppy)

    # First 5 bars (indices 0..4) have < 3 valid returns because bars 2 & 3 touch filled bar 2.
    assert np.isnan(got.iloc[:5]).all()
    assert np.isnan(expected[:5]).all()
    np.testing.assert_allclose(got.iloc[5:].to_numpy(), expected[5:], rtol=1e-12, atol=1e-12)
    # Carried forward unchanged across filled gap (7, 8) and first post-gap bar touching filled (9).
    assert got.iloc[7] == got.iloc[6]
    assert got.iloc[8] == got.iloc[6]
    assert got.iloc[9] == got.iloc[6]
    assert got.iloc[10] != got.iloc[6]

    # Perturbing close values on filled bars must not change sigma_hat_15m at any bar.
    m15_perturbed = m15.copy()
    m15_perturbed.loc[m15_perturbed["filled"], "close"] = 999.0
    got_perturbed = v4.sigma_hat_15m(m15_perturbed, half_life_bars=hl, periods_per_year=ppy)
    pd.testing.assert_series_equal(got_perturbed, got)


# 5. No fills on filled bars (entries, exits, multi-bar gaps with updated target; fills_on_filled_bars == 0).
def test_no_fills_on_filled_bars_entry_exit_and_multi_gap() -> None:
    n_h = 12
    idx_1h = pd.date_range("2024-01-01T00:00:00Z", periods=n_h, freq="1h", tz="UTC")
    idx_15m = pd.date_range("2024-01-01T00:00:00Z", periods=4 * n_h, freq="15min", tz="UTC")

    # Distinct 15m opens per hour/slot: 100 + 2*h + 0.25*k.
    open_15m = np.array([100.0 + 2.0 * h + 0.25 * k for h in range(n_h) for k in range(4)], dtype=np.float64)
    close_15m = open_15m + 0.1
    open_1h = open_15m.reshape(n_h, 4)[:, 0]
    close_1h = close_15m.reshape(n_h, 4)[:, 3]

    df_15m = pd.DataFrame(
        {
            "open": open_15m,
            "high": np.maximum(open_15m, close_15m),
            "low": np.minimum(open_15m, close_15m),
            "close": close_15m,
            "volume": np.full(4 * n_h, 50.0),
            "quote_volume": 50.0 * close_15m,
            "trades": np.full(4 * n_h, 10, dtype=np.int64),
            "filled": np.zeros(4 * n_h, dtype=np.bool_),
        },
        index=idx_15m,
    )
    df_1h = pd.DataFrame(
        {
            "open": open_1h,
            "high": np.maximum(open_1h, close_1h),
            "low": np.minimum(open_1h, close_1h),
            "close": close_1h,
            "volume": np.full(n_h, 200.0),
            "quote_volume": 200.0 * close_1h,
            "trades": np.full(n_h, 40, dtype=np.int64),
            "filled": np.zeros(n_h, dtype=np.bool_),
        },
        index=idx_1h,
    )
    # Filled hours: h=2 (entry delayed -> h=3), h=5,6 (exit delayed -> h=7), h=9 (entry updated -> h=10).
    df_15m, df_1h = _mark_filled_hours(df_15m, df_1h, [2, 5, 6, 9])

    weights = pd.Series(
        [0.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.5, 0.8, 0.8, 0.8],
        index=idx_1h,
        dtype="float64",
    )
    base_cfg = _make_base_cfg(symbols=[SYMBOLS[0]])
    base_cfg["costs"] = {"fee_per_side": 0.0, "slippage_per_side": 0.0}
    prepared = _prepared_from_dfs({SYMBOLS[0]: df_1h})

    for lat, slot in (("L0", 0), ("L15", 1), ("L30", 2)):
        eo = v4.exec_open(df_15m, df_1h, lat)
        for h_fill in (2, 5, 6, 9):
            assert float(eo.iloc[h_fill]) == 0.0

        res = v4.run_portfolio(
            base_cfg, prepared, {SYMBOLS[0]: weights}, band=0.1, cost_mult=1.0, exec_open_map={SYMBOLS[0]: eo}
        )
        trades = res["symbol_trades"][SYMBOLS[0]]
        assert [t["side"] for t in trades] == ["buy", "sell", "buy"]
        assert [t["index"] for t in trades] == [3, 7, 10]
        assert res["data_manifest"][SYMBOLS[0]]["fills_on_filled_bars"] == 0

        # Expected execution prices at the next real bars.
        for tr in trades:
            bar_h = int(tr["index"])
            expected_p = float(df_1h["open"].iloc[bar_h]) if lat == "L0" else float(df_15m["open"].iloc[4 * bar_h + slot])
            assert float(tr["price"]) == pytest.approx(expected_p, abs=1e-12)

        # Latest target (0.8, updated during filled bar 9) executes at bar 10.
        eq = res["symbol_equities"][SYMBOLS[0]]
        assert trades[2]["qty"] * trades[2]["price"] / float(eq.iloc[9]) == pytest.approx(0.8, abs=1e-12)
        # Equity on filled bars 5 and 6 while invested is still marked at close[t] (not 0).
        buy_qty = float(trades[0]["qty"])
        assert float(eq.iloc[5]) == pytest.approx(buy_qty * float(df_1h["close"].iloc[5]), abs=1e-9)
        assert float(eq.iloc[6]) == pytest.approx(buy_qty * float(df_1h["close"].iloc[6]), abs=1e-9)


# 6. L0 matches risk._run_from_split_weights when there are no filled bars; with filled bars v4 never fills on them.
def test_l0_equals_risk_without_filled_and_skips_filled_when_present() -> None:
    d15_a, d1h_a = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=360, seed=41, base_price=100.0)
    d15_b, d1h_b = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=360, seed=42, base_price=50.0)
    dfs_1h = {SYMBOLS[0]: d1h_a, SYMBOLS[1]: d1h_b}
    dfs_15m = {SYMBOLS[0]: d15_a, SYMBOLS[1]: d15_b}
    base_cfg = _make_base_cfg(symbols=SYMBOLS)
    prepared = _prepared_from_dfs(dfs_1h)

    split_weights = {
        sym: v4.ensemble_weight(dfs_1h[sym], windows_days=[1, 2, 3], exit_ratio=0.5)
        for sym in SYMBOLS
    }
    l0_map = {sym: v4.exec_open(dfs_15m[sym], dfs_1h[sym], "L0") for sym in SYMBOLS}

    res_risk_default = risk._run_from_split_weights(base_cfg, prepared, split_weights, band=0.1, cost_mult=1.0)
    res_risk_none = risk._run_from_split_weights(
        base_cfg, prepared, split_weights, band=0.1, cost_mult=1.0, exec_open=None
    )
    res_v4 = v4.run_portfolio(base_cfg, prepared, split_weights, band=0.1, cost_mult=1.0, exec_open_map=l0_map)

    pd.testing.assert_series_equal(res_risk_default["portfolio_equity"], res_risk_none["portfolio_equity"])
    assert res_risk_default["portfolio_metrics"] == res_risk_none["portfolio_metrics"]
    assert res_risk_default["portfolio_trades"] == res_risk_none["portfolio_trades"]

    pd.testing.assert_series_equal(res_v4["portfolio_equity"], res_risk_default["portfolio_equity"])
    assert res_v4["portfolio_metrics"] == res_risk_default["portfolio_metrics"]
    assert res_v4["avg_weight"] == res_risk_default["avg_weight"]
    assert res_v4["num_rebalances"] == res_risk_default["num_rebalances"]
    for sym in SYMBOLS:
        pd.testing.assert_series_equal(res_v4["symbol_equities"][sym], res_risk_default["symbol_equities"][sym])
        stripped = [{k: v for k, v in tr.items() if k != "cause"} for tr in res_v4["symbol_trades"][sym]]
        assert stripped == res_risk_default["symbol_trades"][sym]

    # With a filled bar right after a signal transition, risk (exec_open=None) fills on it while v4 L0 skips it.
    d15_af, d1h_af = _mark_filled_hours(d15_a.iloc[:80], d1h_a.iloc[:20], [5])
    w_step = pd.Series([0.0] * 4 + [1.0] * 16, index=d1h_af.index, dtype="float64")
    prep_f = _prepared_from_dfs({SYMBOLS[0]: d1h_af})
    cfg_1 = _make_base_cfg(symbols=[SYMBOLS[0]])
    res_risk_f = risk._run_from_split_weights(cfg_1, prep_f, {SYMBOLS[0]: w_step}, band=0.1)
    assert res_risk_f["data_manifest"][SYMBOLS[0]]["fills_on_filled_bars"] == 1
    assert res_risk_f["symbol_trades"][SYMBOLS[0]][0]["index"] == 5

    eo_l0_f = {SYMBOLS[0]: v4.exec_open(d15_af, d1h_af, "L0")}
    res_v4_f = v4.run_portfolio(cfg_1, prep_f, {SYMBOLS[0]: w_step}, band=0.1, exec_open_map=eo_l0_f)
    assert res_v4_f["data_manifest"][SYMBOLS[0]]["fills_on_filled_bars"] == 0
    assert res_v4_f["symbol_trades"][SYMBOLS[0]][0]["index"] == 6


# 7. L15/L30 pick the right 15m open (incl. filled target bar & fully-filled hour) and implicit slippage math.
def test_l15_l30_exec_open_selection_and_implicit_slippage() -> None:
    n_h = 6
    idx_1h = pd.date_range("2024-01-01T00:00:00Z", periods=n_h, freq="1h", tz="UTC")
    idx_15m = pd.date_range("2024-01-01T00:00:00Z", periods=4 * n_h, freq="15min", tz="UTC")

    open_15m = np.array([100.0 + 10.0 * h + float(k) for h in range(n_h) for k in range(4)], dtype=np.float64)
    filled_15m = np.zeros(4 * n_h, dtype=np.bool_)
    # h=1: H+15 filled -> L15 falls back to H+30 (112), L30 uses H+30 (112).
    filled_15m[4 * 1 + 1] = True
    # h=2: H+15 and H+30 filled -> both L15 and L30 fall back to H+45 (123).
    filled_15m[4 * 2 + 1] = True
    filled_15m[4 * 2 + 2] = True
    # h=3: H+15, H+30, H+45 all filled (1h real) -> L0=130, L15=0, L30=0.
    filled_15m[4 * 3 + 1] = True
    filled_15m[4 * 3 + 2] = True
    filled_15m[4 * 3 + 3] = True

    filled_1h = np.array([False, False, False, False, True, False], dtype=np.bool_)  # h=4: 1h filled -> all 0.

    m15 = pd.DataFrame({"open": open_15m, "close": open_15m, "filled": filled_15m}, index=idx_15m)
    open_1h = np.array([100.0 + 10.0 * h for h in range(n_h)], dtype=np.float64)
    df_1h = pd.DataFrame(
        {
            "open": open_1h,
            "high": open_1h,
            "low": open_1h,
            "close": open_1h,
            "volume": np.where(filled_1h, 0.0, 100.0),
            "filled": filled_1h,
        },
        index=idx_1h,
    )

    eo_l0 = v4.exec_open(m15, df_1h, "L0")
    eo_l15 = v4.exec_open(m15, df_1h, "L15")
    eo_l30 = v4.exec_open(m15, df_1h, "L30")

    np.testing.assert_allclose(eo_l0.to_numpy(), [100.0, 110.0, 120.0, 130.0, 0.0, 150.0])
    np.testing.assert_allclose(eo_l15.to_numpy(), [101.0, 112.0, 123.0, 0.0, 0.0, 151.0])
    np.testing.assert_allclose(eo_l30.to_numpy(), [102.0, 112.0, 123.0, 0.0, 0.0, 152.0])

    with pytest.raises(ValueError):
        v4.exec_open(m15, df_1h, "L5")

    # Execution across unfillable h=3 and fully-filled h=4: L0 fills at h=3 (130), L15/L30 fill at h=5 (151/152).
    w_sig = pd.Series([0.0, 0.0, 1.0, 1.0, 1.0, 1.0], index=idx_1h, dtype="float64")
    base_cfg = _make_base_cfg(symbols=[SYMBOLS[0]])
    prep = _prepared_from_dfs({SYMBOLS[0]: df_1h})
    for lat, eo_s, exp_idx, exp_price in (
        ("L0", eo_l0, 3, 130.0),
        ("L15", eo_l15, 5, 151.0),
        ("L30", eo_l30, 5, 152.0),
    ):
        res = v4.run_portfolio(base_cfg, prep, {SYMBOLS[0]: w_sig}, band=0.1, exec_open_map={SYMBOLS[0]: eo_s})
        trs = res["symbol_trades"][SYMBOLS[0]]
        assert len(trs) == 1
        assert trs[0]["index"] == exp_idx
        assert float(trs[0]["price"]) == pytest.approx(exp_price, abs=1e-12)

    # Implicit slippage: uses trade['price'] (exec_open before explicit slippage) vs 1h open.
    df_slip = _make_simple_df("2024-01-01T00:00:00Z", opens=[100.0] * 6, closes=[100.0] * 6)
    eo_slip = pd.Series([100.0, 102.0, 99.0, 101.0, 97.0, 100.0], index=df_slip.index, dtype="float64")
    w_slip = pd.Series([0.4, 0.8, 0.3, 0.0, 0.0, 0.0], index=df_slip.index, dtype="float64")
    cfg_slip = _make_base_cfg(symbols=[SYMBOLS[0]])
    cfg_slip["costs"] = {"fee_per_side": 0.001, "slippage_per_side": 0.005}
    prep_slip = _prepared_from_dfs({SYMBOLS[0]: df_slip})
    res_slip = v4.run_portfolio(
        cfg_slip, prep_slip, {SYMBOLS[0]: w_slip}, band=0.1, exec_open_map={SYMBOLS[0]: eo_slip}
    )
    assert [t["side"] for t in res_slip["symbol_trades"][SYMBOLS[0]]] == [
        "buy",
        "rebalance",
        "rebalance",
        "sell",
    ]
    isl = v4.implicit_slippage(res_slip["symbol_trades"], prep_slip)
    assert isl["buy"]["n_trades"] == 2
    assert isl["buy"]["mean_abs"] == pytest.approx(0.015, abs=1e-12)
    assert isl["buy"]["mean_adverse"] == pytest.approx(0.005, abs=1e-12)
    assert isl["sell"]["n_trades"] == 2
    assert isl["sell"]["mean_abs"] == pytest.approx(0.02, abs=1e-12)
    assert isl["sell"]["mean_adverse"] == pytest.approx(0.01, abs=1e-12)
    assert isl["all"]["n_trades"] == 4
    assert isl["all"]["mean_abs"] == pytest.approx(0.0175, abs=1e-12)
    assert isl["all"]["mean_adverse"] == pytest.approx(0.0075, abs=1e-12)


# 8. Trade 'cause' classification (target vs drift) on a hand-made case and per-coin q5 trade frequency stats.
def test_trade_cause_target_vs_drift_and_frequency_stats() -> None:
    opens = [100.0, 100.0, 100.0, 100.0, 20.0, 100.0, 100.0, 100.0]
    closes = [100.0, 100.0, 100.0, 100.0, 20.0, 100.0, 100.0, 100.0]
    df_h = _make_simple_df("2024-01-01T00:00:00Z", opens=opens, closes=closes)
    w = pd.Series([0.5, 0.5, 0.8, 0.8, 0.8, 0.8, 0.0, 0.0], index=df_h.index, dtype="float64")

    base_cfg = _make_base_cfg(symbols=[SYMBOLS[0]])
    base_cfg["costs"] = {"fee_per_side": 0.0, "slippage_per_side": 0.0}
    prep = _prepared_from_dfs({SYMBOLS[0]: df_h})
    eo = {SYMBOLS[0]: v4.exec_open(None, df_h, "L0")}
    res = v4.run_portfolio(base_cfg, prep, {SYMBOLS[0]: w}, band=0.1, exec_open_map=eo)

    sym_trades = res["symbol_trades"][SYMBOLS[0]]
    # bar 1: buy (target); bar 3: rebalance up 0.5->0.8 (target);
    # bar 4: price crash 100->20 with target flat at 0.8 -> rebalance up (drift);
    # bar 5: price rebound 20->100 with target flat at 0.8 -> rebalance down (drift);
    # bar 7: sell 0.8->0.0 (target).
    assert [t["index"] for t in sym_trades] == [1, 3, 4, 5, 7]
    assert [t["side"] for t in sym_trades] == ["buy", "rebalance", "rebalance", "rebalance", "sell"]
    assert [t.get("direction") for t in sym_trades] == [None, "up", "up", "down", None]
    assert [t["cause"] for t in sym_trades] == ["target", "target", "drift", "drift", "target"]
    assert [t["cause"] for t in res["portfolio_trades"]] == ["target", "target", "drift", "drift", "target"]

    # trade_frequency_stats divides (sells + rebalances) by each coin's own split duration in years.
    idx_a = pd.date_range("2024-01-01T00:00:00Z", periods=200 * 24 + 1, freq="1h", tz="UTC")
    idx_b = pd.date_range("2024-04-10T00:00:00Z", periods=100 * 24 + 1, freq="1h", tz="UTC")
    eqs = {
        SYMBOLS[0]: pd.Series(np.full(len(idx_a), 1000.0), index=idx_a),
        SYMBOLS[1]: pd.Series(np.full(len(idx_b), 1000.0), index=idx_b),
    }
    fake_trades = {
        SYMBOLS[0]: [
            {"side": "buy", "cause": "target"},
            {"side": "rebalance", "cause": "target"},
            {"side": "rebalance", "cause": "drift"},
            {"side": "rebalance", "cause": "drift"},
            {"side": "sell", "cause": "target"},
        ],
        SYMBOLS[1]: [
            {"side": "buy", "cause": "target"},
            {"side": "rebalance", "cause": "target"},
            {"side": "rebalance", "cause": "target"},
            {"side": "sell", "cause": "target"},
        ],
    }
    stats = v4.trade_frequency_stats(eqs, fake_trades, bpd=24.0)
    assert stats["all_coins_valid"] is True
    assert stats["per_coin"][SYMBOLS[0]]["q5_trades"] == 4
    assert stats["per_coin"][SYMBOLS[0]]["trades_per_year_q5"] == pytest.approx(4.0 / (200.0 / 365.0), rel=1e-12)
    assert stats["per_coin"][SYMBOLS[1]]["q5_trades"] == 3
    assert stats["per_coin"][SYMBOLS[1]]["trades_per_year_q5"] == pytest.approx(3.0 / (100.0 / 365.0), rel=1e-12)
    assert stats["max_trades_coin"] == SYMBOLS[1]
    assert stats["max_trades_per_coin_year"] == pytest.approx(3.0 / (100.0 / 365.0), rel=1e-12)
    assert stats["totals"]["sells"] == 2
    assert stats["totals"]["rebalances"] == 5
    assert stats["totals"]["rebalances_target"] == 3
    assert stats["totals"]["rebalances_drift"] == 2
    assert stats["totals"]["q5_trades"] == 7


# 9. Config loader validates configs/v4.yaml and rejects invalid configs.
def test_config_loader_validates_repo_and_rejects_bad_configs(tmp_path: Path) -> None:
    repo_cfg_path = Path(__file__).resolve().parents[1] / "configs" / "v4.yaml"
    loaded_repo = v4.load_v4_config(repo_cfg_path)
    assert loaded_repo["base_config"] == "configs/v2_1h.yaml"
    assert loaded_repo["ensemble"] == {"windows_days": [10, 20, 40, 80, 160, 320], "exit_ratio": 0.5}
    assert loaded_repo["band"] == 0.1
    assert loaded_repo["sigma"] == {
        "interval": "15m",
        "half_life_bars": 2880,
        "star_window_days": 365,
        "star_min_valid_days": 180,
    }
    assert loaded_repo["configs"] == ["E0", "E1"]
    assert loaded_repo["latency"] == ["L0", "L15", "L30"]
    assert [b["id"] for b in loaded_repo["baselines"]] == ["donchian_v21", "sma_v21"]
    assert loaded_repo["criteria"]["max_trades_per_coin_year"] == 60.0
    assert loaded_repo["n_trials"] == {"v4": 2, "project": 150}

    base_path = _write_yaml(tmp_path / "base.yaml", _make_base_cfg())
    valid_cfg = _make_v4_cfg(base_path)
    valid_path = _write_yaml(tmp_path / "valid_v4.yaml", valid_cfg)
    assert v4.load_v4_config(valid_path)["configs"] == ["E0", "E1"]

    # Non-mapping YAML rejected.
    bad_list_path = tmp_path / "list.yaml"
    bad_list_path.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ValueError):
        v4.load_v4_config(bad_list_path)

    bad_cases: list[dict[str, Any]] = [
        {**valid_cfg, "base_config": ""},
        {**valid_cfg, "ensemble": {"windows_days": [], "exit_ratio": 0.5}},
        {**valid_cfg, "ensemble": {"windows_days": [0, 2], "exit_ratio": 0.5}},
        {**valid_cfg, "ensemble": {"windows_days": [True, 2], "exit_ratio": 0.5}},
        {**valid_cfg, "ensemble": {"windows_days": [2, 2], "exit_ratio": 0.5}},
        {**valid_cfg, "ensemble": {"windows_days": [4, 2], "exit_ratio": 0.5}},
        {**valid_cfg, "ensemble": {"windows_days": [1, 2], "exit_ratio": 0.0}},
        {**valid_cfg, "ensemble": {"windows_days": [1, 2], "exit_ratio": 1.0}},
        {**valid_cfg, "ensemble": {"windows_days": [1, 2], "exit_ratio": True}},
        {**valid_cfg, "ensemble": {"windows_days": [1], "exit_ratio": 0.01}},  # int(24*0.01) == 0
        {**valid_cfg, "band": -0.05},
        {**valid_cfg, "band": 1.0},
        {**valid_cfg, "band": True},
        {**valid_cfg, "sigma": {**valid_cfg["sigma"], "interval": "1h"}},
        {**valid_cfg, "sigma": {**valid_cfg["sigma"], "half_life_bars": 0}},
        {**valid_cfg, "sigma": {**valid_cfg["sigma"], "half_life_bars": True}},
        {**valid_cfg, "sigma": {**valid_cfg["sigma"], "star_window_days": 5, "star_min_valid_days": 6}},
        {**valid_cfg, "configs": []},
        {**valid_cfg, "configs": ["E0", "E2"]},
        {**valid_cfg, "configs": ["E0", "E0"]},
        {**valid_cfg, "configs": ["E1"]},  # E0 required whenever E1 is present
        {**valid_cfg, "latency": []},
        {**valid_cfg, "latency": ["L0", "L15", "L5"]},
        {**valid_cfg, "latency": ["L0", "L0", "L15"]},
        {**valid_cfg, "latency": ["L15", "L30"]},  # missing L0
        {**valid_cfg, "latency": ["L0", "L30"]},  # missing L15
        {**valid_cfg, "baselines": []},
        {
            **valid_cfg,
            "baselines": [
                {"id": "dup", "strategy": "donchian", "params": {"n_entry": 48, "n_exit": 24}},
                {"id": "dup", "strategy": "sma_cross", "params": {"fast": 12, "slow": 48}},
            ],
        },
        {
            **valid_cfg,
            "baselines": [{"id": "E0", "strategy": "donchian", "params": {"n_entry": 48, "n_exit": 24}}],
        },
        {
            **valid_cfg,
            "baselines": [{"id": "buy_hold", "strategy": "buy_hold", "params": {}}],
        },
        {
            **valid_cfg,
            "baselines": [{"id": "bad_s", "strategy": "nonexistent", "params": {}}],
        },
        {
            **valid_cfg,
            "baselines": [{"id": "bad_p", "strategy": "donchian", "params": {"n_entry": 12, "n_exit": 24}}],
        },
        {**valid_cfg, "criteria": {**valid_cfg["criteria"], "max_trades_per_coin_year": 0}},
        {
            **valid_cfg,
            "criteria": {
                **valid_cfg["criteria"],
                "e1_vs_e0": {**valid_cfg["criteria"]["e1_vs_e0"], "mdd_rel_reduction_min": 1.2},
            },
        },
        {
            **valid_cfg,
            "criteria": {
                **valid_cfg["criteria"],
                "e1_vs_e0": {**valid_cfg["criteria"]["e1_vs_e0"], "sharpe_drop_max": -0.05},
            },
        },
        {
            **valid_cfg,
            "criteria": {
                **valid_cfg["criteria"],
                "e1_vs_e0": {**valid_cfg["criteria"]["e1_vs_e0"], "cost_mult_positive": 0},
            },
        },
        {**valid_cfg, "n_trials": {"v4": 0, "project": 150}},
        {**valid_cfg, "n_trials": {"v4": 10, "project": 5}},
        {**valid_cfg, "n_trials": {"v4": True, "project": 10}},
    ]
    for idx, bad in enumerate(bad_cases):
        p = _write_yaml(tmp_path / f"bad_v4_{idx}.yaml", bad)
        with pytest.raises(ValueError):
            v4.load_v4_config(p)


# 10. Split guards, evaluate + verdict + markdown rendering, and v4-backtest CLI.
def test_split_guards_evaluate_verdict_and_v4_backtest_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 51 days: train = 2024-01-01..2024-01-31 (31d = 744h), validation = 2024-02-01..2024-02-20 (20d = 480h).
    d15_a, d1h_a = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=51 * 24, seed=101, base_price=100.0)
    d15_b, d1h_b = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=51 * 24, seed=202, base_price=50.0)
    # Include filled bars in both train and validation to verify fills_on_filled_bars == 0 end-to-end.
    d15_a, d1h_a = _mark_filled_hours(d15_a, d1h_a, [200, 900])
    d15_b, d1h_b = _mark_filled_hours(d15_b, d1h_b, [300, 950])

    loaded_1h, loaded_15m = _write_dual_parquets(
        tmp_path / "data",
        {SYMBOLS[0]: d1h_a, SYMBOLS[1]: d1h_b},
        {SYMBOLS[0]: d15_a, SYMBOLS[1]: d15_b},
    )
    base_cfg = _make_base_cfg(train_end="2024-01-31", validation_end="2024-02-20")
    base_path = _write_yaml(tmp_path / "base.yaml", base_cfg)
    v4_cfg = _make_v4_cfg(base_path)
    v4_path = _write_yaml(tmp_path / "v4.yaml", v4_cfg)

    # evaluate rejects holdout, test, trainval, and unknown splits.
    for bad_split in ("holdout", "test", "trainval", "other"):
        with pytest.raises(ValueError):
            v4.evaluate(v4_cfg, base_cfg, bad_split, loaded_1h=loaded_1h, loaded_15m=loaded_15m)

    # CLI v4-backtest rejects --split holdout and --split test via argparse.
    for bad_split in ("holdout", "test", "trainval"):
        with pytest.raises(SystemExit) as exc_info:
            cli.main(["v4-backtest", "--split", bad_split, "--config", str(v4_path)])
        assert exc_info.value.code != 0

    train_res = v4.evaluate(
        v4_cfg,
        base_cfg,
        "train",
        seed=42,
        n_boot=25,
        break_even_n_iter=15,
        loaded_1h=loaded_1h,
        loaded_15m=loaded_15m,
        v4_config_path=v4_path,
    )
    val_res = v4.evaluate(
        v4_cfg,
        base_cfg,
        "validation",
        seed=42,
        n_boot=25,
        break_even_n_iter=15,
        loaded_1h=loaded_1h,
        loaded_15m=loaded_15m,
        v4_config_path=v4_path,
    )

    for res in (train_res, val_res):
        assert res["buy_hold"]["fills_on_filled_bars"] == 0
        assert [c["config_id"] for c in res["configs"]] == ["E0", "E1", "donchian_v21", "sma_v21"]
        assert set(res["data_manifest"].keys()) == {
            f"{SYMBOLS[0]}_1h",
            f"{SYMBOLS[0]}_15m",
            f"{SYMBOLS[1]}_1h",
            f"{SYMBOLS[1]}_15m",
        }
        for c in res["configs"]:
            assert set(c["cost_sensitivity"].keys()) == {"1x", "2x", "3x"}
            assert set(c["latency"].keys()) == {"L0", "L15", "L30"}
            assert c["fills_on_filled_bars"] == 0
            for lat in ("L0", "L15", "L30"):
                assert c["latency"][lat]["fills_on_filled_bars"] == 0
            if c["role"] == "v4":
                assert c["dsr"]["v4"]["var_sr_source"] == "analytic 1/T"
                assert c["dsr"]["project"]["n_trials"] == 150
            else:
                assert c["dsr"] is None

    verd = v4.verdict(train_res, val_res)
    assert set(verd["per_config"].keys()) == {"E0", "E1"}
    assert set(verd["e1_vs_e0"]["splits"].keys()) == {"train", "validation"}
    with pytest.raises(ValueError):
        v4.verdict(val_res, train_res)

    # Verify E1-vs-E0 eligibility gate explicitly on constructed verdict inputs.
    def _mock_split(split_name: str, e1_mdd: float) -> dict[str, Any]:
        def _entry(cid: str, shp1: float, shp2: float, mdd: float, ret2: float) -> dict[str, Any]:
            return {
                "config_id": cid,
                "gate": {"passed": True},
                "risk_metrics": {"sharpe": shp1, "max_drawdown": mdd},
                "cost_sensitivity": {
                    "1x": {"sharpe_daily": shp1, "total_return": 0.25},
                    "2x": {"sharpe_daily": shp2, "total_return": ret2},
                },
                "latency": {"L15": {"gate": {"checks": {"h1": True, "h3": True}}}},
                "trade_stats": {"all_coins_valid": True, "max_trades_per_coin_year": 20.0},
            }

        return {
            "split": split_name,
            "e_configs": ["E0", "E1"],
            "criteria_thresholds": v4_cfg["criteria"],
            "configs": [
                _entry("E0", 1.2, 1.1, -0.30, 0.20),
                _entry("E1", 1.15, 1.05, e1_mdd, 0.15),
                _entry("donchian_v21", 1.0, 0.9, -0.35, 0.10),
            ],
        }

    # E1 passes q1-q5, but MDD reduction is only 10% (< 20%) -> E1 NOT eligible, only E0 eligible.
    v_fail_e1 = v4.verdict(_mock_split("train", -0.27), _mock_split("validation", -0.27))
    assert v_fail_e1["per_config"]["E1"]["q_all_passed"] is True
    assert v_fail_e1["e1_vs_e0"]["passed"] is False
    assert v_fail_e1["eligible_configs"] == ["E0"]

    # E1 MDD reduction is 30% (>= 20%) on both splits, Sharpe drop 0.05 (<= 0.10), ret 2x > 0 -> both eligible.
    v_pass_e1 = v4.verdict(_mock_split("train", -0.21), _mock_split("validation", -0.21))
    assert v_pass_e1["e1_vs_e0"]["passed"] is True
    assert v_pass_e1["eligible_configs"] == ["E0", "E1"]

    # CLI v4-backtest (both + single split + error handling), loading each parquet once for --split both.
    runs_dir = tmp_path / "runs"
    store: dict[tuple[str, str], tuple[pd.DataFrame, Path, str]] = {
        **{(sym, "1h"): val for sym, val in loaded_1h.items()},
        **{(sym, "15m"): val for sym, val in loaded_15m.items()},
    }
    load_calls: list[tuple[str, str]] = []

    def _fake_load(sym: str, interval: str = "1d", data_dir: Path = data.DATA_DIR) -> pd.DataFrame:
        load_calls.append((sym, interval))
        return store[(sym, interval)][0]

    def _fake_path(sym: str, interval: str = "1d", data_dir: Path = data.DATA_DIR) -> Path:
        return store[(sym, interval)][1]

    monkeypatch.setattr(cli, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(risk, "DEFAULT_N_BOOT", 25)
    monkeypatch.setattr(data, "load", _fake_load)
    monkeypatch.setattr(data, "processed_path", _fake_path)

    rc_both = cli.main(["v4-backtest", "--split", "both", "--config", str(v4_path)])
    out_both = capsys.readouterr()
    assert rc_both == 0
    both_dir = Path(out_both.out.strip())
    assert both_dir.exists() and both_dir.name.endswith("_v4_both")
    md_both = (both_dir / "v4.md").read_text(encoding="utf-8")
    assert "Diagnostics on already-seen data; holdout never run." in md_both
    assert "MDD (daily)" in md_both and "MDD (hourly)" in md_both
    assert "E1 vs E0" in md_both and "Implicit Slippage" in md_both
    assert "DSR (N=2)" in md_both and "DSR (N=150)" in md_both
    parsed_both = json.loads((both_dir / "v4.json").read_text(encoding="utf-8"))
    assert parsed_both["split"] == "both"
    assert "verdict" in parsed_both
    # Loaded 1h and 15m once per symbol (4 calls total, not 8).
    assert len(load_calls) == 4

    rc_train = cli.main(["v4-backtest", "--split", "train", "--config", str(v4_path)])
    out_train = capsys.readouterr()
    assert rc_train == 0
    train_dir = Path(out_train.out.strip())
    assert (train_dir / "v4.md").exists() and (train_dir / "v4.json").exists()
    assert json.loads((train_dir / "v4.json").read_text(encoding="utf-8"))["split"] == "train"

    rc_err = cli.main(["v4-backtest", "--config", str(tmp_path / "does_not_exist.yaml")])
    out_err = capsys.readouterr()
    assert rc_err == 1
    assert "Error:" in out_err.err


# 11. v4-holdout guardrails (flag, dirty tree, holdout_end, 1h+15m coverage) and one-shot lock.
def _stub_eligibility(
    monkeypatch: pytest.MonkeyPatch,
    *,
    eligible: bool,
    failed_check: str | None = None,
    e1_vs_e0_passed: bool | None = None,
) -> list[str]:
    """Replace ``v4.evaluate`` and ``v4.verdict`` with stubs so the holdout guard is deterministic.

    Returns the list that records which splits ``v4.evaluate`` was asked for.
    """
    calls: list[str] = []

    def fake_evaluate(v4_cfg_: Any, base_cfg_: Any, split_name: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(split_name)
        return {"split": split_name}

    def fake_verdict(train_res: Any, val_res: Any) -> dict[str, Any]:
        checks = {name: True for name in ("q1", "q2", "q3", "q4", "q5")}
        if failed_check is not None:
            checks[failed_check] = False
        entry = {
            "checks": checks,
            "eligible": eligible,
            "e1_vs_e0_passed": e1_vs_e0_passed,
        }
        return {"per_config": {"E0": dict(entry), "E1": dict(entry)}}

    monkeypatch.setattr(v4, "evaluate", fake_evaluate)
    monkeypatch.setattr(v4, "verdict", fake_verdict)
    return calls


def test_v4_holdout_guardrails_and_one_shot_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 60 days (2024 is leap year): train 2024-01-01..01-31 (31d), val 02-01..02-20 (20d), holdout 02-21..02-29 (9d).
    d15_a, d1h_a = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=60 * 24, seed=301, base_price=100.0)
    d15_b, d1h_b = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=60 * 24, seed=302, base_price=50.0)

    loaded_1h, loaded_15m = _write_dual_parquets(
        tmp_path / "data",
        {SYMBOLS[0]: d1h_a, SYMBOLS[1]: d1h_b},
        {SYMBOLS[0]: d15_a, SYMBOLS[1]: d15_b},
    )
    base_cfg = _make_base_cfg(
        train_end="2024-01-31",
        validation_end="2024-02-20",
        holdout_end="2024-02-29",
    )
    base_path = _write_yaml(tmp_path / "base.yaml", base_cfg)
    v4_cfg = _make_v4_cfg(base_path)
    v4_path = _write_yaml(tmp_path / "v4.yaml", v4_cfg)
    runs_dir = tmp_path / "runs"

    store: dict[tuple[str, str], tuple[pd.DataFrame, Path, str]] = {
        **{(sym, "1h"): val for sym, val in loaded_1h.items()},
        **{(sym, "15m"): val for sym, val in loaded_15m.items()},
    }
    monkeypatch.setattr(cli, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(risk, "DEFAULT_N_BOOT", 25)
    monkeypatch.setattr(
        data, "load", lambda sym, interval="1d", data_dir=data.DATA_DIR: store[(sym, interval)][0]
    )
    monkeypatch.setattr(
        data,
        "processed_path",
        lambda sym, interval="1d", data_dir=data.DATA_DIR: store[(sym, interval)][1],
    )

    # 1) CLI refuses without --i-know-holdout-runs-once.
    rc_noflag = cli.main(["v4-holdout", "--config-id", "E0", "--config", str(v4_path), "--allow-dirty"])
    out_noflag = capsys.readouterr()
    assert rc_noflag == 1
    assert "Error:" in out_noflag.err
    assert not cli.holdout_lock_path(runs_dir).exists()

    # 2) CLI refuses invalid --config-id via argparse; holdout_run refuses non-E0/E1 via ValueError.
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["v4-holdout", "--config-id", "donchian_v21", "--config", str(v4_path)])
    assert exc_info.value.code != 0
    with pytest.raises(ValueError):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "donchian_v21",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            allow_dirty=True,
        )

    # 3) Dirty git tree refused unless allow_dirty=True.
    monkeypatch.setattr(report, "_git_dirty", lambda: True)
    with pytest.raises(RuntimeError, match="uncommitted changes"):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "E0",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            allow_dirty=False,
        )
    monkeypatch.setattr(report, "_git_dirty", lambda: None)
    with pytest.raises(RuntimeError, match="git status is unknown"):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "E0",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            allow_dirty=False,
        )

    # 4) Missing split.holdout_end refused.
    base_no_he = _make_base_cfg(train_end="2024-01-31", validation_end="2024-02-20", holdout_end=None)
    with pytest.raises(ValueError, match="holdout_end"):
        v4.holdout_run(
            v4_cfg,
            base_no_he,
            "E0",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            allow_dirty=True,
        )

    # 5) Coverage check refuses 1h or 15m data ending 1 bar short of holdout_end.
    short_1h = {**loaded_1h, SYMBOLS[0]: (d1h_a.iloc[:-1], loaded_1h[SYMBOLS[0]][1], loaded_1h[SYMBOLS[0]][2])}
    with pytest.raises(ValueError, match="1h data"):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "E0",
            runs_dir=runs_dir,
            loaded_1h=short_1h,
            loaded_15m=loaded_15m,
            allow_dirty=True,
        )
    short_15m = {
        **loaded_15m,
        SYMBOLS[1]: (d15_b.iloc[:-1], loaded_15m[SYMBOLS[1]][1], loaded_15m[SYMBOLS[1]][2]),
    }
    with pytest.raises(ValueError, match="15m data"):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "E0",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=short_15m,
            allow_dirty=True,
        )

    # From here on the guard must pass: SPEC 21.6 eligibility is stubbed as True (the real guard is
    # covered by test_v4_holdout_refuses_config_not_eligible_under_21_6).
    _stub_eligibility(monkeypatch, eligible=True)

    # 6) First v4-holdout run for E0 succeeds, writes holdout.md + holdout.json, and records dual 1h+15m lock.
    rc_e0 = cli.main(
        [
            "v4-holdout",
            "--config-id",
            "E0",
            "--config",
            str(v4_path),
            "--i-know-holdout-runs-once",
            "--allow-dirty",
        ]
    )
    out_e0 = capsys.readouterr()
    assert rc_e0 == 0
    e0_dir = Path(out_e0.out.strip())
    assert e0_dir.exists() and e0_dir.name.endswith("_v4_holdout_E0")
    md_e0 = (e0_dir / "holdout.md").read_text(encoding="utf-8")
    assert "Holdout soft, run once, SPEC 21.8 B4" in md_e0
    parsed_e0 = json.loads((e0_dir / "holdout.json").read_text(encoding="utf-8"))
    assert parsed_e0["config_id"] == "E0"
    assert parsed_e0["split"] == "holdout"
    assert set(parsed_e0["gate"]["checks"].keys()) == {"h1", "h2", "h3", "h4"}

    lock = cli.load_holdout_lock(runs_dir)
    assert "v4_E0@1h+15m" in lock
    e0_lock = lock["v4_E0@1h+15m"]
    assert e0_lock["holdout_end"] == "2024-02-29"
    assert e0_lock["config_sha256"] == parsed_e0["combined_config_sha256"]
    assert set(e0_lock["data"].keys()) == {
        f"{SYMBOLS[0]}_1h",
        f"{SYMBOLS[0]}_15m",
        f"{SYMBOLS[1]}_1h",
        f"{SYMBOLS[1]}_15m",
    }
    for sym in SYMBOLS:
        h1_info = e0_lock["data"][f"{sym}_1h"]
        m15_info = e0_lock["data"][f"{sym}_15m"]
        assert h1_info["split_rows"] == 9 * 24
        assert m15_info["split_rows"] == 9 * 96
        for info in (h1_info, m15_info):
            for field in ("split_first_date", "split_last_date", "split_rows", "sha256", "split_sha256"):
                assert info.get(field)

    # 7) Second run for E0 is refused (both direct and via CLI).
    with pytest.raises(RuntimeError, match="already run"):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "E0",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            allow_dirty=True,
        )
    rc_e0_dup = cli.main(
        [
            "v4-holdout",
            "--config-id",
            "E0",
            "--config",
            str(v4_path),
            "--i-know-holdout-runs-once",
            "--allow-dirty",
        ]
    )
    out_e0_dup = capsys.readouterr()
    assert rc_e0_dup == 1
    assert "Error:" in out_e0_dup.err

    # 8) E1 has its own independent one-shot lock key (runs once, then refuses second run).
    res_e1 = v4.holdout_run(
        v4_cfg,
        base_cfg,
        "E1",
        runs_dir=runs_dir,
        n_boot=25,
        break_even_n_iter=15,
        loaded_1h=loaded_1h,
        loaded_15m=loaded_15m,
        v4_config_path=v4_path,
        allow_dirty=True,
    )
    assert res_e1["lock_key"] == "v4_E1@1h+15m"
    assert "v4_E1@1h+15m" in cli.load_holdout_lock(runs_dir)
    with pytest.raises(RuntimeError, match="already run"):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "E1",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            allow_dirty=True,
        )


def test_v4_holdout_refuses_config_not_eligible_under_21_6(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    d15_a, d1h_a = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=60 * 24, seed=401, base_price=100.0)
    d15_b, d1h_b = _make_15m_and_1h("2024-01-01T00:00:00Z", n_hours=60 * 24, seed=402, base_price=50.0)
    loaded_1h, loaded_15m = _write_dual_parquets(
        tmp_path / "data",
        {SYMBOLS[0]: d1h_a, SYMBOLS[1]: d1h_b},
        {SYMBOLS[0]: d15_a, SYMBOLS[1]: d15_b},
    )
    base_cfg = _make_base_cfg(
        train_end="2024-01-31",
        validation_end="2024-02-20",
        holdout_end="2024-02-29",
    )
    base_path = _write_yaml(tmp_path / "base.yaml", base_cfg)
    v4_cfg = _make_v4_cfg(base_path)
    v4_path = _write_yaml(tmp_path / "v4.yaml", v4_cfg)
    runs_dir = tmp_path / "runs"

    store: dict[tuple[str, str], tuple[pd.DataFrame, Path, str]] = {
        **{(sym, "1h"): val for sym, val in loaded_1h.items()},
        **{(sym, "15m"): val for sym, val in loaded_15m.items()},
    }
    monkeypatch.setattr(cli, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(risk, "DEFAULT_N_BOOT", 25)
    monkeypatch.setattr(
        data, "load", lambda sym, interval="1d", data_dir=data.DATA_DIR: store[(sym, interval)][0]
    )
    monkeypatch.setattr(
        data,
        "processed_path",
        lambda sym, interval="1d", data_dir=data.DATA_DIR: store[(sym, interval)][1],
    )

    def nothing_written() -> bool:
        no_lock = not cli.holdout_lock_path(runs_dir).exists()
        no_dirs = (not runs_dir.exists()) or not any(runs_dir.glob("*_v4_holdout_*"))
        return no_lock and no_dirs

    # 1) E0 fails q2: refused, the failed criterion is named, Train and Validation (only) were evaluated.
    calls = _stub_eligibility(monkeypatch, eligible=False, failed_check="q2")
    with pytest.raises(RuntimeError, match=r"not eligible under SPEC 21\.6.*q2"):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "E0",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            allow_dirty=True,
        )
    assert calls == ["train", "validation"]
    assert nothing_written()

    # 2) E1 fails the E1-vs-E0 verdict: refused and the verdict is named.
    _stub_eligibility(monkeypatch, eligible=False, e1_vs_e0_passed=False)
    with pytest.raises(RuntimeError, match="E1 vs E0"):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "E1",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            allow_dirty=True,
        )
    assert nothing_written()

    # 3) Through the CLI: exit code 1, an error on stderr, nothing written.
    _stub_eligibility(monkeypatch, eligible=False, failed_check="q2")
    rc = cli.main(
        [
            "v4-holdout",
            "--config-id",
            "E0",
            "--config",
            str(v4_path),
            "--i-know-holdout-runs-once",
            "--allow-dirty",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert "not eligible" in captured.err
    assert nothing_written()

    # 4) A config with no verdict at all is refused too.
    monkeypatch.setattr(v4, "verdict", lambda train_res, val_res: {"per_config": {}})
    with pytest.raises(RuntimeError, match="no SPEC 21.6 verdict"):
        v4.holdout_run(
            v4_cfg,
            base_cfg,
            "E0",
            runs_dir=runs_dir,
            loaded_1h=loaded_1h,
            loaded_15m=loaded_15m,
            allow_dirty=True,
        )
    assert nothing_written()

    # 5) The same data with an eligible verdict does run, and only then is the lock written.
    _stub_eligibility(monkeypatch, eligible=True)
    res = v4.holdout_run(
        v4_cfg,
        base_cfg,
        "E0",
        runs_dir=runs_dir,
        n_boot=25,
        break_even_n_iter=15,
        loaded_1h=loaded_1h,
        loaded_15m=loaded_15m,
        v4_config_path=v4_path,
        allow_dirty=True,
    )
    assert res["lock_key"] == "v4_E0@1h+15m"
    assert "v4_E0@1h+15m" in cli.load_holdout_lock(runs_dir)
