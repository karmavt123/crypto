"""Unit tests for trials ledger, test lock, CLI run/sweep, and manifest updates."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import cli, data, report, trials


def _make_synthetic_ohlcv(start: str, end: str, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, end, freq="D", tz="UTC", name="open_time")
    n = len(idx)
    t = np.arange(n, dtype=np.float64)
    wave = 100.0 + 0.03 * t + 30.0 * np.sin(2.0 * np.pi * t / 50.0)
    close = wave + rng.uniform(-0.4, 0.4, size=n)
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.0, 0.005, size=n))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.0, 0.005, size=n))
    volume = rng.uniform(50.0, 500.0, size=n)
    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "quote_volume": volume * close,
            "trades": rng.integers(100, 1000, size=n, dtype=np.int64),
        },
        index=idx,
    )


def _setup_synthetic_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    runs_dir = tmp_path / "runs"
    symbols = ["AAAUSDT", "BBBUSDT"]

    for i, sym in enumerate(symbols):
        df = _make_synthetic_ohlcv("2021-10-01", "2024-03-31", seed=10 + i)
        p = data.processed_path(sym, interval="1d", data_dir=data_dir)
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
        "market": {"symbols": symbols, "interval": "1d"},
        "costs": {"fee_per_side": 0.001, "slippage_per_side": 0.0005},
        "capital": {"initial_usdt": 1000},
        "split": {"train_end": "2021-12-31", "validation_end": "2023-12-31"},
        "strategies": {
            "sma_cross": {"fast": [5, 20], "slow": [20, 40]},
            "donchian": {"n_entry": [10, 20], "n_exit": [5, 10]},
            "rsi_mr": {"period": [7, 14], "buy_th": [30], "sell_th": [70]},
        },
        "validation": {
            "seed": 42,
            "random_runs": 15,
            "cost_multipliers": [0, 1, 2, 3],
            "param_shift": 0.2,
            "circuit_breaker_thresholds": [0.20, 0.30, 0.40],
            "min_round_trips": 30,
            "min_coins_pass": 3,
            "bootstrap_runs": 60,
            "bootstrap_mean_block": 10,
            "pbo_blocks": 8,
            "dsr_threshold": 0.95,
        },
    }
    cfg_path = tmp_path / "config.yaml"
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f)
    return cfg_path


def test_trials_ledger_counts_distinct_pairs(tmp_path: Path) -> None:
    ledger = tmp_path / "trials.jsonl"
    assert trials.load(ledger) == []
    assert trials.configs_tried(ledger) == 0

    trials.record("sma_cross", {"fast": 10, "slow": 50}, "train", 0.05, path=ledger)
    assert trials.configs_tried(ledger) == 1

    # Same config with different key order and split must count only once
    trials.record("sma_cross", {"slow": 50, "fast": 10}, "validation", 0.02, path=ledger)
    assert trials.configs_tried(ledger) == 1

    # Different params increments count
    trials.record("sma_cross", {"fast": 20, "slow": 50}, "train", None, path=ledger)
    assert trials.configs_tried(ledger) == 2

    # buy_hold counts too
    trials.record("buy_hold", {}, "train", 0.03, path=ledger)
    assert trials.configs_tried(ledger) == 3

    entries = trials.load(ledger)
    assert len(entries) == 4
    for entry in entries:
        assert set(entry.keys()) == {"timestamp", "strategy", "params", "split", "sharpe_daily", "num_trades", "interval"}
    assert entries[2]["sharpe_daily"] is None


def test_compute_sharpe_daily() -> None:
    idx = pd.date_range("2020-01-01", periods=3, freq="D", tz="UTC")
    flat = pd.Series([1000.0, 1000.0, 1000.0], index=idx)
    assert trials.compute_sharpe_daily(flat) is None

    too_short = pd.Series([1000.0, 1100.0], index=idx[:2])
    assert trials.compute_sharpe_daily(too_short) is None

    # Daily returns: [0.10, 0.20] -> mean=0.15, std(ddof=1)=0.05*sqrt(2) -> 3/sqrt(2)
    eq = pd.Series([100.0, 110.0, 132.0], index=idx)
    assert trials.compute_sharpe_daily(eq) == pytest.approx(3.0 / np.sqrt(2.0), rel=1e-12)


def test_test_lock_refuses_second_test_run_for_same_strategy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = _setup_synthetic_env(tmp_path, monkeypatch)
    monkeypatch.setattr(report, "_git_dirty", lambda: False)
    runs_dir = tmp_path / "runs"

    code1 = cli.main(
        [
            "validate",
            "--strategy",
            "buy_hold",
            "--split",
            "test",
            "--config",
            str(cfg_path),
            "--i-know-test-runs-once",
        ]
    )
    assert code1 == 0

    lock_path = runs_dir / "test_lock.json"
    assert lock_path.exists()
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    assert "buy_hold" in lock
    assert lock["buy_hold"]["params"] == {}
    assert "timestamp" in lock["buy_hold"]

    # Second test run for the same strategy must be refused
    code2 = cli.main(
        [
            "validate",
            "--strategy",
            "buy_hold",
            "--split",
            "test",
            "--config",
            str(cfg_path),
            "--i-know-test-runs-once",
        ]
    )
    assert code2 != 0
    captured = capsys.readouterr()
    assert "buy_hold" in captured.err

    # A different strategy can still run test once, then is locked too
    code3 = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 5, "slow": 20}',
            "--split",
            "test",
            "--config",
            str(cfg_path),
            "--i-know-test-runs-once",
        ]
    )
    assert code3 == 0

    code4 = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 5, "slow": 40}',
            "--split",
            "test",
            "--config",
            str(cfg_path),
            "--i-know-test-runs-once",
        ]
    )
    assert code4 != 0


def test_run_split_test_refuses_and_directs_to_validate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = _setup_synthetic_env(tmp_path, monkeypatch)
    runs_dir = tmp_path / "runs"

    code = cli.main(
        [
            "run",
            "--strategy",
            "buy_hold",
            "--split",
            "test",
            "--config",
            str(cfg_path),
            "--i-know-test-runs-once",
        ]
    )
    assert code != 0
    captured = capsys.readouterr()
    assert "validate" in captured.err.lower()
    assert not (runs_dir / "test_lock.json").exists()

    code_no_flag = cli.main(
        [
            "run",
            "--strategy",
            "buy_hold",
            "--split",
            "test",
            "--config",
            str(cfg_path),
        ]
    )
    assert code_no_flag != 0
    captured2 = capsys.readouterr()
    assert "validate" in captured2.err.lower()
    assert not (runs_dir / "test_lock.json").exists()


def test_run_writes_manifest_fixes_and_updates_ledger(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = _setup_synthetic_env(tmp_path, monkeypatch)
    runs_dir = tmp_path / "runs"

    code = cli.main(
        [
            "run",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 5, "slow": 20}',
            "--split",
            "train",
            "--config",
            str(cfg_path),
        ]
    )
    assert code == 0

    run_dirs = list(runs_dir.glob("*_sma_cross_train"))
    assert len(run_dirs) == 1
    manifest = json.loads((run_dirs[0] / "manifest.json").read_text(encoding="utf-8"))

    assert "git_dirty" in manifest
    assert manifest["git_dirty"] is None or isinstance(manifest["git_dirty"], bool)
    assert manifest["python_version"] == platform.python_version()
    assert manifest["package_versions"] == {
        "numpy": np.__version__,
        "pandas": pd.__version__,
    }
    expected_cfg_sha = hashlib.sha256(
        json.dumps(manifest["config"], sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    assert manifest["config_sha256"] == expected_cfg_sha
    assert manifest["params"] == {"fast": 5, "slow": 20}
    assert manifest["seed"] is None
    assert manifest["configs_tried"] == 1
    assert (run_dirs[0] / "portfolio" / "equity.png").stat().st_size > 0

    # Same config on validation does not inflate configs_tried
    code2 = cli.main(
        [
            "run",
            "--strategy",
            "sma_cross",
            "--params",
            '{"slow": 20, "fast": 5}',
            "--split",
            "validation",
            "--config",
            str(cfg_path),
        ]
    )
    assert code2 == 0
    val_dirs = list(runs_dir.glob("*_sma_cross_validation"))
    val_manifest = json.loads((val_dirs[0] / "manifest.json").read_text(encoding="utf-8"))
    assert val_manifest["configs_tried"] == 1


def test_sweep_evaluates_grid_writes_outputs_and_rejects_test(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = _setup_synthetic_env(tmp_path, monkeypatch)
    runs_dir = tmp_path / "runs"

    # test split must not be allowed for sweep
    with pytest.raises(SystemExit) as exc_info:
        cli.main(
            [
                "sweep",
                "--strategy",
                "sma_cross",
                "--split",
                "test",
                "--config",
                str(cfg_path),
            ]
        )
    assert exc_info.value.code != 0

    code = cli.main(
        [
            "sweep",
            "--strategy",
            "sma_cross",
            "--split",
            "train",
            "--config",
            str(cfg_path),
        ]
    )
    assert code == 0

    sweep_dirs = list(runs_dir.glob("*_sma_cross_sweep_train"))
    assert len(sweep_dirs) == 1
    sweep_dir = sweep_dirs[0]

    df = pd.read_csv(sweep_dir / "sweep.csv")
    # Grid fast=[5,20], slow=[20,40] -> 3 valid configs (skipping fast=20, slow=20)
    assert len(df) == 3
    for prefix in ("AAAUSDT", "BBBUSDT", "portfolio"):
        for field in ("total_return", "sharpe", "max_drawdown", "num_trades"):
            assert f"{prefix}_{field}" in df.columns
    assert "params" in df.columns

    best = json.loads((sweep_dir / "best.json").read_text(encoding="utf-8"))
    assert best["strategy"] == "sma_cross"
    assert best["split"] == "train"
    assert best["configs_evaluated"] == 3
    assert best["configs_tried"] == 3
    assert trials.canonical_params(best["params"]) == df.iloc[0]["params"]

    ledger_entries = trials.load(runs_dir / "trials.jsonl")
    assert len(ledger_entries) == 3
    assert trials.configs_tried(runs_dir / "trials.jsonl") == 3


def test_sharpe_sort_key_sorts_none_last() -> None:
    items = [
        {"name": "none", "portfolio_metrics": {"sharpe": None}},
        {"name": "neg", "portfolio_metrics": {"sharpe": -0.5}},
        {"name": "high", "portfolio_metrics": {"sharpe": 1.2}},
        {"name": "mid", "portfolio_metrics": {"sharpe": 0.3}},
    ]
    ordered = sorted(items, key=cli._sharpe_sort_key)
    assert [x["name"] for x in ordered] == ["high", "mid", "neg", "none"]


def test_run_dir_collision_creates_unique_folders(tmp_path: Path) -> None:
    idx = pd.date_range("2023-01-01", periods=3, freq="D", tz="UTC", name="open_time")
    eq = pd.Series([1000.0, 1010.0, 1020.0], index=idx, name="equity")
    metrics_stub = {
        "total_return": 0.02,
        "cagr": 0.0,
        "max_drawdown": 0.0,
        "max_drawdown_duration_days": 0,
        "sharpe": None,
        "sortino": None,
        "calmar": None,
        "num_trades": 0,
        "win_rate": None,
        "avg_pnl": None,
        "exposure": 0.0,
        "total_costs_pct": 0.0,
    }
    data_manifest = {
        "AAAUSDT": {
            "path": "data/AAAUSDT_1d.parquet",
            "sha256": "abc",
            "first_date": idx[0].isoformat(),
            "last_date": idx[-1].isoformat(),
            "split_first_date": idx[0].isoformat(),
            "split_last_date": idx[-1].isoformat(),
            "split_rows": 3,
        }
    }
    cfg = {
        "costs": {"fee_per_side": 0.001, "slippage_per_side": 0.0005},
        "capital": {"initial_usdt": 1000},
    }
    ts = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    runs_dir = tmp_path / "runs"

    dir1 = report.write_run(
        strategy="buy_hold",
        split_name="train",
        config=cfg,
        symbol_equities={"AAAUSDT": eq},
        symbol_trades={"AAAUSDT": []},
        symbol_metrics={"AAAUSDT": metrics_stub},
        portfolio_equity=eq,
        portfolio_trades=[],
        portfolio_metrics=metrics_stub,
        data_manifest=data_manifest,
        runs_dir=runs_dir,
        timestamp=ts,
    )
    dir2 = report.write_run(
        strategy="buy_hold",
        split_name="train",
        config=cfg,
        symbol_equities={"AAAUSDT": eq},
        symbol_trades={"AAAUSDT": []},
        symbol_metrics={"AAAUSDT": metrics_stub},
        portfolio_equity=eq,
        portfolio_trades=[],
        portfolio_metrics=metrics_stub,
        data_manifest=data_manifest,
        runs_dir=runs_dir,
        timestamp=ts,
    )
    dir3 = report.write_run(
        strategy="buy_hold",
        split_name="train",
        config=cfg,
        symbol_equities={"AAAUSDT": eq},
        symbol_trades={"AAAUSDT": []},
        symbol_metrics={"AAAUSDT": metrics_stub},
        portfolio_equity=eq,
        portfolio_trades=[],
        portfolio_metrics=metrics_stub,
        data_manifest=data_manifest,
        runs_dir=runs_dir,
        timestamp=ts,
    )

    assert dir1.name == "20260102T030405Z_buy_hold_train"
    assert dir2.name == "20260102T030405Z_buy_hold_train_2"
    assert dir3.name == "20260102T030405Z_buy_hold_train_3"
    for d in (dir1, dir2, dir3):
        assert (d / "manifest.json").exists()
        assert (d / "report.md").exists()


def test_validate_dirty_git_refuses_test_and_warns_non_test(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = _setup_synthetic_env(tmp_path, monkeypatch)
    runs_dir = tmp_path / "runs"

    # Dirty repo (True): --split test refused with exit 2 and no lock written
    monkeypatch.setattr(report, "_git_dirty", lambda: True)
    code_dirty = cli.main(
        [
            "validate",
            "--strategy",
            "buy_hold",
            "--split",
            "test",
            "--config",
            str(cfg_path),
            "--i-know-test-runs-once",
        ]
    )
    assert code_dirty == 2
    err_dirty = capsys.readouterr().err
    assert "--allow-dirty" in err_dirty
    assert not (runs_dir / "test_lock.json").exists()

    # Unknown git status (None): treated same as dirty for --split test
    monkeypatch.setattr(report, "_git_dirty", lambda: None)
    code_none = cli.main(
        [
            "validate",
            "--strategy",
            "buy_hold",
            "--split",
            "test",
            "--config",
            str(cfg_path),
            "--i-know-test-runs-once",
        ]
    )
    assert code_none == 2
    err_none = capsys.readouterr().err
    assert "--allow-dirty" in err_none
    assert not (runs_dir / "test_lock.json").exists()

    # Non-test split when dirty: prints warning to stderr and still succeeds
    monkeypatch.setattr(report, "_git_dirty", lambda: True)
    code_train = cli.main(
        [
            "validate",
            "--strategy",
            "buy_hold",
            "--split",
            "train",
            "--config",
            str(cfg_path),
        ]
    )
    assert code_train == 0
    err_train = capsys.readouterr().err
    assert "warning" in err_train.lower()


def test_validate_test_split_allow_dirty_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = _setup_synthetic_env(tmp_path, monkeypatch)
    runs_dir = tmp_path / "runs"
    monkeypatch.setattr(report, "_git_dirty", lambda: True)

    code = cli.main(
        [
            "validate",
            "--strategy",
            "buy_hold",
            "--split",
            "test",
            "--config",
            str(cfg_path),
            "--i-know-test-runs-once",
            "--allow-dirty",
        ]
    )
    assert code == 0
    err = capsys.readouterr().err
    assert "warning" in err.lower()
    lock = json.loads((runs_dir / "test_lock.json").read_text(encoding="utf-8"))
    assert "buy_hold" in lock
