"""Offline synthetic unit and CLI tests for v2 Phase A infrastructure."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import cli, data, metrics, report, timeframe, trials, validation
from crypto_bt.strategies import donchian, expand_grid, sma_cross


def _make_hourly_ohlcv(start: str, end: str, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, end, freq="1h", tz="UTC", name="open_time")
    n = len(idx)
    t = np.arange(n, dtype=np.float64)
    wave = 100.0 + 0.01 * t + 10.0 * np.sin(2.0 * np.pi * t / 48.0)
    close = wave + rng.uniform(-0.2, 0.2, size=n)
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.0, 0.003, size=n))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.0, 0.003, size=n))
    volume = rng.uniform(10.0, 100.0, size=n)
    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "quote_volume": volume * close,
            "trades": rng.integers(10, 200, size=n, dtype=np.int64),
        },
        index=idx,
    )


def _setup_synthetic_1h_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    final_split: str = "holdout",
    min_trades_inference: int = 0,
) -> Path:
    data_dir = tmp_path / "data"
    runs_dir = tmp_path / "runs"
    symbols = ["AAAUSDT", "BBBUSDT"]

    for i, sym in enumerate(symbols):
        df = _make_hourly_ohlcv("2023-12-20 00:00", "2024-01-15 23:00", seed=200 + i)
        df["filled"] = False
        if i == 0:
            df.iloc[5, df.columns.get_loc("filled")] = True
            df.iloc[6, df.columns.get_loc("filled")] = True
        p = data.processed_path(sym, interval="1h", data_dir=data_dir)
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(p)

    orig_load = data.load
    orig_processed_path = data.processed_path

    def _load(symbol: str, interval: str = "1d", data_dir: Path = data_dir) -> pd.DataFrame:
        return orig_load(symbol, interval=interval, data_dir=data_dir)

    def _processed_path(symbol: str, interval: str = "1d", data_dir: Path = data_dir) -> Path:
        return orig_processed_path(symbol, interval=interval, data_dir=data_dir)

    monkeypatch.setattr(data, "load", _load)
    monkeypatch.setattr(data, "processed_path", _processed_path)
    monkeypatch.setattr(cli, "RUNS_DIR", runs_dir)

    cfg = {
        "market": {"symbols": symbols, "interval": "1h"},
        "costs": {"fee_per_side": 0.001, "slippage_per_side": 0.0005},
        "capital": {"initial_usdt": 1000},
        "split": {
            "train_end": "2023-12-31",
            "validation_end": "2024-01-07",
            "holdout_end": "2024-01-15",
            "final_split": final_split,
        },
        "strategies": {
            "sma_cross": {"fast": [4, 8], "slow": [16, 24], "band": [0.0, 0.003]},
            "donchian": {"n_entry": [12, 24], "n_exit": [6], "band": [0.0]},
            "rsi_mr": {"period": [14], "buy_th": [30], "sell_th": [70]},
        },
        "validation": {
            "seed": 42,
            "random_runs": 10,
            "cost_multipliers": [0, 1, 2],
            "param_shift": 0.2,
            "circuit_breaker_thresholds": [0.20],
            "min_round_trips": 30,
            "min_coins_pass": 3,
            "min_trades_inference": min_trades_inference,
            "bootstrap_runs": 20,
            "bootstrap_mean_block": 5,
            "pbo_blocks": 8,
            "dsr_threshold": 0.95,
        },
    }
    cfg_path = tmp_path / "v2_test.yaml"
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f)
    return cfg_path


def test_timeframe_interval_parsing() -> None:
    expected = {
        "1m": (pd.Timedelta(minutes=1), 1440.0, 1440.0 * 365.0),
        "15m": (pd.Timedelta(minutes=15), 96.0, 96.0 * 365.0),
        "1h": (pd.Timedelta(hours=1), 24.0, 8760.0),
        "4h": (pd.Timedelta(hours=4), 6.0, 2190.0),
        "1d": (pd.Timedelta(days=1), 1.0, 365.0),
        "1w": (pd.Timedelta(weeks=1), 1.0 / 7.0, 365.0 / 7.0),
    }
    for interval, (td, bpd, ppy) in expected.items():
        assert timeframe.interval_timedelta(interval) == td
        assert timeframe.bars_per_day(interval) == pytest.approx(bpd, rel=1e-12)
        assert timeframe.periods_per_year(interval) == pytest.approx(ppy, rel=1e-12)

    for bad in ("", "0h", "-1h", "1M", "1s", "h1", "15min", "1.5h"):
        with pytest.raises(ValueError):
            timeframe.interval_timedelta(bad)


def test_metrics_periods_per_year_and_duration_formatting() -> None:
    # 72 hourly bars: peak at bar 1, underwater for 30 hourly bars (= 1.25 days)
    idx = pd.date_range("2024-01-01 00:00", periods=40, freq="1h", tz="UTC", name="open_time")
    vals = [1000.0, 1200.0] + [1100.0 - i * 2.0 for i in range(30)] + [1250.0 + i * 5.0 for i in range(8)]
    eq = pd.Series(vals, index=idx, name="equity")

    m_1d = metrics.compute(eq, [], initial=1000.0, periods_per_year=365.0)
    m_1h = metrics.compute(eq, [], initial=1000.0, periods_per_year=8760.0)

    assert m_1d["sharpe"] is not None and m_1h["sharpe"] is not None
    assert m_1h["sharpe"] == pytest.approx(m_1d["sharpe"] * math.sqrt(24.0), rel=1e-12)
    assert m_1h["sortino"] == pytest.approx(m_1d["sortino"] * math.sqrt(24.0), rel=1e-12)

    # 1d keeps integer duration; 1h converts bars/24 rounded to 2 decimals
    assert type(m_1d["max_drawdown_duration_days"]) is int
    assert m_1d["max_drawdown_duration_days"] == 30
    assert m_1h["max_drawdown_duration_days"] == pytest.approx(1.25, abs=1e-12)
    assert report._fmt_dur(m_1d["max_drawdown_duration_days"]) == "30"
    assert report._fmt_dur(m_1h["max_drawdown_duration_days"]) == "1.25"
    assert report._fmt_dur(None) == "N/A"

    # random_baseline and coin_contribution scale Sharpe with periods_per_year
    df_h = _make_hourly_ohlcv("2024-01-01 00:00", "2024-01-10 23:00", seed=7)
    sig = np.zeros(len(df_h), dtype=np.int64)
    sig[10:60] = 1
    sig[100:150] = 1
    rb_d = validation.random_baseline(
        df_h["open"].to_numpy(),
        df_h["close"].to_numpy(),
        sig,
        fee=0.001,
        slippage=0.0005,
        initial=1000.0,
        n_runs=5,
        rng=np.random.default_rng(11),
        periods_per_year=365.0,
    )
    rb_h = validation.random_baseline(
        df_h["open"].to_numpy(),
        df_h["close"].to_numpy(),
        sig,
        fee=0.001,
        slippage=0.0005,
        initial=1000.0,
        n_runs=5,
        rng=np.random.default_rng(11),
        periods_per_year=8760.0,
    )
    assert rb_h["strategy_sharpe"] == pytest.approx(rb_d["strategy_sharpe"] * math.sqrt(24.0), rel=1e-12)
    assert rb_h["median_sharpe"] == pytest.approx(rb_d["median_sharpe"] * math.sqrt(24.0), rel=1e-12)

    eq_b = pd.Series(np.linspace(1000.0, 1080.0, len(eq)), index=idx, name="equity")
    cc_d = validation.coin_contribution({"A": eq, "B": eq_b}, {"A": eq_b, "B": eq}, initial=1000.0, periods_per_year=365.0)
    cc_h = validation.coin_contribution({"A": eq, "B": eq_b}, {"A": eq_b, "B": eq}, initial=1000.0, periods_per_year=8760.0)
    assert cc_h["per_coin"]["B"]["leave_one_out"]["strategy"]["sharpe"] == pytest.approx(
        cc_d["per_coin"]["B"]["leave_one_out"]["strategy"]["sharpe"] * math.sqrt(24.0), rel=1e-12
    )


def test_split_boundaries_hourly_no_hour_lost_and_daily_unchanged() -> None:
    idx_h = pd.date_range("2023-12-30 00:00", "2024-01-03 23:00", freq="1h", tz="UTC", name="open_time")
    df_h = pd.DataFrame({"close": np.arange(len(idx_h), dtype=np.float64)}, index=idx_h)
    cfg = {"split": {"train_end": "2023-12-31", "validation_end": "2024-01-02", "final_split": "holdout"}}

    tr_warm, tr = cli.split(df_h, cfg, "train")
    val_warm, val = cli.split(df_h, cfg, "validation")
    tv_warm, tv = cli.split(df_h, cfg, "trainval")
    ho_warm, ho = cli.split(df_h, cfg, "holdout")
    te_warm, te = cli.split(df_h, cfg, "test")

    assert tr.index[0] == pd.Timestamp("2023-12-30 00:00", tz="UTC")
    assert tr.index[-1] == pd.Timestamp("2023-12-31 23:00", tz="UTC")
    assert tr_warm.index.equals(tr.index)

    assert val.index[0] == pd.Timestamp("2024-01-01 00:00", tz="UTC")
    assert val.index[-1] == pd.Timestamp("2024-01-02 23:00", tz="UTC")
    assert val_warm.index[0] == pd.Timestamp("2023-12-30 00:00", tz="UTC")
    assert val_warm.index[-1] == pd.Timestamp("2024-01-02 23:00", tz="UTC")

    assert tv.index.equals(tv_warm.index)
    assert len(tv) == len(tr) + len(val)

    assert ho.index[0] == pd.Timestamp("2024-01-03 00:00", tz="UTC")
    assert ho.index[-1] == pd.Timestamp("2024-01-03 23:00", tz="UTC")
    assert ho_warm.index.equals(df_h.index)
    assert te.index.equals(ho.index) and te_warm.index.equals(ho_warm.index)
    assert len(tr) + len(val) + len(ho) == len(df_h)

    # Daily remains unchanged
    idx_d = pd.date_range("2023-12-30", "2024-01-03", freq="D", tz="UTC", name="open_time")
    df_d = pd.DataFrame({"close": np.arange(len(idx_d), dtype=np.float64)}, index=idx_d)
    _, tr_d = cli.split(df_d, cfg, "train")
    _, val_d = cli.split(df_d, cfg, "validation")
    _, te_d = cli.split(df_d, cfg, "test")
    assert tr_d.index[-1] == pd.Timestamp("2023-12-31", tz="UTC")
    assert val_d.index[0] == pd.Timestamp("2024-01-01", tz="UTC")
    assert val_d.index[-1] == pd.Timestamp("2024-01-02", tz="UTC")
    assert te_d.index[0] == pd.Timestamp("2024-01-03", tz="UTC")
    assert len(tr_d) + len(val_d) + len(te_d) == len(df_d)


def test_holdout_lock_wrong_split_errors_and_run_refusal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_holdout = _setup_synthetic_1h_env(tmp_path, monkeypatch, final_split="holdout")
    runs_dir = tmp_path / "runs"

    # Config with final_split="test"
    cfg_test_dict = cli.load_config(cfg_holdout)
    cfg_test_dict["split"]["final_split"] = "test"
    cfg_test = tmp_path / "v2_test_final.yaml"
    with open(cfg_test, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg_test_dict, f)

    monkeypatch.setattr(report, "_git_dirty", lambda: False)
    monkeypatch.setattr(report, "_git_commit", lambda: "deadbeef1234")

    # 1. `run` refuses holdout (and test)
    code_run_ho = cli.main(
        [
            "run",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 4, "slow": 16, "band": 0.0}',
            "--split",
            "holdout",
            "--config",
            str(cfg_holdout),
            "--i-know-test-runs-once",
        ]
    )
    assert code_run_ho != 0
    assert "not allowed for 'run'" in capsys.readouterr().err

    # 2. Wrong split errors: --split test with final_split=holdout
    code_wrong_1 = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 4, "slow": 16, "band": 0.0}',
            "--split",
            "test",
            "--config",
            str(cfg_holdout),
            "--i-know-test-runs-once",
        ]
    )
    assert code_wrong_1 != 0
    assert "final_split" in capsys.readouterr().err

    # Wrong split errors: --split holdout with final_split=test
    code_wrong_2 = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 4, "slow": 16, "band": 0.0}',
            "--split",
            "holdout",
            "--config",
            str(cfg_test),
            "--i-know-test-runs-once",
        ]
    )
    assert code_wrong_2 != 0
    assert "final_split" in capsys.readouterr().err

    # 3. Missing --i-know-test-runs-once refused
    code_no_flag = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 4, "slow": 16, "band": 0.0}',
            "--split",
            "holdout",
            "--config",
            str(cfg_holdout),
        ]
    )
    assert code_no_flag != 0
    assert "--i-know-test-runs-once" in capsys.readouterr().err

    # 4. Dirty git guard applies to holdout
    monkeypatch.setattr(report, "_git_dirty", lambda: True)
    code_dirty = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 4, "slow": 16, "band": 0.0}',
            "--split",
            "holdout",
            "--config",
            str(cfg_holdout),
            "--i-know-test-runs-once",
        ]
    )
    assert code_dirty != 0
    assert "uncommitted changes" in capsys.readouterr().err
    assert not (runs_dir / "holdout_lock.json").exists()

    # 5. Clean git succeeds once, writes holdout_lock.json and _1h run dir
    monkeypatch.setattr(report, "_git_dirty", lambda: False)
    code_ok = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 4, "slow": 16, "band": 0.0}',
            "--split",
            "holdout",
            "--config",
            str(cfg_holdout),
            "--i-know-test-runs-once",
        ]
    )
    assert code_ok == 0

    lock_path = runs_dir / "holdout_lock.json"
    assert lock_path.exists()
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    assert "sma_cross@1h" in lock
    rec = lock["sma_cross@1h"]
    assert rec["params"] == {"fast": 4, "slow": 16, "band": 0.0}
    assert rec["git_commit"] == "deadbeef1234"
    assert rec["config_sha256"] == report.config_sha256(cli.load_config(cfg_holdout))
    assert rec["timestamp"]

    run_dirs = list(runs_dir.glob("*_sma_cross_holdout_1h"))
    assert len(run_dirs) == 1
    manifest = json.loads((run_dirs[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["data"]["AAAUSDT"]["filled_bars"] == 2
    assert manifest["data"]["BBBUSDT"]["filled_bars"] == 0

    report_md = (run_dirs[0] / "report.md").read_text(encoding="utf-8")
    assert "_1h.parquet" in report_md
    assert "_1d.parquet" not in report_md
    assert "holdout" in report_md.lower()

    val_json = json.loads((run_dirs[0] / "validation.json").read_text(encoding="utf-8"))
    assert val_json["criteria"]["is_final_verdict"] is True
    assert "holdout" in val_json["criteria"]["verdict_note"].lower()

    # 6. Second holdout run for same strategy@interval is refused
    code_second = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 4, "slow": 16, "band": 0.0}',
            "--split",
            "holdout",
            "--config",
            str(cfg_holdout),
            "--i-know-test-runs-once",
        ]
    )
    assert code_second != 0
    assert "sma_cross@1h" in capsys.readouterr().err


def test_ledger_path_per_interval_and_daily_sharpe_on_hourly_equity(tmp_path: Path) -> None:
    assert trials.ledger_path("1d", tmp_path) == tmp_path / "trials.jsonl"
    assert trials.ledger_path("1h", tmp_path) == tmp_path / "trials_1h.jsonl"
    assert trials.ledger_path("4h", tmp_path) == tmp_path / "trials_4h.jsonl"

    # Build 5 days of hourly equity where intra-day fluctuates, end-of-day (23:00 UTC) matches known daily curve
    idx_h = pd.date_range("2024-01-01 00:00", periods=5 * 24, freq="1h", tz="UTC")
    eod_vals = [1000.0, 1020.0, 1010.0, 1050.0, 1080.0]
    vals_h = []
    for day_i, eod in enumerate(eod_vals):
        for hr in range(24):
            if hr == 23:
                vals_h.append(eod)
            else:
                vals_h.append(eod + (hr - 12) * 0.5)
    eq_h = pd.Series(vals_h, index=idx_h, name="equity")

    idx_d = pd.date_range("2024-01-01", periods=5, freq="D", tz="UTC")
    eq_d = pd.Series(eod_vals, index=idx_d, name="equity")

    sd_h = trials.compute_sharpe_daily(eq_h)
    sd_d = trials.compute_sharpe_daily(eq_d)
    assert sd_h is not None and sd_d is not None
    assert sd_h == pytest.approx(sd_d, rel=1e-12)

    # Record stores num_trades and interval
    lp_1h = trials.ledger_path("1h", tmp_path)
    entry = trials.record(
        strategy="sma_cross",
        params={"fast": 12, "slow": 168, "band": 0.003},
        split="train",
        sharpe_daily=sd_h,
        num_trades=42,
        interval="1h",
        path=lp_1h,
    )
    assert entry["num_trades"] == 42
    assert entry["interval"] == "1h"
    loaded = trials.load(path=lp_1h)
    assert len(loaded) == 1
    assert loaded[0]["num_trades"] == 42
    assert loaded[0]["interval"] == "1h"
    assert not (tmp_path / "trials.jsonl").exists()


def test_band_zero_identical_and_band_positive_hysteresis_and_float_neighbours() -> None:
    # SMA cross: band == 0 identical to stateless fast > slow
    idx = pd.date_range("2024-01-01", periods=10, freq="D", tz="UTC", name="open_time")
    close = [100.0, 100.0, 100.0, 100.0, 104.0, 102.0, 110.0, 106.0, 104.0, 90.0]
    df = pd.DataFrame(
        {"open": close, "high": close, "low": close, "close": close, "volume": [10.0] * len(close)},
        index=idx,
    )
    sig_default = sma_cross.signals(df, fast=2, slow=4)
    sig_band0 = sma_cross.signals(df, fast=2, slow=4, band=0.0)
    assert sig_band0.equals(sig_default)

    # Hand-crafted hysteresis test for sma_cross(fast=2, slow=4, band=0.05):
    # t=0..2: warmup -> 0
    # t=3: close=[100,100,100,100] -> f=100, s=100 -> 0
    # t=4: close=104 -> f=102, s=101 -> f/s=1.0099 <= 1.05 -> stays 0 (band=0 would enter!)
    # t=5: close=120 -> f=112, s=106 -> f=112 > 106*1.05=111.3 -> enters 1
    # t=6: close=100 -> f=110, s=106 -> inside band, holds 1
    # t=7: close=102 -> f=101, s=106.5 -> 101 >= 106.5*0.95=101.175? Wait: 101 < 101.175 -> exits 0
    # Let's make t=7 close=104 -> f=102, s=107 -> 102 >= 107*0.95=101.65 (still below slow=107, yet holds 1!)
    # t=8: close=80  -> f=92, s=101 -> 92 < 101*0.95=95.95 -> exits 0
    close_h = [100.0, 100.0, 100.0, 100.0, 104.0, 120.0, 100.0, 104.0, 80.0]
    df_h = pd.DataFrame(
        {"open": close_h, "high": close_h, "low": close_h, "close": close_h, "volume": [10.0] * len(close_h)},
        index=idx[: len(close_h)],
    )
    sig_no_band = sma_cross.signals(df_h, fast=2, slow=4, band=0.0)
    sig_banded = sma_cross.signals(df_h, fast=2, slow=4, band=0.05)
    assert sig_no_band.iloc[4] == 1  # band=0 enters on small rise
    assert sig_banded.iloc[4] == 0   # band=0.05 ignores small rise
    assert sig_banded.iloc[5] == 1   # breaks above slow*(1+band) -> enters
    assert sig_banded.iloc[7] == 1   # fast(102) < slow(107) but >= slow*(1-band)=101.65 -> holds!
    assert sig_no_band.iloc[7] == 0  # band=0 would have exited
    assert sig_banded.iloc[8] == 0   # fast(92) < slow*(1-band)=95.95 -> exits

    # Donchian: band == 0 identical; band > 0 requires close > upper * (1 + band); exit unchanged
    df_don = pd.DataFrame(
        {
            "open": [100, 100, 100, 100, 100, 100, 100, 99],
            "high": [100, 100, 100, 100, 100, 103, 103, 100],
            "low": [100, 100, 100, 100, 100, 100, 100, 98],
            "close": [100, 100, 100, 100, 102, 107, 101, 99],
            "volume": [10.0] * 8,
        },
        index=idx[:8],
    )
    # n_entry=4, n_exit=2:
    # t=4: upper=100, close=102 -> band=0 enters (102>100); band=0.05 does NOT (102<=105)
    # t=5: upper=100, close=107 -> band=0.05 enters (107>105)
    # t=7: lower=100, close=99 < 100 -> exits regardless of band
    don_0 = donchian.signals(df_don, n_entry=4, n_exit=2, band=0.0)
    don_def = donchian.signals(df_don, n_entry=4, n_exit=2)
    don_b = donchian.signals(df_don, n_entry=4, n_exit=2, band=0.05)
    assert don_0.equals(don_def)
    assert don_0.iloc[4] == 1
    assert don_b.iloc[4] == 0
    assert don_b.iloc[5] == 1
    assert don_b.iloc[7] == 0

    # band < 0 raises ValueError
    with pytest.raises(ValueError):
        sma_cross.signals(df_h, fast=2, slow=4, band=-0.01)
    with pytest.raises(ValueError):
        donchian.signals(df_don, n_entry=4, n_exit=2, band=-0.001)

    # param_neighbours: floats rounded to 6 decimals, ints unchanged, band=0 dropped
    nb_float = validation.param_neighbours("sma_cross", {"fast": 12, "slow": 168, "band": 0.003}, shift=0.2)
    band_nb = [c["band"] for c in nb_float if c["fast"] == 12 and c["slow"] == 168]
    assert band_nb == [0.0024, 0.0036]
    assert all(type(v) is float for v in band_nb)
    for c in nb_float:
        assert type(c["fast"]) is int and type(c["slow"]) is int

    nb_zero = validation.param_neighbours("sma_cross", {"fast": 12, "slow": 168, "band": 0.0}, shift=0.2)
    assert all(c["band"] == 0.0 for c in nb_zero)
    assert len(nb_zero) == 4  # only fast +/- and slow +/-


def test_data_gap_fill_1h_strict_1d_and_use_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _kline_row(dt: datetime, o: float, h: float, lo: float, c: float, v: float, step_ms: int) -> list:
        open_ms = int(dt.timestamp() * 1000)
        close_ms = open_ms + step_ms - 1
        return [open_ms, str(o), str(h), str(lo), str(c), str(v), close_ms, str(v * c), 10, "0", "0", "0"]

    # Hourly raw rows with a 2-hour gap (01:00 and 02:00 missing)
    hr_ms = 3600 * 1000
    raw_1h = [
        _kline_row(datetime(2020, 1, 1, 0, 0, tzinfo=timezone.utc), 100, 105, 99, 104, 50, hr_ms),
        _kline_row(datetime(2020, 1, 1, 3, 0, tzinfo=timezone.utc), 104, 108, 103, 107, 60, hr_ms),
    ]
    monkeypatch.setattr(data, "fetch_klines", lambda *a, **kw: raw_1h)

    df_1h = data.download_symbol("TESTUSDT", interval="1h", data_dir=tmp_path)
    assert len(df_1h) == 4
    assert "filled" in df_1h.columns
    assert df_1h["filled"].dtype == bool
    assert df_1h["filled"].to_list() == [False, True, True, False]
    # Filled bars have flat OHLC == previous close (104.0) and zero volume/trades
    for ts in (
        pd.Timestamp("2020-01-01 01:00", tz="UTC"),
        pd.Timestamp("2020-01-01 02:00", tz="UTC"),
    ):
        row = df_1h.loc[ts]
        assert row["open"] == 104.0
        assert row["high"] == 104.0
        assert row["low"] == 104.0
        assert row["close"] == 104.0
        assert row["volume"] == 0.0
        assert row["quote_volume"] == 0.0
        assert row["trades"] == 0

    # data.load validates with interval="1h"
    loaded_1h = data.load("TESTUSDT", interval="1h", data_dir=tmp_path)
    assert len(loaded_1h) == 4
    assert int(loaded_1h["filled"].sum()) == 2

    # Raw 1h with missing bar still rejected by validate(df, interval="1h")
    with pytest.raises(ValueError, match="1h"):
        data.validate(loaded_1h.drop(pd.Timestamp("2020-01-01 02:00", tz="UTC")), interval="1h")

    # use_cache=True re-processes raw JSON without calling fetch_klines
    def _no_network(*args, **kwargs):
        raise AssertionError("fetch_klines should not be called when use_cache=True")

    monkeypatch.setattr(data, "fetch_klines", _no_network)
    p_path = data.processed_path("TESTUSDT", interval="1h", data_dir=tmp_path)
    p_path.unlink()
    df_cached = data.download_symbol("TESTUSDT", interval="1h", data_dir=tmp_path, use_cache=True)
    assert p_path.exists()
    assert len(df_cached) == 4
    assert int(df_cached["filled"].sum()) == 2

    # Daily (1d) stays strict: gap raises ValueError, and clean 1d has NO filled column
    day_ms = 86400 * 1000
    raw_1d_gap = [
        _kline_row(datetime(2020, 1, 1, 0, 0, tzinfo=timezone.utc), 100, 105, 99, 104, 50, day_ms),
        _kline_row(datetime(2020, 1, 3, 0, 0, tzinfo=timezone.utc), 104, 108, 103, 107, 60, day_ms),
    ]
    monkeypatch.setattr(data, "fetch_klines", lambda *a, **kw: raw_1d_gap)
    with pytest.raises(ValueError, match="2020-01-02"):
        data.download_symbol("TESTUSDT", interval="1d", data_dir=tmp_path)

    raw_1d_clean = [
        _kline_row(datetime(2020, 1, 1, 0, 0, tzinfo=timezone.utc), 100, 105, 99, 104, 50, day_ms),
        _kline_row(datetime(2020, 1, 2, 0, 0, tzinfo=timezone.utc), 104, 108, 103, 107, 60, day_ms),
    ]
    monkeypatch.setattr(data, "fetch_klines", lambda *a, **kw: raw_1d_clean)
    df_1d = data.download_symbol("TESTUSDT", interval="1d", data_dir=tmp_path)
    assert "filled" not in df_1d.columns


def test_sweep_skips_low_trade_configs_and_handles_all_below(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = _setup_synthetic_1h_env(tmp_path, monkeypatch, min_trades_inference=20)
    runs_dir = tmp_path / "runs"

    idx = pd.date_range("2023-12-20 00:00", "2023-12-31 23:00", freq="1h", tz="UTC")
    eq_series = pd.Series(np.linspace(1000.0, 1100.0, len(idx)), index=idx, name="equity")

    # Deterministic mock backtest: fast=4 has higher Sharpe (3.0) but only 10 trades (< 20);
    # fast=8 has lower Sharpe (1.5) and 25 trades (>= 20).
    def _fake_backtest(strategy, params, cfg, split_name, fee=None, slippage=None, loaded_data=None):
        is_low = params["fast"] == 4
        nt = 10 if is_low else 25
        shp = 3.0 if is_low else 1.5
        sm = {"total_return": 0.1, "sharpe": shp, "max_drawdown": -0.05, "num_trades": nt // 2}
        pm = {"total_return": 0.1, "sharpe": shp, "max_drawdown": -0.05, "num_trades": nt}
        return {
            "symbol_equities": {"AAAUSDT": eq_series, "BBBUSDT": eq_series},
            "symbol_trades": {"AAAUSDT": [], "BBBUSDT": []},
            "symbol_metrics": {"AAAUSDT": sm, "BBBUSDT": sm},
            "data_manifest": {},
            "portfolio_equity": eq_series * 2.0,
            "portfolio_trades": [],
            "portfolio_metrics": pm,
        }

    monkeypatch.setattr(cli, "backtest", _fake_backtest)

    code = cli.main(["sweep", "--strategy", "sma_cross", "--split", "train", "--config", str(cfg_path)])
    assert code == 0

    sweep_dirs = list(runs_dir.glob("*_sma_cross_sweep_train_1h"))
    assert len(sweep_dirs) == 1
    sweep_df = pd.read_csv(sweep_dirs[0] / "sweep.csv")
    assert "num_trades" in sweep_df.columns
    assert "trades_per_year" in sweep_df.columns
    assert "portfolio_trades_per_year" in sweep_df.columns
    assert len(sweep_df) == 8  # all configs still listed

    best = json.loads((sweep_dirs[0] / "best.json").read_text(encoding="utf-8"))
    assert best["params"]["fast"] == 8
    assert best["portfolio_metrics"]["num_trades"] == 25

    # Verify ledger was written to trials_1h.jsonl with num_trades and interval
    ledger_1h = trials.load(path=runs_dir / "trials_1h.jsonl")
    assert len(ledger_1h) == 8
    assert all(e["interval"] == "1h" and e["num_trades"] in (10, 25) for e in ledger_1h)

    # Now set min_trades_inference above all configs -> best is None, no crash
    cfg_all_low = cli.load_config(cfg_path)
    cfg_all_low["validation"]["min_trades_inference"] = 100
    cfg_all_low_path = tmp_path / "v2_all_low.yaml"
    with open(cfg_all_low_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg_all_low, f)

    code2 = cli.main(
        ["sweep", "--strategy", "sma_cross", "--split", "train", "--config", str(cfg_all_low_path)]
    )
    assert code2 == 0
    out_text = capsys.readouterr().out
    assert "None" in out_text

    sweep_dirs_all = sorted(runs_dir.glob("*_sma_cross_sweep_train_1h*"))
    assert len(sweep_dirs_all) == 2
    best2 = json.loads((sweep_dirs_all[-1] / "best.json").read_text(encoding="utf-8"))
    assert best2["best"] is None
    assert best2["params"] is None
    assert "min_trades_inference" in best2["message"]


def test_v2_1h_config_grid_counts_and_fields() -> None:
    cfg_path = Path(__file__).resolve().parents[1] / "configs" / "v2_1h.yaml"
    cfg = cli.load_config(cfg_path)

    assert cfg["market"]["interval"] == "1h"
    assert cfg["split"]["train_end"] == "2023-12-31"
    assert cfg["split"]["validation_end"] == "2026-06-30"
    assert cfg["split"]["holdout_end"] == "2026-12-04"
    assert cfg["split"]["final_split"] == "holdout"
    assert cfg["validation"]["min_trades_inference"] == 20
    assert cfg["validation"]["min_trades_select"] == 30
    assert validation.DEFAULT_VALIDATION_CFG["min_trades_inference"] == 0
    assert validation.DEFAULT_VALIDATION_CFG["min_trades_select"] == 0

    assert len(expand_grid("sma_cross", cfg["strategies"]["sma_cross"])) == 57
    assert len(expand_grid("donchian", cfg["strategies"]["donchian"])) == 51
    assert len(expand_grid("rsi_mr", cfg["strategies"]["rsi_mr"])) == 27
