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


def test_exposure_averaging_two_coins_and_n_symbols_validation() -> None:
    idx = pd.date_range("2020-01-01", periods=10, freq="D", tz="UTC", name="open_time")
    eq = pd.Series(1000.0, index=idx, name="equity")

    # Coin A held days 1..5 (4 days); Coin B held days 3..9 (6 days).
    # Union would be 8/10 = 0.8, but capital-averaged across 2 coins is (4 + 6) / (10 * 2) = 0.5.
    trades_two = [
        {"symbol": "A", "side": "buy", "index": 1, "fee": 0.0, "slippage_cost": 0.0, "pnl": None},
        {"symbol": "A", "side": "sell", "index": 5, "fee": 0.0, "slippage_cost": 0.0, "pnl": 10.0},
        {"symbol": "B", "side": "buy", "index": 3, "fee": 0.0, "slippage_cost": 0.0, "pnl": None},
        {"symbol": "B", "side": "sell", "index": 9, "fee": 0.0, "slippage_cost": 0.0, "pnl": 20.0},
    ]
    m_two = metrics.compute(eq, trades_two, initial=2000.0, n_symbols=2)
    assert m_two["exposure"] == pytest.approx(0.5, rel=1e-12)

    # Without n_symbols, denom defaults to symbols seen in trades (2) -> same 0.5
    m_inferred = metrics.compute(eq, trades_two, initial=2000.0)
    assert m_inferred["exposure"] == pytest.approx(0.5, rel=1e-12)

    # With 4 total symbols (2 with no trades), exposure is (4 + 6) / (10 * 4) = 0.25
    m_four = metrics.compute(eq, trades_two, initial=4000.0, n_symbols=4)
    assert m_four["exposure"] == pytest.approx(0.25, rel=1e-12)

    # Only Coin A trades (4 days) out of 2 symbols -> 4 / 20 = 0.2
    trades_one = trades_two[:2]
    m_one_of_two = metrics.compute(eq, trades_one, initial=2000.0, n_symbols=2)
    assert m_one_of_two["exposure"] == pytest.approx(0.2, rel=1e-12)

    # Single-symbol call without symbol key unchanged: 4 / 10 = 0.4
    trades_single = [
        {"side": "buy", "index": 1, "fee": 0.0, "slippage_cost": 0.0, "pnl": None},
        {"side": "sell", "index": 5, "fee": 0.0, "slippage_cost": 0.0, "pnl": 10.0},
    ]
    assert metrics.compute(eq, trades_single, initial=1000.0)["exposure"] == pytest.approx(0.4)

    # Late-starting coin: A held 5 of 10 days; B listed last 4 days and held all 4 (bars 6..10).
    # Pre-listing days count as not invested -> (5 + 4) / (10 * 2) = 0.45 (not mean(0.5, 1.0)=0.75).
    trades_late = [
        {"symbol": "A", "side": "buy", "index": 0, "fee": 0.0, "slippage_cost": 0.0, "pnl": None},
        {"symbol": "A", "side": "sell", "index": 5, "fee": 0.0, "slippage_cost": 0.0, "pnl": 0.0},
        {"symbol": "B", "side": "buy", "index": 6, "fee": 0.0, "slippage_cost": 0.0, "pnl": None},
    ]
    assert metrics.compute(eq, trades_late, initial=2000.0, n_symbols=2)["exposure"] == pytest.approx(
        0.45, rel=1e-12
    )

    # Validation errors on n_symbols
    with pytest.raises(ValueError):
        metrics.compute(eq, trades_two, initial=2000.0, n_symbols=0)
    with pytest.raises(ValueError):
        metrics.compute(eq, trades_two, initial=2000.0, n_symbols=-1)
    with pytest.raises(ValueError):
        metrics.compute(eq, trades_two, initial=2000.0, n_symbols=1)
    with pytest.raises(ValueError):
        metrics.compute(pd.Series(dtype="float64"), [], n_symbols=0)
