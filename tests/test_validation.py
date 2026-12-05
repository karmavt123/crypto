"""Unit and end-to-end CLI tests for Phase 3a and 3b validation."""

from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import cli, data, engine, metrics, portfolio, report, trials, validation


def _count_one_runs(arr: np.ndarray) -> int:
    if len(arr) == 0:
        return 0
    padded = np.concatenate(([0], arr, [0]))
    return int(np.sum((padded[1:] == 1) & (padded[:-1] == 0)))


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
        df = _make_synthetic_ohlcv("2021-01-01", "2024-06-30", seed=100 + i)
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
        "split": {"train_end": "2022-06-30", "validation_end": "2023-12-31"},
        "strategies": {
            "sma_cross": {"fast": [5, 20], "slow": [20, 40]},
            "donchian": {"n_entry": [10, 20], "n_exit": [5, 10]},
            "rsi_mr": {"period": [7, 14], "buy_th": [30], "sell_th": [70]},
        },
        "validation": {
            "seed": 42,
            "random_runs": 25,
            "cost_multipliers": [0, 1, 2, 3],
            "param_shift": 0.2,
            "circuit_breaker_thresholds": [0.20, 0.30, 0.40],
            "min_round_trips": 30,
            "min_coins_pass": 3,
            "bootstrap_runs": 80,
            "bootstrap_mean_block": 10,
            "pbo_blocks": 8,
            "dsr_threshold": 0.95,
        },
    }
    cfg_path = tmp_path / "config.yaml"
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f)
    return cfg_path


def test_random_signals_preserves_runs_exposure_and_reproducibility() -> None:
    signals = [
        np.array([0, 0, 1, 1, 1, 0, 1, 0, 0, 0, 1, 1, 0], dtype=np.int64),
        np.array([1, 1, 0, 1, 0, 0, 1, 1, 1, 0, 0, 1], dtype=np.int64),
        np.array([0, 1, 0, 0, 1, 1, 0, 0, 0, 1, 1, 1, 1], dtype=np.int64),
    ]
    for sig in signals:
        orig_prefix = sig[:-1]
        orig_ones = int(np.sum(orig_prefix))
        orig_one_runs = _count_one_runs(orig_prefix)

        out = validation.random_signals(sig, n_runs=20, rng=np.random.default_rng(7))
        assert len(out) == 20
        for rs in out:
            assert rs.shape == sig.shape
            assert rs[-1] == sig[-1]
            assert rs[0] == sig[0]
            assert int(np.sum(rs[:-1])) == orig_ones
            assert _count_one_runs(rs[:-1]) == orig_one_runs

    # Long signal with varied run lengths should produce distinct permutations
    long_runs = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    pieces = []
    for i, length in enumerate(long_runs):
        pieces.append(np.full(length, i % 2, dtype=np.int64))
    long_sig = np.concatenate(pieces + [np.array([1], dtype=np.int64)])

    run_a = validation.random_signals(long_sig, n_runs=15, rng=np.random.default_rng(42))
    run_b = validation.random_signals(long_sig, n_runs=15, rng=np.random.default_rng(42))
    for a, b in zip(run_a, run_b):
        assert np.array_equal(a, b)
    assert any(not np.array_equal(a, long_sig) for a in run_a)

    # Degenerate signals (all 0s or all 1s in signal[:-1]) return exact copies
    all_ones = np.array([1, 1, 1, 1, 0], dtype=np.int64)
    copies = validation.random_signals(all_ones, n_runs=3, rng=np.random.default_rng(1))
    assert len(copies) == 3
    for c in copies:
        assert np.array_equal(c, all_ones)
        assert c is not all_ones


def test_random_baseline_returns_arrays_medians_and_percentiles() -> None:
    df = _make_synthetic_ohlcv("2022-01-01", "2022-09-30", seed=5)
    sig = np.zeros(len(df), dtype=np.int64)
    for start in range(10, len(df) - 15, 25):
        sig[start : start + 10] = 1

    res1 = validation.random_baseline(
        df["open"].to_numpy(),
        df["close"].to_numpy(),
        sig,
        fee=0.001,
        slippage=0.0005,
        initial=1000.0,
        n_runs=30,
        rng=np.random.default_rng(99),
    )
    res2 = validation.random_baseline(
        df["open"].to_numpy(),
        df["close"].to_numpy(),
        sig,
        fee=0.001,
        slippage=0.0005,
        initial=1000.0,
        n_runs=30,
        rng=np.random.default_rng(99),
    )
    assert len(res1["returns"]) == 30
    assert res1["n_valid_sharpe"] == len(res1["sharpes"])
    assert np.array_equal(res1["returns"], res2["returns"])
    assert np.array_equal(res1["sharpes"], res2["sharpes"])
    assert res1["median_return"] == pytest.approx(float(np.median(res1["returns"])))
    assert 0.0 <= res1["return_percentile"] <= 1.0
    assert 0.0 <= res1["sharpe_percentile"] <= 1.0


def test_break_even_multiplier_known_analytical_and_edge_cases() -> None:
    # Single round trip: buy at open[1]=100, sell at open[2]=121 (gross gain 21%).
    # With slippage=0: (1.21) * (1 - m*f)^2 = 1 => m = (1 - 1/1.1) / f = 1 / (11 * f).
    open_ = np.array([100.0, 100.0, 121.0, 121.0])
    close = np.array([100.0, 100.0, 121.0, 121.0])
    signal = np.array([1, 0, 0, 0], dtype=np.int64)
    fee = 0.001

    res_exact = validation.break_even_multiplier(
        open_, close, signal, fee=fee, slippage=0.0, initial=1000.0
    )
    expected_m = 1.0 / (11.0 * fee)
    assert res_exact["status"] == "break_even"
    assert res_exact["multiplier"] == pytest.approx(expected_m, rel=1e-12)
    assert res_exact["m_max"] == pytest.approx(0.5 / fee, rel=1e-12)

    # With both fee and slippage positive, net return at returned m must be ~0
    slip = 0.0005
    res_both = validation.break_even_multiplier(
        open_, close, signal, fee=fee, slippage=slip, initial=1000.0
    )
    assert res_both["status"] == "break_even"
    m_both = res_both["multiplier"]
    assert m_both is not None and m_both > 0.0
    assert res_both["m_max"] == pytest.approx(0.5 / max(fee, slip), rel=1e-12)
    eq_at_m, _ = engine.run(open_, close, signal, fee=m_both * fee, slippage=m_both * slip, initial=1000.0)
    assert eq_at_m[-1] / 1000.0 - 1.0 == pytest.approx(0.0, abs=1e-12)

    # State 1: losing trade at m=0 -> unprofitable_at_zero_cost, multiplier=None
    open_loss = np.array([100.0, 100.0, 90.0, 90.0])
    close_loss = np.array([100.0, 100.0, 90.0, 90.0])
    res_loss = validation.break_even_multiplier(
        open_loss, close_loss, signal, fee=fee, slippage=slip, initial=1000.0
    )
    assert res_loss == {
        "status": "unprofitable_at_zero_cost",
        "multiplier": None,
        "m_max": pytest.approx(0.5 / max(fee, slip), rel=1e-12),
    }

    # State 3a: huge gain still positive at m_max -> above_max, multiplier=None, finite m_max
    open_huge = np.array([100.0, 100.0, 10000.0, 10000.0])
    close_huge = np.array([100.0, 100.0, 10000.0, 10000.0])
    res_huge = validation.break_even_multiplier(
        open_huge, close_huge, signal, fee=fee, slippage=slip, initial=1000.0
    )
    assert res_huge == {
        "status": "above_max",
        "multiplier": None,
        "m_max": pytest.approx(0.5 / max(fee, slip), rel=1e-12),
    }

    # State 3b: profitable with zero fee and zero slippage -> above_max, m_max=None
    res_zero_cost = validation.break_even_multiplier(
        open_, close, signal, fee=0.0, slippage=0.0, initial=1000.0
    )
    assert res_zero_cost == {
        "status": "above_max",
        "multiplier": None,
        "m_max": None,
    }

    # Verify render strings for all states
    rendered = "\n".join(
        validation.render_validation_sections(
            {
                "symbols": ["A", "B", "C"],
                "seed": 1,
                "random_runs": 1,
                "cost_sensitivity": {},
                "break_even": {
                    "per_coin": {
                        "A": {"status": "unprofitable_at_zero_cost", "multiplier": None, "m_max": 500.0, "cost_per_side": None},
                        "B": {"status": "above_max", "multiplier": None, "m_max": 500.0, "cost_per_side": None},
                        "C": {"status": "above_max", "multiplier": None, "m_max": None, "cost_per_side": None},
                    },
                    "portfolio": {"status": "break_even", "multiplier": 12.34, "m_max": 500.0, "cost_per_side": 0.01851},
                },
                "param_sensitivity": {
                    "shift": 0.2,
                    "neighbours": [],
                    "collapsed_per_coin": {"A": False, "B": False, "C": False},
                    "collapsed_portfolio": False,
                },
                "random_baseline": {
                    s: {
                        "n_runs": 1,
                        "n_valid_sharpe": 0,
                        "strategy_return": 0.0,
                        "strategy_sharpe": None,
                        "median_return": 0.0,
                        "median_sharpe": None,
                        "return_percentile": 0.0,
                        "sharpe_percentile": None,
                    }
                    for s in ("A", "B", "C")
                },
                "yearly": {"per_coin": {s: [] for s in ("A", "B", "C")}, "portfolio": []},
                "circuit_breaker": {"per_coin": {s: [] for s in ("A", "B", "C")}, "portfolio": []},
                "criteria": {
                    "criteria_version": "v1.1",
                    "verdict_note": validation.VERDICT_NOTE,
                    "min_round_trips": 30,
                    "min_coins_pass": 3,
                    "coins_passing": 0,
                    "total_coins": 3,
                    "verdict": "insufficient sample",
                    "per_coin": {
                        s: {
                            "checks": {"c1": False, "c2": False, "c3": False, "c5": False, "c6": True, "c7": False},
                            "num_trades": 0,
                            "low_sample_warning": True,
                            "status": "fail",
                            "passed": False,
                        }
                        for s in ("A", "B", "C")
                    },
                    "portfolio": {
                        "checks": {"c1": False, "c2": False, "c3": False, "c4": False},
                        "num_trades": 0,
                        "passed": False,
                    },
                },
            }
        )
    )
    assert "unprofitable even at zero cost" in rendered
    assert "above m_max=500x (still profitable)" in rendered
    assert "still profitable (no costs to scale)" in rendered
    assert "12.34x" in rendered


def test_param_neighbours_generation_and_filtering() -> None:
    neighbours = validation.param_neighbours("sma_cross", {"fast": 10, "slow": 50}, shift=0.2)
    assert neighbours == [
        {"fast": 8, "slow": 50},
        {"fast": 12, "slow": 50},
        {"fast": 10, "slow": 40},
        {"fast": 10, "slow": 60},
    ]
    for cfg in neighbours:
        for val in cfg.values():
            assert type(val) is int

    # Constraint-violating neighbours (fast >= slow) are removed
    tight = validation.param_neighbours("sma_cross", {"fast": 45, "slow": 50}, shift=0.2)
    assert tight == [
        {"fast": 36, "slow": 50},
        {"fast": 45, "slow": 60},
    ]

    # Small parameter that rounds back to original is dropped
    small = validation.param_neighbours("sma_cross", {"fast": 1, "slow": 10}, shift=0.2)
    assert small == [
        {"fast": 1, "slow": 8},
        {"fast": 1, "slow": 12},
    ]

    # buy_hold always returns empty list
    assert validation.param_neighbours("buy_hold", {}, shift=0.2) == []
    assert validation.param_neighbours("buy_hold", None, shift=0.2) == []


def test_collapsed_threshold_cases() -> None:
    base = {"total_return": 0.40, "sharpe": 1.0}
    assert validation.collapsed(base, []) is False

    # Rule (a): collapsed iff strictly more than half (2 * bad > n) have total_return <= 0 or non-finite
    # 1 of 4 bad -> False
    one_of_four_bad = [
        {"total_return": -0.05, "sharpe": 0.8},
        {"total_return": 0.20, "sharpe": 0.9},
        {"total_return": 0.25, "sharpe": 1.0},
        {"total_return": 0.30, "sharpe": 1.1},
    ]
    assert validation.collapsed(base, one_of_four_bad) is False

    # 2 of 4 bad -> False (not strictly more than half: 2 * 2 > 4 is False)
    two_of_four_bad = [
        {"total_return": 0.0, "sharpe": 0.8},
        {"total_return": -0.05, "sharpe": 0.9},
        {"total_return": 0.25, "sharpe": 1.0},
        {"total_return": 0.30, "sharpe": 1.1},
    ]
    assert validation.collapsed(base, two_of_four_bad) is False

    # 3 of 4 bad -> True (2 * 3 > 4 is True)
    three_of_four_bad = [
        {"total_return": 0.0, "sharpe": 1.2},
        {"total_return": -0.05, "sharpe": 1.2},
        {"total_return": None, "sharpe": 1.2},
        {"total_return": 0.30, "sharpe": 1.2},
    ]
    assert validation.collapsed(base, three_of_four_bad) is True

    # Rule (b): median over finite neighbour sharpes < 0.5 * base_sharpe
    # Boundary: median == 0.5 * base_sharpe -> False
    assert validation.collapsed(
        base,
        [
            {"total_return": 0.10, "sharpe": 0.4},
            {"total_return": 0.10, "sharpe": 0.6},
        ],
    ) is False

    # Median below 0.5 * base_sharpe -> True
    assert validation.collapsed(
        base,
        [
            {"total_return": 0.10, "sharpe": 0.3},
            {"total_return": 0.10, "sharpe": 0.49},
            {"total_return": 0.10, "sharpe": 0.9},
        ],
    ) is True

    # None / non-finite sharpes are ignored in the median
    # Finite sharpes = [0.8] -> median 0.8 >= 0.5 -> False
    assert validation.collapsed(
        base,
        [
            {"total_return": 0.10, "sharpe": None},
            {"total_return": 0.10, "sharpe": float("nan")},
            {"total_return": 0.10, "sharpe": 0.8},
        ],
    ) is False

    # Finite sharpes = [0.4, 0.4] -> median 0.4 < 0.5 -> True
    assert validation.collapsed(
        base,
        [
            {"total_return": 0.10, "sharpe": None},
            {"total_return": 0.10, "sharpe": 0.4},
            {"total_return": 0.10, "sharpe": 0.4},
        ],
    ) is True

    # No finite neighbour sharpes at all -> rule (b) does not apply -> False
    assert validation.collapsed(base, [{"total_return": 0.10, "sharpe": None}]) is False

    # When base sharpe <= 0 or non-finite, rule (b) does not apply
    base_neg_sharpe = {"total_return": 0.10, "sharpe": -0.2}
    assert validation.collapsed(base_neg_sharpe, [{"total_return": 0.05, "sharpe": -5.0}]) is False
    assert validation.collapsed(base_neg_sharpe, [{"total_return": 0.0, "sharpe": None}]) is True


def test_coin_contribution_and_leave_one_out() -> None:
    initial = 1000.0
    idx_full = pd.date_range("2023-01-01", periods=5, freq="D", tz="UTC", name="open_time")
    idx_late = pd.date_range("2023-01-03", periods=3, freq="D", tz="UTC", name="open_time")

    strat_eqs = {
        "AAA": pd.Series([1000.0, 1020.0, 1040.0, 1060.0, 1100.0], index=idx_full, name="equity"),
        "BBB": pd.Series([1000.0, 1100.0, 1200.0, 1300.0, 1600.0], index=idx_full, name="equity"),
        "CCC": pd.Series([1000.0, 950.0, 900.0], index=idx_late, name="equity"),
    }
    bh_eqs = {
        "AAA": pd.Series([1000.0, 1010.0, 1020.0, 1030.0, 1040.0], index=idx_full, name="equity"),
        "BBB": pd.Series([1000.0, 1050.0, 1000.0, 1100.0, 1200.0], index=idx_full, name="equity"),
        "CCC": pd.Series([1000.0, 980.0, 960.0], index=idx_late, name="equity"),
    }

    cc = validation.coin_contribution(strat_eqs, bh_eqs, initial=initial)
    assert cc["n_coins"] == 3
    assert cc["best_coin"] == "BBB"
    assert cc["per_coin"]["BBB"]["best"] is True
    assert cc["per_coin"]["AAA"]["best"] is False
    assert cc["per_coin"]["CCC"]["best"] is False

    # PnL and return_contribution sum to portfolio total_return
    assert cc["per_coin"]["AAA"]["pnl"] == pytest.approx(100.0)
    assert cc["per_coin"]["BBB"]["pnl"] == pytest.approx(600.0)
    assert cc["per_coin"]["CCC"]["pnl"] == pytest.approx(-100.0)

    port_eq = portfolio.combine(strat_eqs, initial=initial)
    port_m = metrics.compute(port_eq, [], initial=initial * 3)
    contrib_sum = sum(entry["return_contribution"] for entry in cc["per_coin"].values())
    assert contrib_sum == pytest.approx(port_m["total_return"], rel=1e-12)

    # Leave-one-out matches portfolio.combine of remaining coins with initial = initial * (n - 1)
    for drop_sym in ("AAA", "BBB", "CCC"):
        rem_strat = {s: eq for s, eq in strat_eqs.items() if s != drop_sym}
        rem_bh = {s: eq for s, eq in bh_eqs.items() if s != drop_sym}
        exp_strat = metrics.compute(
            portfolio.combine(rem_strat, initial=initial), [], initial=initial * 2
        )
        exp_bh = metrics.compute(
            portfolio.combine(rem_bh, initial=initial), [], initial=initial * 2
        )
        loo = cc["per_coin"][drop_sym]["leave_one_out"]
        assert loo is not None
        assert loo["strategy"]["total_return"] == pytest.approx(exp_strat["total_return"], rel=1e-12)
        assert loo["strategy"]["sharpe"] == pytest.approx(exp_strat["sharpe"], rel=1e-12)
        assert loo["buy_hold"]["total_return"] == pytest.approx(exp_bh["total_return"], rel=1e-12)
        assert loo["buy_hold"]["sharpe"] == pytest.approx(exp_bh["sharpe"], rel=1e-12)

    # Single-coin case: leave_one_out is None
    cc_one = validation.coin_contribution({"AAA": strat_eqs["AAA"]}, {"AAA": bh_eqs["AAA"]}, initial)
    assert cc_one["best_coin"] == "AAA"
    assert cc_one["per_coin"]["AAA"]["best"] is True
    assert cc_one["per_coin"]["AAA"]["return_contribution"] == pytest.approx(0.10, rel=1e-12)
    assert cc_one["per_coin"]["AAA"]["leave_one_out"] is None


def test_yearly_table_anchoring_and_drawdown_reset() -> None:
    dates = pd.to_datetime(
        [
            "2022-01-01",
            "2022-12-31",
            "2023-01-01",
            "2023-06-01",
            "2023-12-31",
        ],
        utc=True,
    )
    # 2022: anchor=1000 -> 850 (-15% from anchor) -> 1200 (+20% return)
    # 2023: anchor=1200 -> 1500 -> 1050 (-30% from 1500) -> 1320 (+10% return)
    eq = pd.Series([850.0, 1200.0, 1500.0, 1050.0, 1320.0], index=dates, name="equity")
    trades = [
        {"side": "buy", "date": "2022-01-01T00:00:00+00:00", "index": 0},
        {"side": "sell", "date": "2022-12-31T00:00:00+00:00", "index": 1},
        {"side": "buy", "date": "2023-01-01T00:00:00+00:00", "index": 2},
        {"side": "sell", "date": "2023-06-01T00:00:00+00:00", "index": 3},
        {"side": "sell", "date": "2023-12-31T00:00:00+00:00", "index": 4},
    ]

    rows = validation.yearly_table(eq, trades, initial=1000.0)
    assert len(rows) == 2

    y2022, y2023 = rows
    assert y2022["year"] == 2022
    assert y2022["return"] == pytest.approx(0.20, rel=1e-12)
    assert y2022["max_drawdown"] == pytest.approx(-0.15, rel=1e-12)
    assert y2022["num_trades"] == 1

    assert y2023["year"] == 2023
    assert y2023["return"] == pytest.approx(0.10, rel=1e-12)
    assert y2023["max_drawdown"] == pytest.approx(-0.30, rel=1e-12)
    assert y2023["num_trades"] == 2


def test_circuit_breaker_single_coin_and_portfolio() -> None:
    fee = 0.001
    slip = 0.0005
    initial = 1000.0
    idx = pd.date_range("2023-01-01", periods=6, freq="D", tz="UTC")

    open_a = np.array([100.0, 100.0, 100.0, 80.0, 75.0, 120.0])
    close_a = np.array([100.0, 100.0, 75.0, 70.0, 110.0, 120.0])
    sig_a = np.array([1, 1, 1, 1, 1, 1], dtype=np.int64)

    eq_arr_a, trades_a = engine.run(open_a, close_a, sig_a, fee=fee, slippage=slip, initial=initial)
    eq_a = pd.Series(eq_arr_a, index=idx, name="equity")
    qty_a = trades_a[0]["qty"]

    # Triggers at bar 2 (close drops to 75 -> dd ~ -25.1% <= -20%), sells at open[3]=80
    cb_hit = validation.circuit_breaker(eq_a, open_a, close_a, trades_a, fee=fee, slippage=slip, threshold=0.20)
    expected_sale_a = qty_a * (80.0 * (1.0 - slip)) * (1.0 - fee)
    assert cb_hit["triggered"] is True
    assert cb_hit["trigger_date"] == idx[2].isoformat()
    assert cb_hit["final_equity_with_breaker"] == pytest.approx(expected_sale_a, rel=1e-12)
    assert cb_hit["final_equity_without"] == pytest.approx(eq_arr_a[-1], rel=1e-12)

    # Threshold never breached -> does not trigger
    cb_miss = validation.circuit_breaker(eq_a, open_a, close_a, trades_a, fee=fee, slippage=slip, threshold=0.50)
    assert cb_miss["triggered"] is False
    assert cb_miss["trigger_date"] is None
    assert cb_miss["final_equity_with_breaker"] == pytest.approx(eq_arr_a[-1], rel=1e-12)
    assert cb_miss["final_equity_without"] == pytest.approx(eq_arr_a[-1], rel=1e-12)

    # Trigger on last bar -> sells at close[last]
    open_last = np.array([100.0, 100.0, 100.0])
    close_last = np.array([100.0, 100.0, 70.0])
    sig_last = np.array([1, 1, 1], dtype=np.int64)
    eq_arr_l, trades_l = engine.run(open_last, close_last, sig_last, fee=fee, slippage=slip, initial=initial)
    eq_l = pd.Series(eq_arr_l, index=idx[:3], name="equity")
    cb_last = validation.circuit_breaker(eq_l, open_last, close_last, trades_l, fee=fee, slippage=slip, threshold=0.20)
    expected_last_sale = trades_l[0]["qty"] * (70.0 * (1.0 - slip)) * (1.0 - fee)
    assert cb_last["triggered"] is True
    assert cb_last["trigger_date"] == idx[2].isoformat()
    assert cb_last["final_equity_with_breaker"] == pytest.approx(expected_last_sale, rel=1e-12)

    # Portfolio circuit breaker: Coin A holds position, Coin B stays in cash
    open_b = np.full(6, 50.0)
    close_b = np.full(6, 50.0)
    sig_b = np.zeros(6, dtype=np.int64)
    eq_arr_b, trades_b = engine.run(open_b, close_b, sig_b, fee=fee, slippage=slip, initial=initial)
    eq_b = pd.Series(eq_arr_b, index=idx, name="equity")

    port_eq = portfolio.combine({"A": eq_a, "B": eq_b}, initial=initial)
    # At bar 2, portfolio eq ~ 748.88 + 1000 = 1748.88 vs peak 2000 -> dd ~ -12.56% <= -10%
    cb_port = validation.portfolio_circuit_breaker(
        portfolio_equity=port_eq,
        symbol_equities={"A": eq_a, "B": eq_b},
        symbol_opens={"A": open_a, "B": open_b},
        symbol_closes={"A": close_a, "B": close_b},
        symbol_trades={"A": trades_a, "B": trades_b},
        fee=fee,
        slippage=slip,
        threshold=0.10,
        initial=initial,
    )
    assert cb_port["triggered"] is True
    assert cb_port["trigger_date"] == idx[2].isoformat()
    assert cb_port["final_equity_with_breaker"] == pytest.approx(expected_sale_a + initial, rel=1e-12)
    assert cb_port["final_equity_without"] == pytest.approx(port_eq.iloc[-1], rel=1e-12)


def test_criteria_insufficient_sample_and_overall_threshold() -> None:
    def _good_coin(num_trades: int = 10, return_2x: float = 0.15) -> dict:
        return {
            "metrics": {
                "total_return": 0.30,
                "sharpe": 1.2,
                "calmar": 1.5,
                "max_drawdown": -0.20,
                "num_trades": num_trades,
            },
            "return_2x": return_2x,
            "collapsed": False,
            "random_baseline": {"median_return": 0.10, "median_sharpe": 0.6},
        }

    bh_coin = {
        "total_return": 0.25,
        "sharpe": 0.9,
        "calmar": 0.8,
        "max_drawdown": -0.35,
        "num_trades": 0,
    }
    port_good = {
        "total_return": 0.30,
        "sharpe": 1.2,
        "calmar": 1.5,
        "max_drawdown": -0.20,
        "num_trades": 50,
    }
    bh_port = {
        "total_return": 0.25,
        "sharpe": 0.9,
        "calmar": 0.8,
        "max_drawdown": -0.35,
        "num_trades": 0,
    }
    cfg = {"min_round_trips": 30, "min_coins_pass": 3}

    # 5 coins with 10 trades each (portfolio total = 50 >= 30):
    # portfolio c4 passes, every coin has low_sample_warning=True, per-coin checks have no c4.
    per_coin_50 = {f"C{i}": _good_coin(num_trades=10) for i in range(1, 6)}
    bh_per_coin = {sym: bh_coin for sym in per_coin_50}

    res = validation.criteria(
        per_coin_50, bh_per_coin, port_good, bh_port, cfg, split_name="validation"
    )
    assert res["criteria_version"] == "v1.1"
    for sym in per_coin_50:
        cr = res["per_coin"][sym]
        assert set(cr["checks"].keys()) == {"c1", "c2", "c3", "c5", "c6", "c7"}
        assert cr["num_trades"] == 10
        assert cr["low_sample_warning"] is True
        assert cr["passed"] is True
        assert cr["status"] == "pass"
    assert res["portfolio"]["checks"] == {"c1": True, "c2": True, "c3": True, "c4": True}
    assert res["portfolio"]["num_trades"] == 50
    assert res["portfolio"]["passed"] is True
    assert res["coins_passing"] == 5
    assert res["worth_further_study"] is True
    assert res["verdict"] == "worth further study"
    assert res["is_final_verdict"] is False
    assert "Test" in res["verdict_note"]

    # Portfolio with only 20 trades (< 30) -> verdict is "insufficient sample"
    port_low_trades = dict(port_good, num_trades=20)
    res_low = validation.criteria(
        per_coin_50, bh_per_coin, port_low_trades, bh_port, cfg, split_name="validation"
    )
    assert res_low["portfolio"]["checks"]["c4"] is False
    assert res_low["portfolio"]["passed"] is False
    assert res_low["worth_further_study"] is False
    assert res_low["verdict"] == "insufficient sample"

    # Portfolio >= 30 trades but fewer than 3 passing coins -> verdict is "does not pass"
    per_coin_two = {
        "C1": _good_coin(num_trades=30),
        "C2": _good_coin(num_trades=10),
        "C3": _good_coin(num_trades=10, return_2x=-0.01),
        "C4": _good_coin(num_trades=10, return_2x=-0.01),
        "C5": _good_coin(num_trades=10, return_2x=-0.01),
    }
    res_two = validation.criteria(
        per_coin_two, bh_per_coin, port_good, bh_port, cfg, split_name="test"
    )
    assert res_two["per_coin"]["C1"]["low_sample_warning"] is False
    assert res_two["per_coin"]["C3"]["checks"]["c5"] is False
    assert res_two["per_coin"]["C3"]["status"] == "fail"
    assert res_two["coins_passing"] == 2
    assert res_two["worth_further_study"] is False
    assert res_two["verdict"] == "does not pass"
    assert res_two["is_final_verdict"] is True
    assert res_two["statistical_tier"] == "not enough evidence"

    # Statistical tier is a separate field from the c1-c7 verdict
    strong_stats = {
        "bootstrap": {"sharpe_diff": {"ci_low": 0.25, "ci_high": 1.1}},
        "deflated_sharpe": {"dsr": 0.98},
        "statistical_tier": "statistical evidence",
    }
    res_with_stats = validation.criteria(
        per_coin_two, bh_per_coin, port_good, bh_port, cfg, split_name="test", statistics=strong_stats
    )
    assert res_with_stats["verdict"] == "does not pass"
    assert res_with_stats["statistical_tier"] == "statistical evidence"


def test_stationary_bootstrap_indices() -> None:
    n = 2000
    idx1 = validation.stationary_bootstrap_indices(n, mean_block=20, rng=np.random.default_rng(123))
    idx2 = validation.stationary_bootstrap_indices(n, mean_block=20, rng=np.random.default_rng(123))
    assert len(idx1) == n
    assert idx1.dtype == np.int64
    assert np.all((idx1 >= 0) & (idx1 < n))
    assert np.array_equal(idx1, idx2)

    # mean_block=20 keeps ~95% consecutive wrap-around steps; mean_block=1 is iid (~1/n)
    adj_block = float(np.mean(idx1[1:] == (idx1[:-1] + 1) % n))
    assert adj_block > 0.85

    n_iid = 5000
    iid = validation.stationary_bootstrap_indices(n_iid, mean_block=1, rng=np.random.default_rng(42))
    assert len(iid) == n_iid
    assert np.all((iid >= 0) & (iid < n_iid))
    adj_iid = float(np.mean(iid[1:] == (iid[:-1] + 1) % n_iid))
    assert adj_iid < 0.02

    empty = validation.stationary_bootstrap_indices(0, mean_block=5, rng=np.random.default_rng(0))
    assert len(empty) == 0


def test_bootstrap_ci() -> None:
    rng_data = np.random.default_rng(11)
    r_s = rng_data.normal(0.001, 0.02, size=300)
    r_b = rng_data.normal(0.0005, 0.025, size=300)

    b1 = validation.bootstrap_ci(r_s, r_b, n_boot=200, mean_block=10, rng=np.random.default_rng(77))
    b2 = validation.bootstrap_ci(r_s, r_b, n_boot=200, mean_block=10, rng=np.random.default_rng(77))
    assert b1 == b2
    assert b1["n_boot"] == 200
    assert b1["n_valid"] == 200
    assert b1["sharpe"]["ci_low"] <= b1["sharpe"]["ci_high"]
    assert b1["total_return"]["ci_low"] <= b1["total_return"]["ci_high"]
    assert b1["sharpe_diff"]["ci_low"] <= b1["sharpe_diff"]["ci_high"]

    # strategy == B&H -> Sharpe difference CI is exactly [0, 0]
    b_same = validation.bootstrap_ci(r_s, r_s, n_boot=150, mean_block=10, rng=np.random.default_rng(7))
    assert b_same["n_valid"] == 150
    assert b_same["sharpe_diff"]["point"] == 0.0
    assert b_same["sharpe_diff"]["ci_low"] == 0.0
    assert b_same["sharpe_diff"]["ci_high"] == 0.0

    # Constant returns (zero and non-zero) do not crash
    zeros = np.zeros(100, dtype=np.float64)
    b_zero = validation.bootstrap_ci(zeros, zeros, n_boot=50, mean_block=5, rng=np.random.default_rng(1))
    assert b_zero["n_valid"] == 0
    assert b_zero["sharpe"]["point"] is None
    assert b_zero["sharpe"]["ci_low"] is None
    assert b_zero["sharpe_diff"]["ci_low"] is None
    assert b_zero["total_return"]["point"] == 0.0

    const_pos = np.full(100, 0.01, dtype=np.float64)
    b_const = validation.bootstrap_ci(
        const_pos, const_pos, n_boot=50, mean_block=5, rng=np.random.default_rng(1)
    )
    assert b_const["n_valid"] == 0
    assert b_const["sharpe"]["ci_low"] is None
    assert b_const["sharpe_diff"]["ci_low"] is None


def test_expected_max_sharpe() -> None:
    assert validation.expected_max_sharpe(1, 1.0 / 9.0) == 0.0
    assert validation.expected_max_sharpe(0, 1.0 / 9.0) == 0.0

    vals = [validation.expected_max_sharpe(n, 1.0 / 9.0) for n in (1, 4, 10, 36, 100, 360)]
    assert all(vals[i] < vals[i + 1] for i in range(len(vals) - 1))

    # Spec Section 8.3 table (annualised units, var_sr = 1 / years)
    assert validation.expected_max_sharpe(36, 1.0 / 9.0) == pytest.approx(0.72, abs=0.01)
    assert validation.expected_max_sharpe(10, 1.0 / 3.0) == pytest.approx(0.91, abs=0.01)


def test_deflated_sharpe() -> None:
    rng = np.random.default_rng(123)
    z = rng.standard_normal(2000)
    z = (z - float(np.mean(z))) / float(np.std(z, ddof=1))

    n_trials = 20
    var_sr = 1.0 / 2000.0
    sr0 = validation.expected_max_sharpe(n_trials, var_sr)
    r = 0.01 * (z + sr0)

    res = validation.deflated_sharpe(r, n_trials=n_trials, var_sr=var_sr, var_sr_source="analytic 1/T")
    assert set(res.keys()) == {
        "sr",
        "sr0",
        "dsr",
        "n_trials",
        "var_sr",
        "var_sr_source",
        "skew",
        "kurtosis",
        "T",
    }
    assert res["sr"] == pytest.approx(sr0, rel=1e-12)
    assert res["sr0"] == pytest.approx(sr0, rel=1e-12)
    assert res["dsr"] == pytest.approx(0.5, abs=0.05)
    assert res["kurtosis"] == pytest.approx(3.0, abs=0.3)
    assert res["T"] == 2000
    assert res["var_sr_source"] == "analytic 1/T"

    # n_trials=1 reduces to Probabilistic Sharpe Ratio (PSR) against 0
    res_psr = validation.deflated_sharpe(r, n_trials=1, var_sr=var_sr)
    assert res_psr["sr0"] == 0.0
    denom = math.sqrt(
        1.0
        - res_psr["skew"] * res_psr["sr"]
        + ((res_psr["kurtosis"] - 1.0) / 4.0) * (res_psr["sr"] ** 2)
    )
    expected_psr = NormalDist().cdf(res_psr["sr"] * math.sqrt(len(r) - 1) / denom)
    assert res_psr["dsr"] == pytest.approx(expected_psr, rel=1e-12)

    # Edge-case guards: T < 3 and constant returns -> DSR None
    assert validation.deflated_sharpe(np.array([0.01, -0.02]), n_trials=5, var_sr=0.01)["dsr"] is None
    assert validation.deflated_sharpe(np.zeros(20), n_trials=5, var_sr=0.01)["dsr"] is None


def test_trial_sharpe_variance() -> None:
    entries = [
        {"strategy": "sma_cross", "params": {"fast": 5, "slow": 20}, "split": "train", "sharpe_daily": 0.01},
        {"strategy": "sma_cross", "params": {"slow": 20, "fast": 5}, "split": "train", "sharpe_daily": 0.10},
        {"strategy": "sma_cross", "params": {"fast": 10, "slow": 50}, "split": "train", "sharpe_daily": 0.30},
        {"strategy": "sma_cross", "params": {"fast": 20, "slow": 50}, "split": "train", "sharpe_daily": None},
        {"strategy": "sma_cross", "params": {"fast": 30, "slow": 50}, "split": "validation", "sharpe_daily": 9.99},
    ]

    var, count = validation.trial_sharpe_variance(entries, split="train")
    assert count == 2
    assert var == pytest.approx(float(np.var([0.10, 0.30], ddof=1)), rel=1e-12)

    # Fewer than 2 distinct valid entries -> (None, count)
    var_one, count_one = validation.trial_sharpe_variance(entries[:2], split="train")
    assert var_one is None
    assert count_one == 1

    var_empty, count_empty = validation.trial_sharpe_variance([], split="train")
    assert var_empty is None
    assert count_empty == 0


def test_pbo_cscv() -> None:
    # (1) One config strictly dominates every block -> PBO == 0.0
    rng = np.random.default_rng(7)
    # 325 rows drops 5 leading rows to 320 = 16 * 20
    m_dom = rng.normal(0.0, 0.01, size=(325, 6))
    m_dom[:, 0] += 0.05
    res_dom = validation.pbo_cscv(m_dom, n_blocks=16)
    assert res_dom["pbo"] == 0.0
    assert res_dom["n_splits"] == 12870
    assert res_dom["n_configs"] == 6
    assert res_dom["n_blocks"] == 16
    assert res_dom["median_logit"] == pytest.approx(math.log(6.0), rel=1e-12)

    # (2) Pure iid noise with K=20 -> PBO centered around 0.5 (in [0.3, 0.7])
    noise_pbos = []
    for seed in range(20):
        m_noise = np.random.default_rng(1000 + seed).normal(0.0, 0.01, size=(160, 20))
        res_noise = validation.pbo_cscv(m_noise, n_blocks=8)
        assert res_noise["pbo"] is not None
        assert 0.0 <= res_noise["pbo"] <= 1.0
        assert res_noise["n_splits"] == 70
        assert res_noise["n_configs"] == 20
        noise_pbos.append(res_noise["pbo"])
    assert 0.3 <= float(np.mean(noise_pbos)) <= 0.7

    # (3) K=1 -> pbo is None
    m_one = np.random.default_rng(1).normal(0.0, 0.01, size=(160, 1))
    res_one = validation.pbo_cscv(m_one, n_blocks=8)
    assert res_one["pbo"] is None
    assert res_one["n_configs"] == 1
    assert res_one["median_logit"] is None


def test_split_trainval_is_continuous_and_internal() -> None:
    df = _make_synthetic_ohlcv("2021-01-01", "2024-06-30", seed=3)
    cfg = {"split": {"train_end": "2022-06-30", "validation_end": "2023-12-31"}}

    _, train_df = cli.split(df, cfg, "train")
    _, val_df = cli.split(df, cfg, "validation")
    warmup_tv, tv_df = cli.split(df, cfg, "trainval")

    assert warmup_tv.index.equals(tv_df.index)
    assert len(tv_df) == len(train_df) + len(val_df)
    assert tv_df.index[0] == train_df.index[0]
    assert tv_df.index[-1] == val_df.index[-1]

    # Not exposed in CLI choices
    parser = cli.build_parser()
    for subcmd in ("run", "sweep", "validate"):
        with pytest.raises(SystemExit):
            parser.parse_args([subcmd, "--strategy", "buy_hold", "--split", "trainval"])


def test_statistical_tier_rules() -> None:
    boot_pos = {"sharpe_diff": {"ci_low": 0.15, "ci_high": 0.90}}
    boot_zero = {"sharpe_diff": {"ci_low": 0.0, "ci_high": 0.90}}
    boot_neg = {"sharpe_diff": {"ci_low": -0.20, "ci_high": 0.90}}
    dsr_high = {"dsr": 0.96}
    dsr_low = {"dsr": 0.90}

    assert validation.compute_statistical_tier(boot_pos, dsr_high, 0.95) == "statistical evidence"
    assert validation.compute_statistical_tier(boot_zero, dsr_high, 0.95) == "not enough evidence"
    assert validation.compute_statistical_tier(boot_neg, dsr_high, 0.95) == "not enough evidence"
    assert validation.compute_statistical_tier(boot_pos, dsr_low, 0.95) == "not enough evidence"
    assert validation.compute_statistical_tier(None, None, 0.95) == "not enough evidence"


def test_validate_cli_end_to_end_and_test_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = _setup_synthetic_env(tmp_path, monkeypatch)
    monkeypatch.setattr(report, "_git_dirty", lambda: False)
    runs_dir = tmp_path / "runs"

    code = cli.main(
        [
            "validate",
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
    run_dir = run_dirs[0]

    # Manifest records validation seed and deduplicated configs_tried (sma_cross + buy_hold only)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["seed"] == 42
    assert manifest["configs_tried"] == 2
    assert trials.configs_tried(runs_dir / "trials.jsonl") == 2

    # validation.json exists and is strict JSON (no NaN)
    raw_val_json = (run_dir / "validation.json").read_text(encoding="utf-8")
    assert "NaN" not in raw_val_json
    val_data = json.loads(raw_val_json)
    assert val_data["strategy"] == "sma_cross"
    assert val_data["params"] == {"fast": 5, "slow": 20}
    assert val_data["split"] == "train"
    assert set(val_data["cost_sensitivity"].keys()) == {"0", "1", "2", "3"}
    assert "per_coin" in val_data["break_even"] and "portfolio" in val_data["break_even"]
    assert val_data["break_even"]["portfolio"]["status"] in {
        "unprofitable_at_zero_cost",
        "break_even",
        "above_max",
    }
    assert "coin_contribution" in val_data
    cc = val_data["coin_contribution"]
    assert set(cc["per_coin"].keys()) == {"AAAUSDT", "BBBUSDT"}
    port_metrics = json.loads((run_dir / "portfolio" / "metrics.json").read_text(encoding="utf-8"))
    assert sum(v["return_contribution"] for v in cc["per_coin"].values()) == pytest.approx(
        port_metrics["total_return"], rel=1e-12
    )
    assert "neighbours" in val_data["param_sensitivity"]
    assert set(val_data["random_baseline"].keys()) == {"AAAUSDT", "BBBUSDT"}
    assert "per_coin" in val_data["yearly"] and "portfolio" in val_data["yearly"]
    assert val_data["circuit_breaker"]["reference_only"] is True
    assert "criteria" in val_data
    assert val_data["criteria"]["criteria_version"] == "v1.1"
    assert val_data["criteria"]["statistical_tier"] in (
        "statistical evidence",
        "not enough evidence",
    )

    stats = val_data["statistics"]
    assert isinstance(stats, dict)
    assert set(stats.keys()) == {
        "bootstrap",
        "deflated_sharpe",
        "pbo",
        "pbo_pooled",
        "multiple_testing",
        "statistical_tier",
    }
    assert stats["statistical_tier"] == val_data["criteria"]["statistical_tier"]
    assert stats["bootstrap"]["n_boot"] == 80
    assert stats["deflated_sharpe"]["n_trials"] == 2
    assert stats["deflated_sharpe"]["var_sr_source"] == "ledger train sweeps"
    assert stats["pbo"]["diagnostic_only"] is True
    assert stats["pbo"]["n_configs"] == 3
    assert stats["pbo"]["n_excluded"] == 0
    assert stats["pbo"]["pbo"] is not None
    assert stats["pbo_pooled"]["diagnostic_only"] is True
    assert stats["pbo_pooled"]["n_configs"] == 8
    assert stats["pbo_pooled"]["n_excluded"] == 0
    assert stats["pbo_pooled"]["pbo"] is not None
    assert stats["multiple_testing"]["diagnostic_only"] is True
    assert stats["multiple_testing"]["n_tested"] == 8
    assert stats["multiple_testing"]["n_excluded"] == 0
    assert stats["multiple_testing"]["evaluated_in_universe"] is True
    assert isinstance(stats["multiple_testing"]["evaluated_survives_holm"], bool)
    assert stats["multiple_testing"]["spa"]["p_value"] is not None
    # 1d timing sensitivity runs +1/+2/+3/+6 bar delays only (no sub-daily start shifts)
    assert val_data["timing_sensitivity"]["is_subdaily"] is False
    assert [v["key"] for v in val_data["timing_sensitivity"]["variants"]] == [
        "delay_1bar",
        "delay_2bar",
        "delay_3bar",
        "delay_6bar",
    ]

    # report.md includes all required validation and Phase 3b statistical sections
    report_text = (run_dir / "report.md").read_text(encoding="utf-8")
    for heading in (
        "## Cost Sensitivity",
        "## Break-Even Cost",
        "## Coin Contribution",
        "## Parameter Sensitivity",
        "## Timing Sensitivity",
        "## Random Baseline",
        "## Yearly Results",
        "## Circuit-Breaker Simulation (Reference Only)",
        "## Spec Section 10 Criteria",
        "## Statistical Evidence",
    ):
        assert heading in report_text
    assert report_text.index("## Coin Contribution") < report_text.index("## Parameter Sensitivity")
    assert "Portfolio-level neighbours collapsed:" in report_text
    assert "Coins collapsed:" in report_text
    assert "K=3" in report_text
    assert "K=8" in report_text
    assert "< 15" in report_text
    assert "not for choosing a strategy" in report_text.lower()
    assert "only the test split gives the final verdict" in report_text.lower()
    assert "diagnostic only" in report_text.lower()

    # --split test requires --i-know-test-runs-once
    code_no_flag = cli.main(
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
        ]
    )
    assert code_no_flag != 0
    assert not (runs_dir / "test_lock.json").exists()

    # --split test with flag succeeds once and writes shared test lock
    code_test_1 = cli.main(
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
    assert code_test_1 == 0
    lock = json.loads((runs_dir / "test_lock.json").read_text(encoding="utf-8"))
    assert "sma_cross" in lock

    # Second validate on test is refused
    code_test_2 = cli.main(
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
    assert code_test_2 != 0
    captured = capsys.readouterr()
    assert "sma_cross" in captured.err

    # `run --split test` always refuses and directs user to `validate`
    code_run_after_val = cli.main(
        [
            "run",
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
    assert code_run_after_val != 0
    captured_run = capsys.readouterr()
    assert "validate" in captured_run.err.lower()


def test_validate_buy_hold_pbo_none_and_analytic_var_sr_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = _setup_synthetic_env(tmp_path, monkeypatch)
    runs_dir = tmp_path / "runs"

    # Fresh ledger with no train entries -> DSR falls back to analytic 1/T; buy_hold -> PBO None
    code = cli.main(
        [
            "validate",
            "--strategy",
            "buy_hold",
            "--split",
            "validation",
            "--config",
            str(cfg_path),
        ]
    )
    assert code == 0

    run_dirs = list(runs_dir.glob("*_buy_hold_validation"))
    assert len(run_dirs) == 1
    val_data = json.loads((run_dirs[0] / "validation.json").read_text(encoding="utf-8"))
    stats = val_data["statistics"]
    assert stats["pbo"]["pbo"] is None
    assert stats["pbo"]["note"]
    assert stats["pbo_pooled"]["pbo"] is None
    assert stats["pbo_pooled"]["note"]
    assert stats["deflated_sharpe"]["var_sr_source"] == "analytic 1/T"
    assert stats["deflated_sharpe"]["var_sr"] == pytest.approx(
        1.0 / stats["deflated_sharpe"]["T"], rel=1e-12
    )
    # buy_hold vs buy_hold -> Sharpe diff CI is [0, 0] -> not enough evidence
    assert stats["bootstrap"]["sharpe_diff"]["ci_low"] == 0.0
    assert stats["bootstrap"]["sharpe_diff"]["ci_high"] == 0.0
    assert stats["statistical_tier"] == "not enough evidence"
    assert stats["multiple_testing"]["spa"]["p_value"] is None
    assert stats["multiple_testing"]["evaluated_in_universe"] is False
    assert stats["multiple_testing"]["evaluated_survives_holm"] is None
    assert stats["multiple_testing"]["note"]


def test_daily_returns_hourly_matches_manual_resample_and_daily_unchanged() -> None:
    # 5 days of hourly data (120 bars) with deterministic fluctuations
    idx_h = pd.date_range("2024-01-01 00:00", periods=120, freq="h", tz="UTC", name="open_time")
    t = np.arange(len(idx_h), dtype=np.float64)
    eq_h = pd.Series(1000.0 + 2.5 * t + 15.0 * np.sin(t / 5.0), index=idx_h, name="equity")

    got_h = validation.daily_returns(eq_h)
    manual_daily_eq = eq_h.resample("1D").last().dropna()
    expected_h = manual_daily_eq.pct_change(fill_method=None).dropna()
    assert len(got_h) == 4
    assert got_h.index.equals(expected_h.index)
    assert got_h.to_numpy() == pytest.approx(expected_h.to_numpy(), rel=1e-12)

    # 1d UTC equity matches plain pct_change identically
    idx_d = pd.date_range("2024-01-01", periods=10, freq="D", tz="UTC", name="open_time")
    eq_d = pd.Series([1000.0, 1020.0, 1010.0, 1050.0, 1040.0, 1080.0, 1070.0, 1090.0, 1110.0, 1100.0], index=idx_d)
    got_d = validation.daily_returns(eq_d)
    expected_d = eq_d.pct_change(fill_method=None).dropna()
    assert got_d.index.equals(expected_d.index)
    assert np.array_equal(got_d.to_numpy(), expected_d.to_numpy())


def test_trial_sharpe_variance_dedupe_then_filter() -> None:
    entries = [
        # Key A: older entry had 50 trades, latest has 5 trades (< 20) -> MUST be dropped after dedupe
        {"strategy": "sma_cross", "params": {"fast": 5, "slow": 20}, "split": "train", "sharpe_daily": 0.90, "num_trades": 50},
        {"strategy": "sma_cross", "params": {"slow": 20, "fast": 5}, "split": "train", "sharpe_daily": 0.10, "num_trades": 5},
        # Key B: older entry had 2 trades, latest has 25 trades (>= 20) -> MUST be kept (0.20)
        {"strategy": "sma_cross", "params": {"fast": 10, "slow": 50}, "split": "train", "sharpe_daily": 0.01, "num_trades": 2},
        {"strategy": "sma_cross", "params": {"fast": 10, "slow": 50}, "split": "train", "sharpe_daily": 0.20, "num_trades": 25},
        # Key C: legacy v1 entry without num_trades field -> MUST be kept (0.40)
        {"strategy": "donchian", "params": {"n_entry": 20, "n_exit": 10}, "split": "train", "sharpe_daily": 0.40},
        # Key D: low-trade config (10 < 20) -> dropped when mt=20, kept when mt=0
        {"strategy": "rsi_mr", "params": {"period": 14, "buy_th": 30, "sell_th": 70}, "split": "train", "sharpe_daily": 0.80, "num_trades": 10},
    ]

    # With mt=20: only Key B (0.20) and Key C (0.40) survive
    var_20, count_20 = validation.trial_sharpe_variance(entries, split="train", min_trades_inference=20)
    assert count_20 == 2
    assert var_20 == pytest.approx(float(np.var([0.20, 0.40], ddof=1)), rel=1e-12)

    # With mt=0: all 4 distinct keys survive using their latest entries (0.10, 0.20, 0.40, 0.80)
    var_0, count_0 = validation.trial_sharpe_variance(entries, split="train", min_trades_inference=0)
    assert count_0 == 4
    assert var_0 == pytest.approx(float(np.var([0.10, 0.20, 0.40, 0.80], ddof=1)), rel=1e-12)


def test_pbo_exclusion_count_and_evaluated_exclusion() -> None:
    idx = pd.date_range("2023-01-01", periods=100, freq="D", tz="UTC", name="open_time")
    # Strong steady strategy equity so bootstrap CI & DSR would otherwise be high
    rng = np.random.default_rng(7)
    r_strat = 0.015 + rng.normal(0.0, 0.005, size=99)
    r_bh = rng.normal(0.0, 0.01, size=99)
    strat_eq = pd.Series(1000.0 * np.concatenate(([1.0], np.cumprod(1.0 + r_strat))), index=idx)
    bh_eq = pd.Series(1000.0 * np.concatenate(([1.0], np.cumprod(1.0 + r_bh))), index=idx)

    base_res = {"portfolio_equity": strat_eq, "portfolio_metrics": {"num_trades": 5}}
    bh_res = {"portfolio_equity": bh_eq, "portfolio_metrics": {"num_trades": 0}}
    pbo_mat = rng.normal(0.0, 0.01, size=(64, 4))

    # With min_trades_inference=20, evaluated config (5 trades) is excluded -> tier forced to "not enough evidence"
    stats_excl = validation.statistics_section(
        base_res=base_res,
        bh_res=bh_res,
        configs_tried=1,
        pbo_returns_matrix=pbo_mat,
        pbo_n_excluded=3,
        pbo_pooled_returns_matrix=pbo_mat,
        pbo_pooled_n_excluded=7,
        cfg={"bootstrap_runs": 100, "bootstrap_mean_block": 5, "pbo_blocks": 8, "min_trades_inference": 20},
        rng=np.random.default_rng(42),
    )
    assert stats_excl.get("excluded_from_inference") is True
    assert stats_excl["statistical_tier"] == "not enough evidence"
    assert stats_excl["pbo"]["n_excluded"] == 3
    assert stats_excl["pbo_pooled"]["n_excluded"] == 7

    # With min_trades_inference=0, same data is NOT excluded and achieves "statistical evidence"
    stats_ok = validation.statistics_section(
        base_res=base_res,
        bh_res=bh_res,
        configs_tried=1,
        pbo_returns_matrix=pbo_mat,
        cfg={"bootstrap_runs": 100, "bootstrap_mean_block": 5, "pbo_blocks": 8, "min_trades_inference": 0},
        rng=np.random.default_rng(42),
    )
    assert "excluded_from_inference" not in stats_ok
    assert stats_ok["statistical_tier"] == "statistical evidence"
    assert stats_ok["pbo"]["n_excluded"] == 0


def test_spa_test_positive_noise_and_edge_cases() -> None:
    rng = np.random.default_rng(1234)
    # (1) One column with clearly positive mean excess -> p_value < 0.05
    D_pos = rng.normal(0.0, 0.01, size=(250, 8))
    D_pos[:, 0] += 0.004
    res_pos = validation.spa_test(D_pos, n_boot=300, mean_block=5, rng=np.random.default_rng(11))
    assert res_pos["p_value"] is not None
    assert res_pos["p_value"] < 0.05
    assert res_pos["statistic"] is not None and res_pos["statistic"] > 0.0
    assert res_pos["n_configs"] == 8
    assert res_pos["T"] == 250

    # (2) Pure iid zero-mean noise K=10 -> p_value > 0.1
    D_noise = np.random.default_rng(2025).normal(0.0, 0.01, size=(250, 10))
    res_noise = validation.spa_test(D_noise, n_boot=300, mean_block=5, rng=np.random.default_rng(22))
    assert res_noise["p_value"] is not None
    assert res_noise["p_value"] > 0.1
    assert res_noise["n_configs"] == 10

    # (3) T < 3 guard -> p_value and statistic are None
    D_short = np.array([[0.01, -0.02], [0.02, 0.01]], dtype=np.float64)
    res_short = validation.spa_test(D_short, n_boot=100, mean_block=2, rng=np.random.default_rng(33))
    assert res_short["p_value"] is None
    assert res_short["statistic"] is None
    assert res_short["T"] == 2

    # (4) Constant zero-variance column is dropped without crashing
    D_const = np.column_stack([D_pos[:, 0], np.zeros(250, dtype=np.float64)])
    res_const = validation.spa_test(D_const, n_boot=200, mean_block=5, rng=np.random.default_rng(44))
    assert res_const["n_configs"] == 1
    assert res_const["p_value"] is not None and res_const["p_value"] < 0.05


def test_holm_bootstrap_monotone_and_ge_raw() -> None:
    rng = np.random.default_rng(555)
    D = rng.normal(0.0, 0.01, size=(200, 6))
    D[:, 0] += 0.005  # clearly positive
    D[:, 1] += 0.0015  # modest positive
    D[:, 2] -= 0.003  # negative

    res = validation.holm_bootstrap(D, n_boot=300, mean_block=5, rng=np.random.default_rng(99))
    raw = res["raw_p_values"]
    adj = res["adjusted_p_values"]
    assert len(raw) == 6 and len(adj) == 6
    assert res["n_configs"] == 6
    assert res["T"] == 200
    assert res["n_rejected"] >= 1
    assert adj[0] < 0.05

    # Every adjusted p is in [raw_p, 1.0]
    for r_p, a_p in zip(raw, adj):
        assert 0.0 <= r_p <= a_p <= 1.0

    # Sorted by raw_p, adjusted p-values are non-decreasing (monotone)
    order = np.argsort(raw, kind="mergesort")
    adj_sorted = [adj[i] for i in order]
    assert all(adj_sorted[i] <= adj_sorted[i + 1] + 1e-12 for i in range(len(adj_sorted) - 1))


def _make_synthetic_hourly_ohlcv(start: str, end: str, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, end, freq="h", tz="UTC", name="open_time")
    n = len(idx)
    t = np.arange(n, dtype=np.float64)
    # Fast enough cycle (~72h = 3d) so small-window hourly strategies generate plenty of round trips
    wave = 100.0 + 0.004 * t + 18.0 * np.sin(2.0 * np.pi * t / 72.0)
    close = wave + rng.uniform(-0.3, 0.3, size=n)
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.0, 0.003, size=n))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.0, 0.003, size=n))
    volume = rng.uniform(50.0, 500.0, size=n)
    return pd.DataFrame(
        {
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "quote_volume": volume * close,
            "trades": rng.integers(50, 500, size=n, dtype=np.int64),
        },
        index=idx,
    )


def _setup_synthetic_hourly_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    runs_dir = tmp_path / "runs"
    symbols = ["AAAUSDT", "BBBUSDT"]

    # ~90 days of hourly bars across train (45d), validation (35d), holdout (10d)
    for i, sym in enumerate(symbols):
        df = _make_synthetic_hourly_ohlcv("2024-01-01 00:00", "2024-03-31 23:00", seed=300 + i)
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
            "train_end": "2024-02-14",
            "validation_end": "2024-03-20",
            "final_split": "holdout",
        },
        "strategies": {
            "sma_cross": {"fast": [6, 12], "slow": [24, 48], "band": [0.0]},
            "donchian": {"n_entry": [24], "n_exit": [12], "band": [0.0]},
        },
        "validation": {
            "seed": 42,
            "random_runs": 15,
            "cost_multipliers": [0, 1, 2],
            "param_shift": 0.2,
            "circuit_breaker_thresholds": [0.20],
            "min_round_trips": 5,
            "min_coins_pass": 1,
            "min_trades_inference": 5,
            "bootstrap_runs": 60,
            "bootstrap_mean_block": 5,
            "pbo_blocks": 8,
            "dsr_threshold": 0.95,
        },
    }
    cfg_path = tmp_path / "config_1h.yaml"
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f)
    return cfg_path


def test_backtest_signal_delay_and_start_offset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = _setup_synthetic_hourly_env(tmp_path, monkeypatch)
    cfg = cli.load_config(cfg_path)

    base = cli.backtest("sma_cross", {"fast": 6, "slow": 24, "band": 0.0}, cfg, "train")
    d1 = cli.backtest("sma_cross", {"fast": 6, "slow": 24, "band": 0.0}, cfg, "train", signal_delay=1)
    d2 = cli.backtest("sma_cross", {"fast": 6, "slow": 24, "band": 0.0}, cfg, "train", signal_delay=2)

    sym = "AAAUSDT"
    assert base["symbol_trades"][sym], "Expected at least one trade on synthetic hourly data"
    first_base_idx = base["symbol_trades"][sym][0]["index"]
    assert d1["symbol_trades"][sym][0]["index"] == first_base_idx + 1
    assert d2["symbol_trades"][sym][0]["index"] == first_base_idx + 2

    # start_offset drops the first 1h / 12h rows from the split while keeping warm-up intact
    val_base = cli.backtest("sma_cross", {"fast": 6, "slow": 24, "band": 0.0}, cfg, "validation")
    val_1h = cli.backtest(
        "sma_cross",
        {"fast": 6, "slow": 24, "band": 0.0},
        cfg,
        "validation",
        start_offset=pd.Timedelta(hours=1),
    )
    val_12h = cli.backtest(
        "sma_cross",
        {"fast": 6, "slow": 24, "band": 0.0},
        cfg,
        "validation",
        start_offset=pd.Timedelta(hours=12),
    )
    base_len = len(val_base["symbol_equities"][sym])
    assert len(val_1h["symbol_equities"][sym]) == base_len - 1
    assert len(val_12h["symbol_equities"][sym]) == base_len - 12
    assert val_1h["symbol_equities"][sym].index[0] == (
        val_base["symbol_equities"][sym].index[0] + pd.Timedelta(hours=1)
    )
    assert val_12h["symbol_equities"][sym].index[0] == (
        val_base["symbol_equities"][sym].index[0] + pd.Timedelta(hours=12)
    )


def test_validate_cli_hourly_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = _setup_synthetic_hourly_env(tmp_path, monkeypatch)
    monkeypatch.setattr(report, "_git_dirty", lambda: False)
    runs_dir = tmp_path / "runs"

    code = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 6, "slow": 24, "band": 0.0}',
            "--split",
            "validation",
            "--config",
            str(cfg_path),
        ]
    )
    assert code == 0

    run_dirs = list(runs_dir.glob("*_sma_cross_validation_1h"))
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]

    # Ledger is per-interval and only records evaluated config + buy_hold (not timing/PBO/SPA)
    assert trials.configs_tried(runs_dir / "trials_1h.jsonl") == 2

    raw_val_json = (run_dir / "validation.json").read_text(encoding="utf-8")
    assert "NaN" not in raw_val_json
    val_data = json.loads(raw_val_json)

    assert val_data["interval"] == "1h"
    assert val_data["periods_per_year"] == pytest.approx(8760.0)

    # Multiple testing section present and populated
    mt = val_data["statistics"]["multiple_testing"]
    assert mt["diagnostic_only"] is True
    assert mt["n_tested"] >= 1
    assert mt["n_excluded"] >= 0
    assert mt["evaluated_in_universe"] is True
    assert isinstance(mt["evaluated_survives_holm"], bool)
    assert mt["spa"]["p_value"] is not None
    assert 0.0 <= mt["spa"]["p_value"] <= 1.0
    assert len(mt["holm"]["adjusted_p_values"]) == mt["n_tested"]

    # Timing sensitivity has delay (+1, +2, +3, +6) and sub-daily shifts (+1h, +12h)
    ts = val_data["timing_sensitivity"]
    assert ts["interval"] == "1h"
    assert ts["is_subdaily"] is True
    assert [v["key"] for v in ts["variants"]] == [
        "delay_1bar",
        "delay_2bar",
        "delay_3bar",
        "delay_6bar",
        "start_shift_1h",
        "start_shift_12h",
    ]

    # Portfolio metrics include turnover fields
    port_m = json.loads((run_dir / "portfolio" / "metrics.json").read_text(encoding="utf-8"))
    assert port_m["trades_per_year"] is not None and port_m["trades_per_year"] > 0.0
    assert port_m["turnover_per_year"] is not None and port_m["turnover_per_year"] > 0.0

    # Report renders new columns, interval/annualisation header, timing sensitivity, daily label, SPA/Holm
    report_text = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "Trades/Yr" in report_text
    assert "Turnover/Yr" in report_text
    assert "1h" in report_text
    assert "sqrt(8760)" in report_text
    assert "## Timing Sensitivity" in report_text
    assert "Split start +1h" in report_text
    assert "Split start +12h" in report_text
    assert "annualised from daily returns (sqrt(365))" in report_text
    assert "### Multiple Testing (SPA / Holm" in report_text

    # High min_trades_inference excludes all grid configs from PBO & SPA/Holm and flags evaluated config
    cfg_strict = cli.load_config(cfg_path)
    cfg_strict["validation"]["min_trades_inference"] = 10000
    strict_cfg_path = tmp_path / "config_1h_strict.yaml"
    with open(strict_cfg_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg_strict, f)

    code_strict = cli.main(
        [
            "validate",
            "--strategy",
            "sma_cross",
            "--params",
            '{"fast": 6, "slow": 24, "band": 0.0}',
            "--split",
            "validation",
            "--config",
            str(strict_cfg_path),
        ]
    )
    assert code_strict == 0
    strict_dirs = sorted(runs_dir.glob("*_sma_cross_validation_1h*"))
    assert len(strict_dirs) == 2
    strict_dir = [d for d in strict_dirs if d != run_dir][0]
    strict_val = json.loads((strict_dir / "validation.json").read_text(encoding="utf-8"))
    strict_stats = strict_val["statistics"]
    assert strict_stats["excluded_from_inference"] is True
    assert strict_stats["statistical_tier"] == "not enough evidence"
    assert strict_stats["pbo"]["pbo"] is None
    assert strict_stats["pbo"]["n_excluded"] == 4
    assert strict_stats["pbo_pooled"]["pbo"] is None
    assert strict_stats["pbo_pooled"]["n_excluded"] == 5
    assert strict_stats["multiple_testing"]["n_tested"] == 0
    assert strict_stats["multiple_testing"]["n_excluded"] == 5
    assert strict_stats["multiple_testing"]["evaluated_in_universe"] is False
    assert strict_stats["multiple_testing"]["evaluated_survives_holm"] is None
