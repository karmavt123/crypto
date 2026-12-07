"""Offline synthetic unit and CLI tests for v2.1 changes."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import cli, data, report, validation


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


def _setup_v21_1h_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    data_end: str = "2024-01-15 23:00",
    holdout_end: str | None = "2024-01-15",
    min_trades_inference: int = 0,
    min_trades_select: int = 0,
) -> Path:
    data_dir = tmp_path / "data"
    runs_dir = tmp_path / "runs"
    symbols = ["AAAUSDT", "BBBUSDT"]

    for i, sym in enumerate(symbols):
        df = _make_hourly_ohlcv("2023-12-20 00:00", data_end, seed=500 + i)
        df["filled"] = False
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

    split_cfg: dict[str, object] = {
        "train_end": "2023-12-31",
        "validation_end": "2024-01-07",
        "final_split": "holdout",
    }
    if holdout_end is not None:
        split_cfg["holdout_end"] = holdout_end

    cfg = {
        "market": {"symbols": symbols, "interval": "1h"},
        "costs": {"fee_per_side": 0.001, "slippage_per_side": 0.0005},
        "capital": {"initial_usdt": 1000},
        "split": split_cfg,
        "strategies": {
            "sma_cross": {"fast": [4, 8], "slow": [16, 24], "band": [0.0]},
            "donchian": {"n_entry": [12, 24], "n_exit": [6], "band": [0.0]},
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
            "min_trades_select": min_trades_select,
            "bootstrap_runs": 20,
            "bootstrap_mean_block": 5,
            "pbo_blocks": 8,
            "dsr_threshold": 0.95,
        },
    }
    cfg_path = tmp_path / "v21_test.yaml"
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f)
    return cfg_path


def test_split_holdout_with_and_without_holdout_end() -> None:
    df = _make_hourly_ohlcv("2024-01-01 00:00", "2024-01-12 23:00", seed=11)

    cfg_frozen = {
        "split": {
            "train_end": "2024-01-03",
            "validation_end": "2024-01-06",
            "holdout_end": "2024-01-09",
            "final_split": "holdout",
        }
    }
    ho_warm, ho_split = cli.split(df, cfg_frozen, "holdout")
    assert ho_split.index[0] == pd.Timestamp("2024-01-07 00:00", tz="UTC")
    assert ho_split.index[-1] == pd.Timestamp("2024-01-09 23:00", tz="UTC")
    assert len(ho_split) == 3 * 24
    assert ho_warm.index[0] == pd.Timestamp("2024-01-01 00:00", tz="UTC")
    assert ho_warm.index[-1] == pd.Timestamp("2024-01-09 23:00", tz="UTC")
    assert (ho_split.index < pd.Timestamp("2024-01-10 00:00", tz="UTC")).all()
    assert (ho_warm.index < pd.Timestamp("2024-01-10 00:00", tz="UTC")).all()

    # "test" split is unchanged even when holdout_end is configured
    te_warm, te_split = cli.split(df, cfg_frozen, "test")
    assert te_split.index[0] == pd.Timestamp("2024-01-07 00:00", tz="UTC")
    assert te_split.index[-1] == pd.Timestamp("2024-01-12 23:00", tz="UTC")
    assert te_warm.index.equals(df.index)

    # Without holdout_end, holdout keeps prior behaviour through end of df
    cfg_open = {
        "split": {
            "train_end": "2024-01-03",
            "validation_end": "2024-01-06",
            "final_split": "holdout",
        }
    }
    ho_open_warm, ho_open_split = cli.split(df, cfg_open, "holdout")
    assert ho_open_split.index[0] == pd.Timestamp("2024-01-07 00:00", tz="UTC")
    assert ho_open_split.index[-1] == pd.Timestamp("2024-01-12 23:00", tz="UTC")
    assert ho_open_warm.index.equals(df.index)


def test_validate_holdout_missing_end_and_insufficient_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(report, "_git_dirty", lambda: False)
    monkeypatch.setattr(report, "_git_commit", lambda: "abc1234")

    # 1. Missing holdout_end -> exit 2 before any backtest
    cfg_missing = _setup_v21_1h_env(
        tmp_path / "case_missing",
        monkeypatch,
        data_end="2024-01-15 23:00",
        holdout_end=None,
    )
    called_backtest = False
    orig_backtest = cli.backtest

    def _spy_backtest(*args, **kwargs):
        nonlocal called_backtest
        called_backtest = True
        return orig_backtest(*args, **kwargs)

    monkeypatch.setattr(cli, "backtest", _spy_backtest)
    code_missing = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 4, "slow": 16, "band": 0.0}',
            "--split",
            "holdout",
            "--config",
            str(cfg_missing),
            "--i-know-test-runs-once",
        ]
    )
    assert code_missing == 2
    assert not called_backtest
    assert "holdout_end" in capsys.readouterr().err
    assert not ((tmp_path / "case_missing" / "runs" / "holdout_lock.json").exists())

    # 2. Data ends before holdout_end (missing last hour 23:00) -> exit 2 before any backtest
    cfg_short = _setup_v21_1h_env(
        tmp_path / "case_short",
        monkeypatch,
        data_end="2024-01-15 22:00",
        holdout_end="2024-01-15",
    )
    code_short = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 4, "slow": 16, "band": 0.0}',
            "--split",
            "holdout",
            "--config",
            str(cfg_short),
            "--i-know-test-runs-once",
        ]
    )
    assert code_short == 2
    assert not called_backtest
    assert "earlier than required" in capsys.readouterr().err
    assert not ((tmp_path / "case_short" / "runs" / "holdout_lock.json").exists())

    # 3. Data covers past holdout_end -> succeeds, trims to holdout_end, records lock & gate
    monkeypatch.setattr(cli, "backtest", orig_backtest)
    cfg_ok = _setup_v21_1h_env(
        tmp_path / "case_ok",
        monkeypatch,
        data_end="2024-01-15 23:00",
        holdout_end="2024-01-14",
    )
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
            str(cfg_ok),
            "--i-know-test-runs-once",
        ]
    )
    assert code_ok == 0
    runs_dir = tmp_path / "case_ok" / "runs"
    lock = json.loads((runs_dir / "holdout_lock.json").read_text(encoding="utf-8"))
    rec = lock["sma_cross@1h"]
    assert rec["holdout_end"] == "2024-01-14"
    assert set(rec["data"].keys()) == {"AAAUSDT", "BBBUSDT"}
    for sym in ("AAAUSDT", "BBBUSDT"):
        assert rec["data"][sym]["split_first_date"] == "2024-01-08T00:00:00+00:00"
        assert rec["data"][sym]["split_last_date"] == "2024-01-14T23:00:00+00:00"
        assert rec["data"][sym]["split_rows"] == 7 * 24
        assert rec["data"][sym]["sha256"]

    run_dirs = list(runs_dir.glob("*_sma_cross_holdout_1h"))
    assert len(run_dirs) == 1
    val_json = json.loads((run_dirs[0] / "validation.json").read_text(encoding="utf-8"))
    assert "holdout_gate" in val_json["criteria"]
    assert val_json["criteria"]["verdict"] == val_json["criteria"]["holdout_gate"]["verdict"]
    assert val_json["statistics"]["multiple_testing"]["benchmark"] == "buy_hold_vol_matched"

    report_md = (run_dirs[0] / "report.md").read_text(encoding="utf-8")
    assert "## Holdout Gate (SPEC 8.1.2)" in report_md
    assert (
        "excess vs volatility-matched buy & hold (mean > 0 iff daily Sharpe > B&H daily Sharpe)"
        in report_md
    )
    assert "+3 bars execution delay" in report_md
    assert "+6 bars execution delay" in report_md
    assert "Fills on gap-filled bars (total across symbols):" in report_md


def test_record_holdout_lock_stores_data_fields(tmp_path: Path) -> None:
    cfg = {
        "market": {"symbols": ["AAAUSDT", "BBBUSDT"], "interval": "1h"},
        "split": {
            "train_end": "2023-12-31",
            "validation_end": "2024-01-07",
            "holdout_end": "2024-01-14",
            "final_split": "holdout",
        },
    }
    manifest = {
        "AAAUSDT": {
            "path": "data/AAAUSDT_1h.parquet",
            "sha256": "aaa_sha",
            "first_date": "2023-12-20T00:00:00+00:00",
            "last_date": "2024-01-15T23:00:00+00:00",
            "split_first_date": "2024-01-08T00:00:00+00:00",
            "split_last_date": "2024-01-14T23:00:00+00:00",
            "split_rows": 168,
            "filled_bars": 0,
            "fills_on_filled_bars": 0,
        },
        "BBBUSDT": {
            "path": "data/BBBUSDT_1h.parquet",
            "sha256": "bbb_sha",
            "first_date": "2023-12-20T00:00:00+00:00",
            "last_date": "2024-01-15T23:00:00+00:00",
            "split_first_date": "2024-01-08T00:00:00+00:00",
            "split_last_date": "2024-01-14T23:00:00+00:00",
            "split_rows": 168,
            "filled_bars": 1,
            "fills_on_filled_bars": 0,
        },
    }
    lock = cli.record_holdout_lock(
        strategy="donchian",
        interval="1h",
        params={"n_entry": 168, "n_exit": 48, "band": 0.003},
        config=cfg,
        runs_dir=tmp_path,
        git_commit="feedface",
        data_manifest=manifest,
    )
    rec = lock["donchian@1h"]
    assert rec["holdout_end"] == "2024-01-14"
    assert rec["git_commit"] == "feedface"
    assert rec["data"] == {
        "AAAUSDT": {
            "split_first_date": "2024-01-08T00:00:00+00:00",
            "split_last_date": "2024-01-14T23:00:00+00:00",
            "split_rows": 168,
            "sha256": "aaa_sha",
            "split_sha256": None,
        },
        "BBBUSDT": {
            "split_first_date": "2024-01-08T00:00:00+00:00",
            "split_last_date": "2024-01-14T23:00:00+00:00",
            "split_rows": 168,
            "sha256": "bbb_sha",
            "split_sha256": None,
        },
    }


def test_holdout_gate_pass_failures_positive_share_and_low_sample() -> None:
    base_port = {"total_return": 0.15, "max_drawdown": -0.10, "num_trades": 35}
    base_bh = {"total_return": 0.12, "max_drawdown": -0.20, "num_trades": 0}
    contrib_ok = {
        "per_coin": {
            "A": {"pnl": 300.0},
            "B": {"pnl": 200.0},
            "C": {"pnl": 100.0},
        }
    }

    # All-pass case
    g_pass = validation.holdout_gate(base_port, base_bh, 0.08, contrib_ok, min_round_trips=30)
    assert g_pass["checks"] == {"h1": True, "h2": True, "h3": True, "h4": True}
    assert g_pass["passed"] is True
    assert g_pass["verdict"] == "not eliminated"
    assert g_pass["best_coin_share"] == pytest.approx(0.5, rel=1e-12)
    assert g_pass["max_coin_share"] == pytest.approx(0.7, rel=1e-12)
    assert g_pass["num_trades"] == 35
    assert g_pass["low_sample_warning"] is False
    assert g_pass["note"] == "Passing this gate means 'not eliminated yet', not evidence."

    # h1 failing (total_return <= 0 -> h1 False and h4 False)
    g_h1 = validation.holdout_gate(
        dict(base_port, total_return=-0.02), base_bh, 0.01, contrib_ok, min_round_trips=30
    )
    assert g_h1["checks"]["h1"] is False
    assert g_h1["checks"]["h4"] is False
    assert g_h1["verdict"] == "eliminated"

    # h2 failing (portfolio drawdown worse than B&H: -0.25 < -0.20)
    g_h2 = validation.holdout_gate(
        dict(base_port, max_drawdown=-0.25), base_bh, 0.08, contrib_ok, min_round_trips=30
    )
    assert g_h2["checks"] == {"h1": True, "h2": False, "h3": True, "h4": True}
    assert g_h2["verdict"] == "eliminated"

    # h3 failing (return at 2x costs <= 0)
    g_h3 = validation.holdout_gate(base_port, base_bh, -0.01, contrib_ok, min_round_trips=30)
    assert g_h3["checks"] == {"h1": True, "h2": True, "h3": False, "h4": True}
    assert g_h3["verdict"] == "eliminated"

    # h4 failing (single coin > 70% of positive PnLs)
    contrib_conc = {"per_coin": {"A": {"pnl": 800.0}, "B": {"pnl": 200.0}}}
    g_h4 = validation.holdout_gate(base_port, base_bh, 0.08, contrib_conc, min_round_trips=30)
    assert g_h4["checks"] == {"h1": True, "h2": True, "h3": True, "h4": False}
    assert g_h4["best_coin_share"] == pytest.approx(0.8, rel=1e-12)
    assert g_h4["verdict"] == "eliminated"

    # h4 share computed on POSITIVE PnLs only:
    # A=+60, B=+40, C=-50 -> net PnL=+50, positive sum=100, share=60/100=0.60 <= 0.7 (NOT 60/50=1.2)
    contrib_mixed = {
        "per_coin": {
            "A": {"pnl": 60.0},
            "B": {"pnl": 40.0},
            "C": {"pnl": -50.0},
        }
    }
    g_pos_only = validation.holdout_gate(base_port, base_bh, 0.05, contrib_mixed, min_round_trips=30)
    assert g_pos_only["best_coin_share"] == pytest.approx(0.60, rel=1e-12)
    assert g_pos_only["checks"]["h4"] is True
    assert g_pos_only["verdict"] == "not eliminated"

    # low_sample_warning when num_trades < min_round_trips
    g_low = validation.holdout_gate(
        dict(base_port, num_trades=12), base_bh, 0.05, contrib_ok, min_round_trips=30
    )
    assert g_low["num_trades"] == 12
    assert g_low["low_sample_warning"] is True
    assert g_low["verdict"] == "not eliminated"


def test_criteria_holdout_uses_gate_and_validation_unchanged() -> None:
    coin_entry = {
        "metrics": {
            "total_return": 0.20,
            "sharpe": 1.1,
            "calmar": 1.2,
            "max_drawdown": -0.10,
            "num_trades": 5,
        },
        "return_2x": 0.10,
        "collapsed": False,
        "random_baseline": {"median_return": 0.05, "median_sharpe": 0.4},
    }
    per_coin = {"C1": coin_entry, "C2": coin_entry, "C3": coin_entry}
    bh_coin = {
        "total_return": 0.15,
        "sharpe": 0.8,
        "calmar": 0.6,
        "max_drawdown": -0.25,
        "num_trades": 0,
    }
    bh_per_coin = {s: bh_coin for s in per_coin}
    # Only 15 portfolio trades (< 30) -> standard c1-c7 verdict is "insufficient sample"
    port = {
        "total_return": 0.20,
        "sharpe": 1.1,
        "calmar": 1.2,
        "max_drawdown": -0.10,
        "num_trades": 15,
    }
    bh_port = bh_coin
    cfg = {"min_round_trips": 30, "min_coins_pass": 3}

    gate = validation.holdout_gate(
        port,
        bh_port,
        return_2x_portfolio=0.10,
        coin_contrib={"per_coin": {"C1": {"pnl": 100.0}, "C2": {"pnl": 100.0}, "C3": {"pnl": 100.0}}},
        min_round_trips=30,
    )
    assert gate["verdict"] == "not eliminated"

    res_ho = validation.criteria(
        per_coin, bh_per_coin, port, bh_port, cfg, split_name="holdout", holdout_gate=gate
    )
    assert res_ho["verdict"] == "not eliminated"
    assert res_ho["holdout_gate"] == gate
    assert res_ho["portfolio"]["checks"]["c4"] is False
    assert res_ho["coins_passing"] == 3

    # Validation split ignores holdout_gate and leaves verdict & keys unchanged
    res_val = validation.criteria(
        per_coin, bh_per_coin, port, bh_port, cfg, split_name="validation", holdout_gate=gate
    )
    assert "holdout_gate" not in res_val
    assert res_val["verdict"] == "insufficient sample"


def test_vol_matched_excess_scaled_bh_zero_and_fallback() -> None:
    rng = np.random.default_rng(2026)
    r_bh = rng.normal(0.002, 0.03, size=200)
    strat = np.column_stack([0.5 * r_bh, 0.5 * r_bh + 0.001])

    excess = validation.vol_matched_excess(strat, r_bh)
    assert excess.shape == strat.shape
    assert abs(float(np.mean(excess[:, 0]))) < 1e-12
    assert float(np.max(np.abs(excess[:, 0]))) < 1e-12
    assert float(np.mean(excess[:, 1])) == pytest.approx(0.001, abs=1e-12)

    # Zero-variance B&H falls back to raw excess r_k - r_bh
    const_bh = np.full(50, 0.001, dtype=np.float64)
    strat_small = rng.normal(0.003, 0.01, size=(50, 2))
    raw_fallback = validation.vol_matched_excess(strat_small, const_bh)
    assert np.allclose(raw_fallback, strat_small - const_bh[:, None], atol=1e-15)


def test_sweep_min_trades_select_skips_between_inference_and_select(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = _setup_v21_1h_env(
        tmp_path,
        monkeypatch,
        min_trades_inference=20,
        min_trades_select=30,
    )
    runs_dir = tmp_path / "runs"

    idx = pd.date_range("2023-12-20 00:00", "2023-12-31 23:00", freq="1h", tz="UTC")
    eq_series = pd.Series(np.linspace(1000.0, 1100.0, len(idx)), index=idx, name="equity")

    # Grid has 4 configs: (4,16), (4,24), (8,16), (8,24)
    # (4,16): Sharpe 3.0, 25 trades -> >= min_trades_inference(20) but < min_trades_select(30) -> SKIPPED
    # (4,24): Sharpe 2.5, 10 trades -> < 20 -> SKIPPED
    # (8,16): Sharpe 1.8, 32 trades -> >= 30 -> SELECTED
    # (8,24): Sharpe 1.2, 40 trades -> >= 30 -> eligible, lower Sharpe
    stats_map = {
        (4, 16): (3.0, 25),
        (4, 24): (2.5, 10),
        (8, 16): (1.8, 32),
        (8, 24): (1.2, 40),
    }

    def _fake_backtest(strategy, params, cfg, split_name, fee=None, slippage=None, loaded_data=None):
        shp, nt = stats_map[(params["fast"], params["slow"])]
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
    best = json.loads((sweep_dirs[0] / "best.json").read_text(encoding="utf-8"))
    assert best["params"] == {"fast": 8, "slow": 16, "band": 0.0}
    assert best["min_trades_inference"] == 20
    assert best["min_trades_select"] == 30
    assert best["min_trades_threshold"] == 30
    assert best["configs_eligible"] == 2

    # When min_trades_select exceeds all configs, best is None and message records both + effective
    cfg_none = cli.load_config(cfg_path)
    cfg_none["validation"]["min_trades_select"] = 50
    cfg_none_path = tmp_path / "v21_none.yaml"
    with open(cfg_none_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg_none, f)

    code2 = cli.main(
        ["sweep", "--strategy", "sma_cross", "--split", "train", "--config", str(cfg_none_path)]
    )
    assert code2 == 0
    out_txt = capsys.readouterr().out
    assert "min_trades_select=50" in out_txt
    sweep_dirs_all = sorted(runs_dir.glob("*_sma_cross_sweep_train_1h*"))
    best2 = json.loads((sweep_dirs_all[-1] / "best.json").read_text(encoding="utf-8"))
    assert best2["best"] is None
    assert best2["min_trades_inference"] == 20
    assert best2["min_trades_select"] == 50
    assert best2["min_trades_threshold"] == 50
    assert "min_trades_select=50" in best2["message"]
    assert "min_trades_inference=20" in best2["message"]


def test_fills_on_filled_bars_counts_and_renders(tmp_path: Path) -> None:
    df_a = _make_hourly_ohlcv("2024-01-01 00:00", "2024-01-03 23:00", seed=71)
    df_a["filled"] = False
    # buy_hold executes its buy fill on bar index 1 of split_df
    df_a.iloc[1, df_a.columns.get_loc("filled")] = True

    df_b = _make_hourly_ohlcv("2024-01-01 00:00", "2024-01-03 23:00", seed=72)
    # No "filled" column on df_b -> must default to 0

    cfg = {
        "market": {"symbols": ["AAAUSDT", "BBBUSDT"], "interval": "1h"},
        "costs": {"fee_per_side": 0.001, "slippage_per_side": 0.0005},
        "capital": {"initial_usdt": 1000},
        "split": {"train_end": "2024-01-03", "validation_end": "2024-01-03"},
    }
    loaded = {
        "AAAUSDT": (df_a, tmp_path / "AAAUSDT_1h.parquet", "sha_a"),
        "BBBUSDT": (df_b, tmp_path / "BBBUSDT_1h.parquet", "sha_b"),
    }

    res = cli.backtest("buy_hold", {}, cfg, "train", loaded_data=loaded)
    assert res["data_manifest"]["AAAUSDT"]["fills_on_filled_bars"] == 1
    assert res["data_manifest"]["BBBUSDT"]["fills_on_filled_bars"] == 0

    rendered = report._render_report_md(
        timestamp_utc="2026-12-05T00:00:00+00:00",
        strategy="buy_hold",
        split_name="train",
        config=cfg,
        data_manifest=res["data_manifest"],
        symbol_metrics=res["symbol_metrics"],
        portfolio_metrics=res["portfolio_metrics"],
        configs_tried=1,
        params={},
    )
    assert "- **Fills on gap-filled bars (total across symbols):** `1`" in rendered


def test_split_sha256_ignores_rows_outside_split() -> None:
    idx = pd.date_range("2024-01-01", periods=48, freq="1h", tz="UTC")
    df = pd.DataFrame(
        {"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10.0}, index=idx
    )
    part = df.iloc[:24]
    grown = pd.concat([df, df.iloc[-1:].set_axis([idx[-1] + pd.Timedelta(hours=1)])])
    assert cli.split_sha256(part) == cli.split_sha256(grown.iloc[:24])
    changed = part.copy()
    changed.iloc[5, 3] = 1.6
    assert cli.split_sha256(changed) != cli.split_sha256(part)
