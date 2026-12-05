"""Unit tests for Phase 2 strategies, parameter constraints, and grid expansion."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from crypto_bt import cli
from crypto_bt.strategies import STRATEGIES, donchian, expand_grid, rsi_mr, sma_cross


def _df_from_ohlc(
    open_: list[float],
    high: list[float],
    low: list[float],
    close: list[float],
) -> pd.DataFrame:
    idx = pd.date_range("2020-01-01", periods=len(close), freq="D", tz="UTC", name="open_time")
    return pd.DataFrame(
        {
            "open": np.asarray(open_, dtype=np.float64),
            "high": np.asarray(high, dtype=np.float64),
            "low": np.asarray(low, dtype=np.float64),
            "close": np.asarray(close, dtype=np.float64),
            "volume": np.full(len(close), 100.0, dtype=np.float64),
        },
        index=idx,
    )


def _df_from_close(close: list[float]) -> pd.DataFrame:
    return _df_from_ohlc(close, close, close, close)


def test_strategies_registry_contains_all_phase2_strategies() -> None:
    assert {"buy_hold", "sma_cross", "donchian", "rsi_mr"}.issubset(STRATEGIES.keys())


def test_sma_cross_known_crossing_day() -> None:
    # fast=2, slow=4:
    # t=0..2: warm-up NaN -> 0
    # t=3: SMA2=10.0, SMA4=10.0 -> 0
    # t=4: SMA2=15.0, SMA4=12.5 -> 1 (crosses up)
    # t=5: SMA2=20.0, SMA4=15.0 -> 1
    # t=6: SMA2=15.0, SMA4=15.0 -> 0 (equal, exits)
    # t=7: SMA2=10.0, SMA4=15.0 -> 0
    df = _df_from_close([10.0, 10.0, 10.0, 10.0, 20.0, 20.0, 10.0, 10.0])
    sig = sma_cross.signals(df, fast=2, slow=4)

    assert sig.dtype == np.int64
    assert sig.index.equals(df.index)
    assert sig.to_list() == [0, 0, 0, 0, 1, 1, 0, 0]


def test_donchian_synthetic_breakout_and_exit() -> None:
    # n_entry=5, n_exit=2:
    # t=0..4: flat at 100 -> upper is NaN -> 0
    # t=5: close=105 > upper=max(high[0..4])=100 -> fires 1 on day 5
    # t=6: close=103 >= lower=min(low[4..5])=100 -> holds 1
    # t=7: close=101 >= lower=min(low[5..6])=100 -> holds 1
    # t=8: close=99  <  lower=min(low[6..7])=101 -> exits to 0 on day 8
    # t=9: close=104 <= upper=max(high[4..8])=106 -> stays 0
    df = _df_from_ohlc(
        open_=[100, 100, 100, 100, 100, 100, 105, 103, 101, 99],
        high=[100, 100, 100, 100, 100, 106, 106, 104, 101, 105],
        low=[100, 100, 100, 100, 100, 100, 102, 101, 99, 99],
        close=[100, 100, 100, 100, 100, 105, 103, 101, 99, 104],
    )
    sig = donchian.signals(df, n_entry=5, n_exit=2)

    assert sig.dtype == np.int64
    assert sig.index.equals(df.index)
    assert sig.to_list() == [0, 0, 0, 0, 0, 1, 1, 1, 0, 0]


def test_rsi_wilder_hand_computed_reference() -> None:
    # Hand-computed Wilder RSI with period=2 (alpha=0.5):
    # close = [100, 102, 100, 104, 100, 100]
    # delta = [NaN, +2, -2, +4, -4, 0]
    # avg_gain = [NaN, NaN(2.0), 1.0, 2.5, 1.25, 0.625]
    # avg_loss = [NaN, NaN(0.0), 1.0, 0.5, 2.25, 1.125]
    # RSI      = [NaN, NaN, 50.0, 500/6, 250/7, 250/7]
    close = pd.Series(
        [100.0, 102.0, 100.0, 104.0, 100.0, 100.0],
        index=pd.date_range("2020-01-01", periods=6, freq="D", tz="UTC", name="open_time"),
    )
    rsi = rsi_mr.compute_rsi(close, period=2)

    assert rsi.index.equals(close.index)
    assert np.isnan(rsi.iloc[0])
    assert np.isnan(rsi.iloc[1])
    assert rsi.iloc[2] == pytest.approx(50.0, rel=1e-12)
    assert rsi.iloc[3] == pytest.approx(500.0 / 6.0, rel=1e-12)
    assert rsi.iloc[4] == pytest.approx(250.0 / 7.0, rel=1e-12)
    assert rsi.iloc[5] == pytest.approx(250.0 / 7.0, rel=1e-12)


def test_rsi_all_gains_is_100_and_flat_is_50() -> None:
    idx = pd.date_range("2020-01-01", periods=6, freq="D", tz="UTC", name="open_time")
    all_gains = pd.Series([100.0, 101.0, 102.0, 103.0, 104.0, 105.0], index=idx)
    rsi_up = rsi_mr.compute_rsi(all_gains, period=3)

    assert np.isnan(rsi_up.iloc[:3]).all()
    assert rsi_up.iloc[3:].to_list() == pytest.approx([100.0, 100.0, 100.0], rel=1e-12)

    flat = pd.Series([100.0] * 6, index=idx)
    rsi_flat = rsi_mr.compute_rsi(flat, period=3)
    assert np.isnan(rsi_flat.iloc[:3]).all()
    assert rsi_flat.iloc[3:].to_list() == pytest.approx([50.0, 50.0, 50.0], rel=1e-12)


def test_rsi_mr_stateful_signals() -> None:
    # Extending the hand-computed period=2 series by close[6]=110 -> RSI[6] ~= 90.43 > 80.
    df = _df_from_close([100.0, 102.0, 100.0, 104.0, 100.0, 100.0, 110.0])
    sig = rsi_mr.signals(df, period=2, buy_th=40.0, sell_th=80.0)

    assert sig.dtype == np.int64
    assert sig.index.equals(df.index)
    assert sig.to_list() == [0, 0, 0, 0, 1, 1, 0]


def test_constraint_violations_raise_value_error() -> None:
    df = _df_from_close([100.0, 101.0, 102.0, 103.0, 104.0])

    with pytest.raises(ValueError):
        sma_cross.signals(df, fast=20, slow=20)
    with pytest.raises(ValueError):
        sma_cross.signals(df, fast=30, slow=20)

    with pytest.raises(ValueError):
        donchian.signals(df, n_entry=10, n_exit=10)
    with pytest.raises(ValueError):
        donchian.signals(df, n_entry=10, n_exit=15)

    with pytest.raises(ValueError):
        rsi_mr.signals(df, period=14, buy_th=60, sell_th=60)
    with pytest.raises(ValueError):
        rsi_mr.signals(df, period=14, buy_th=70, sell_th=50)


def test_grid_expansion_skips_invalid_configs() -> None:
    default_cfg_path = Path(__file__).resolve().parents[1] / "configs" / "default.yaml"
    cfg = cli.load_config(default_cfg_path)
    grids = cfg["strategies"]

    # sma_cross: 5 * 4 = 20 minus (50, 50) = 19
    sma_configs = expand_grid("sma_cross", grids["sma_cross"])
    assert len(sma_configs) == 19
    assert all(c["fast"] < c["slow"] for c in sma_configs)

    # donchian: 4 * 3 = 12 minus (10, 10), (10, 20), (20, 20) = 9
    don_configs = expand_grid("donchian", grids["donchian"])
    assert len(don_configs) == 9
    assert all(c["n_exit"] < c["n_entry"] for c in don_configs)

    # rsi_mr: 3 * 3 * 3 = 27 (all have buy_th < sell_th)
    rsi_configs = expand_grid("rsi_mr", grids["rsi_mr"])
    assert len(rsi_configs) == 27
    assert all(c["buy_th"] < c["sell_th"] for c in rsi_configs)

    # Also verify rsi_mr skips invalid configs when present in a custom grid
    custom_rsi = expand_grid("rsi_mr", {"period": [14], "buy_th": [30, 60], "sell_th": [50, 60]})
    assert custom_rsi == [
        {"period": 14, "buy_th": 30, "sell_th": 50},
        {"period": 14, "buy_th": 30, "sell_th": 60},
    ]
