"""Unit tests for performance metrics and CLI split/test-guard behavior."""

from __future__ import annotations

import pandas as pd
import pytest

from crypto_bt import cli, metrics


def test_metrics_zero_trades_flat_equity() -> None:
    idx = pd.date_range("2020-01-01", periods=10, freq="D", tz="UTC", name="open_time")
    flat = pd.Series(1000.0, index=idx, name="equity")

    m = metrics.compute(flat, [])

    assert m["total_return"] == pytest.approx(0.0)
    assert m["cagr"] == pytest.approx(0.0)
    assert m["max_drawdown"] == pytest.approx(0.0)
    assert m["max_drawdown_duration_days"] == 0
    assert m["sharpe"] is None
    assert m["sortino"] is None
    assert m["calmar"] is None
    assert m["num_trades"] == 0
    assert m["win_rate"] is None
    assert m["avg_pnl"] is None
    assert m["exposure"] == pytest.approx(0.0)
    assert m["total_costs_pct"] == pytest.approx(0.0)


def test_metrics_unrecovered_drawdown_and_round_trip() -> None:
    idx = pd.date_range("2020-01-01", periods=5, freq="D", tz="UTC", name="open_time")
    # Peak at day 1 (1200), then underwater on days 2, 3, 4 (unrecovered = 3 days)
    eq = pd.Series([1000.0, 1200.0, 1080.0, 960.0, 1100.0], index=idx, name="equity")
    trades = [
        {"side": "buy", "index": 1, "fee": 1.0, "slippage_cost": 0.5, "pnl": None},
        {"side": "sell", "index": 4, "fee": 1.1, "slippage_cost": 0.55, "pnl": 100.0},
    ]

    m = metrics.compute(eq, trades, initial=1000.0)

    assert m["total_return"] == pytest.approx(0.10)
    assert m["max_drawdown"] == pytest.approx(960.0 / 1200.0 - 1.0)
    assert m["max_drawdown_duration_days"] == 3
    assert m["sharpe"] is not None
    assert m["sortino"] is not None
    assert m["calmar"] is not None
    assert m["num_trades"] == 1
    assert m["win_rate"] == pytest.approx(1.0)
    assert m["avg_pnl"] == pytest.approx(100.0)
    assert m["exposure"] == pytest.approx(3.0 / 5.0)
    assert m["total_costs_pct"] == pytest.approx((1.0 + 0.5 + 1.1 + 0.55) / 1000.0)


def test_split_warmup_and_boundaries() -> None:
    idx = pd.date_range("2021-12-30", "2024-01-03", freq="D", tz="UTC", name="open_time")
    df = pd.DataFrame({"close": range(len(idx))}, index=idx)
    cfg = {"split": {"train_end": "2021-12-31", "validation_end": "2023-12-31"}}

    train_warm, train_slice = cli.split(df, cfg, "train")
    assert train_warm.index[-1] == pd.Timestamp("2021-12-31", tz="UTC")
    assert train_slice.index.equals(train_warm.index)

    val_warm, val_slice = cli.split(df, cfg, "validation")
    assert val_warm.index[0] == pd.Timestamp("2021-12-30", tz="UTC")
    assert val_warm.index[-1] == pd.Timestamp("2023-12-31", tz="UTC")
    assert val_slice.index[0] == pd.Timestamp("2022-01-01", tz="UTC")
    assert val_slice.index[-1] == pd.Timestamp("2023-12-31", tz="UTC")

    test_warm, test_slice = cli.split(df, cfg, "test")
    assert test_warm.index[0] == pd.Timestamp("2021-12-30", tz="UTC")
    assert test_warm.index[-1] == pd.Timestamp("2024-01-03", tz="UTC")
    assert test_slice.index[0] == pd.Timestamp("2024-01-01", tz="UTC")
    assert test_slice.index[-1] == pd.Timestamp("2024-01-03", tz="UTC")


def test_cli_blocks_test_split_without_flag(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["run", "--strategy", "buy_hold", "--split", "test"])
    assert code != 0
    captured = capsys.readouterr()
    assert "--i-know-test-runs-once" in captured.err
