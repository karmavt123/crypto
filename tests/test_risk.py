"""Offline tests for SPEC section 19 (engine_frac, risk overlays, and kill-switch)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import warnings

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import cli, data, engine, engine_frac, risk

SYMBOLS = ["SYMAUSDT", "SYMBUSDT"]
INTERVAL = "1h"


def _make_hourly_df(
    start_iso: str,
    n_bars: int,
    seed: int,
    base_price: float = 100.0,
) -> pd.DataFrame:
    """Create a deterministic, valid hourly OHLCV DataFrame with multi-day swings."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start_iso, periods=n_bars, freq="1h", tz="UTC")
    t = np.arange(n_bars, dtype=np.float64)
    step_ret = 0.003 * np.sin(2.0 * np.pi * t / 72.0) + rng.normal(0.0001, 0.006, size=n_bars)
    close = base_price * np.exp(np.cumsum(step_ret))
    open_ = np.empty_like(close)
    open_[0] = base_price
    open_[1:] = close[:-1]
    spread = rng.uniform(0.0005, 0.004, size=n_bars)
    high = np.maximum(open_, close) * (1.0 + spread)
    low = np.minimum(open_, close) * (1.0 - spread)
    volume = rng.uniform(50.0, 500.0, size=n_bars)
    quote_volume = volume * close
    trades = rng.integers(20, 400, size=n_bars, dtype=np.int64)

    df = pd.DataFrame(
        {
            "open": open_.astype("float64"),
            "high": high.astype("float64"),
            "low": low.astype("float64"),
            "close": close.astype("float64"),
            "volume": volume.astype("float64"),
            "quote_volume": quote_volume.astype("float64"),
            "trades": trades,
            "filled": np.zeros(n_bars, dtype=np.bool_),
        },
        index=idx,
    )
    df.index.name = "open_time"
    data.validate(df, interval=INTERVAL)
    return df


def _make_flat_hourly_df(start_iso: str, n_bars: int, price: float = 100.0) -> pd.DataFrame:
    idx = pd.date_range(start_iso, periods=n_bars, freq="1h", tz="UTC")
    arr = np.full(n_bars, float(price), dtype=np.float64)
    df = pd.DataFrame(
        {
            "open": arr,
            "high": arr,
            "low": arr,
            "close": arr,
            "volume": np.full(n_bars, 100.0, dtype=np.float64),
            "quote_volume": np.full(n_bars, 100.0 * price, dtype=np.float64),
            "trades": np.full(n_bars, 10, dtype=np.int64),
            "filled": np.zeros(n_bars, dtype=np.bool_),
        },
        index=idx,
    )
    df.index.name = "open_time"
    data.validate(df, interval=INTERVAL)
    return df


def _make_base_cfg(
    symbols: list[str] | None = None,
    train_end: str = "2023-12-31",
    validation_end: str = "2024-01-31",
) -> dict[str, Any]:
    return {
        "market": {
            "symbols": list(SYMBOLS if symbols is None else symbols),
            "interval": INTERVAL,
        },
        "costs": {
            "fee_per_side": 0.001,
            "slippage_per_side": 0.0005,
        },
        "capital": {
            "initial_usdt": 1000.0,
        },
        "split": {
            "train_end": train_end,
            "validation_end": validation_end,
            "final_split": "holdout",
        },
    }


def _make_risk_cfg(
    base_config_path: str | Path,
    *,
    half_life_bars: int = 24,
    band: float = 0.2,
    sigma_target: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "base_config": str(base_config_path),
        "half_life_bars": half_life_bars,
        "band": band,
        "signals": [
            {
                "id": "donchian_small",
                "strategy": "donchian",
                "params": {"n_entry": 24, "n_exit": 12, "band": 0.0},
            },
            {
                "id": "sma_small",
                "strategy": "sma_cross",
                "params": {"fast": 6, "slow": 24, "band": 0.005},
            },
        ],
        "overlays": ["VT", "DVT"],
        "criteria": {
            "mdd_rel_reduction_min": 0.20,
            "sharpe_drop_max": 0.10,
            "cost_mult_positive": 2,
        },
        "sigma_target": {"VT": {}, "DVT": {}} if sigma_target is None else sigma_target,
    }


def _write_yaml(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return path


def _write_parquets(
    data_dir: Path,
    dfs: dict[str, pd.DataFrame],
) -> dict[str, tuple[pd.DataFrame, Path, str]]:
    proc = data_dir / "processed"
    proc.mkdir(parents=True, exist_ok=True)
    loaded: dict[str, tuple[pd.DataFrame, Path, str]] = {}
    for sym, df in dfs.items():
        p = proc / f"{sym}_{INTERVAL}.parquet"
        df.to_parquet(p)
        loaded[sym] = (df, p, data.file_sha256(p))
    return loaded


# 1. engine_frac equals engine.run for random 0/1 weights (several seeds, fee/slippage > 0).
def test_engine_frac_equals_engine_run_for_binary_weights() -> None:
    empty_eq, empty_trades, empty_hw = engine_frac.run_weights(
        np.array([]), np.array([]), np.array([]), fee=0.001, slippage=0.0005, initial=1000.0
    )
    assert len(empty_eq) == 0 and empty_trades == [] and len(empty_hw) == 0

    for seed in (0, 1, 7, 42, 99):
        rng = np.random.default_rng(seed)
        n = 250
        rets = rng.normal(0.0003, 0.015, size=n)
        close = 100.0 * np.exp(np.cumsum(rets))
        open_ = np.empty_like(close)
        open_[0] = 100.0
        open_[1:] = close[:-1] * (1.0 + rng.normal(0.0, 0.002, size=n - 1))

        if seed == 0:
            sig = np.zeros(n, dtype=np.int64)
        elif seed == 1:
            sig = np.ones(n, dtype=np.int64)
        else:
            sig = rng.integers(0, 2, size=n, dtype=np.int64)

        eq_ref, trades_ref = engine.run(
            open_, close, sig, fee=0.001, slippage=0.0005, initial=1000.0
        )
        eq_frac, trades_frac, hw = engine_frac.run_weights(
            open_,
            close,
            sig.astype(np.float64),
            fee=0.001,
            slippage=0.0005,
            initial=1000.0,
            band=0.0,
        )

        assert np.array_equal(eq_frac, eq_ref)
        assert trades_frac == trades_ref
        assert hw[0] == 0.0
        assert np.all((hw >= 0.0) & (hw <= 1.0 + 1e-12))
        for t in range(1, n):
            if sig[t - 1] == 0:
                assert hw[t] == 0.0
            else:
                assert hw[t] == pytest.approx(1.0, abs=1e-12)


# 2. Fractional entry: traded value V == 0.5*equity_open (exact), zero-cost weight == 0.5, costs on V only.
def test_engine_frac_fractional_entry_and_costs() -> None:
    open_ = np.array([100.0, 100.0], dtype=np.float64)
    close = np.array([100.0, 100.0], dtype=np.float64)
    weight = np.array([0.5, 0.5], dtype=np.float64)
    initial = 1000.0

    # Zero-cost check: qty * open / equity_open == 0.5 exactly.
    eq0, trades0, hw0 = engine_frac.run_weights(
        open_, close, weight, fee=0.0, slippage=0.0, initial=initial, band=0.0
    )
    assert len(trades0) == 1
    t0 = trades0[0]
    assert t0["side"] == "buy"
    assert t0["index"] == 1
    assert t0["reason"] == "signal"
    assert t0["pnl"] is None
    assert t0["qty"] * open_[1] / initial == pytest.approx(0.5, abs=1e-12)
    cash0 = eq0[1] - t0["qty"] * close[1]
    assert cash0 == pytest.approx(0.5 * initial, abs=1e-12)
    assert hw0[1] == pytest.approx(0.5, abs=1e-12)

    # With fee and slippage > 0: traded value V == 0.5 * equity_open (exact); costs on V only.
    fee = 0.001
    slippage = 0.0005
    eq1, trades1, _ = engine_frac.run_weights(
        open_, close, weight, fee=fee, slippage=slippage, initial=initial, band=0.0
    )
    assert len(trades1) == 1
    t1 = trades1[0]
    expected_v = 0.5 * initial
    cash_after = eq1[1] - t1["qty"] * close[1]
    traded_v = t1["fee"] / fee
    assert traded_v == pytest.approx(expected_v, rel=1e-12)
    assert cash_after == pytest.approx(0.5 * initial, abs=1e-9)
    assert t1["fill_price"] == open_[1] * (1.0 + slippage)
    assert t1["fee"] == expected_v * fee
    assert t1["slippage_cost"] == abs(t1["fill_price"] - open_[1]) * t1["qty"]


# 3. Band behavior: 0.6/0.7 with band 0.2 -> no rebalances; 0.6 -> 0.9 -> one rebalance up.
def test_engine_frac_band_and_rebalance_up() -> None:
    prices = np.full(6, 100.0, dtype=np.float64)
    w_no_reb = np.array([0.6, 0.7, 0.6, 0.7, 0.6, 0.7], dtype=np.float64)
    _, trades_no_reb, _ = engine_frac.run_weights(
        prices, prices, w_no_reb, fee=0.001, slippage=0.0005, initial=1000.0, band=0.2
    )
    assert [t["side"] for t in trades_no_reb] == ["buy"]

    prices4 = np.full(4, 100.0, dtype=np.float64)
    w_reb_up = np.array([0.6, 0.6, 0.9, 0.9], dtype=np.float64)
    _, trades_up, _ = engine_frac.run_weights(
        prices4, prices4, w_reb_up, fee=0.001, slippage=0.0005, initial=1000.0, band=0.2
    )
    assert [t["side"] for t in trades_up] == ["buy", "rebalance"]
    assert trades_up[1]["index"] == 3
    assert trades_up[1]["direction"] == "up"
    assert trades_up[1]["reason"] == "rebalance"
    assert trades_up[1]["pnl"] is None


# 3b. Rebalance down 0.9 -> 0.5 and full exit after rebalance (cash conservation + pnl).
def test_engine_frac_rebalance_down_and_full_exit_conservation() -> None:
    open_ = np.array([100.0, 100.0, 110.0, 120.0, 115.0], dtype=np.float64)
    close = np.array([100.0, 108.0, 118.0, 116.0, 115.0], dtype=np.float64)
    weight = np.array([0.9, 0.5, 0.5, 0.0, 0.0], dtype=np.float64)
    fee = 0.001
    slippage = 0.0005
    initial = 1000.0

    eq, trades, hw = engine_frac.run_weights(
        open_, close, weight, fee=fee, slippage=slippage, initial=initial, band=0.2
    )
    assert [t["side"] for t in trades] == ["buy", "rebalance", "sell"]
    t_buy, t_reb, t_sell = trades
    assert t_reb["index"] == 2
    assert t_reb["direction"] == "down"
    assert t_reb["reason"] == "rebalance"
    assert t_reb["pnl"] is None
    assert t_sell["index"] == 4
    assert t_sell["reason"] == "signal"
    assert hw[4] == 0.0

    # Quantity conservation: rebalance sell + full exit sell == initial buy qty.
    assert t_reb["qty"] + t_sell["qty"] == pytest.approx(t_buy["qty"], abs=1e-12)

    # Full exit pnl == cash_after_exit - equity_open_at_entry (here eq[4] - initial).
    assert t_sell["pnl"] == pytest.approx(eq[4] - initial, abs=1e-12)

    # Exact cash conservation across entry, rebalance down, and exit.
    total_fees = sum(t["fee"] for t in trades)
    total_slip = sum(t["slippage_cost"] for t in trades)
    gross_pnl = (
        t_reb["qty"] * (t_reb["price"] - t_buy["price"])
        + t_sell["qty"] * (t_sell["price"] - t_buy["price"])
    )
    assert t_sell["pnl"] == pytest.approx(gross_pnl - total_fees - total_slip, abs=1e-10)


# 4. Invalid weights / parameters raise ValueError; overlay_weights never exceeds 1.
def test_engine_frac_invalid_inputs() -> None:
    p = np.array([100.0, 101.0, 102.0], dtype=np.float64)
    for bad_w in (
        np.array([0.0, -0.01, 0.5]),
        np.array([0.0, 1.01, 0.5]),
        np.array([0.0, np.nan, 0.5]),
        np.array([0.0, np.inf, 0.5]),
    ):
        with pytest.raises(ValueError):
            engine_frac.run_weights(p, p, bad_w, fee=0.0, slippage=0.0, initial=1000.0)

    good_w = np.array([0.5, 0.5, 0.5])
    for bad_band in (-0.1, 1.0, 1.5, float("nan"), True):
        with pytest.raises(ValueError):
            engine_frac.run_weights(p, p, good_w, fee=0.0, slippage=0.0, initial=1000.0, band=bad_band)

    with pytest.raises(ValueError):
        engine_frac.run_weights(p, p, good_w, fee=0.0, slippage=0.0, initial=0.0)
    with pytest.raises(ValueError):
        engine_frac.run_weights(p, p, good_w, fee=-0.001, slippage=0.0, initial=1000.0)
    with pytest.raises(ValueError):
        engine_frac.run_weights(p, p, good_w, fee=0.0, slippage=-0.001, initial=1000.0)


# 5. ewma_sigma no look-ahead (before, at, after half_life_bars) & downside uses negative returns only.
def test_ewma_sigma_no_lookahead_and_downside() -> None:
    df = _make_hourly_df("2024-01-01T00:00:00Z", n_bars=120, seed=123)
    close = df["close"]
    hl = 24
    sig = pd.Series(np.where(np.arange(len(df)) % 5 < 3, 1, 0), index=df.index, dtype="float64")
    target = 0.5

    for downside in (False, True):
        full_sigma = risk.ewma_sigma(close, hl, downside=downside)
        full_w = risk.overlay_weights(sig, full_sigma, target)

        # Before, at, and after half_life_bars.
        for cut in (10, 23, 24, 25, 48, 90, 119):
            trunc_sigma = risk.ewma_sigma(close.iloc[:cut], hl, downside=downside)
            pd.testing.assert_series_equal(trunc_sigma, full_sigma.iloc[:cut])

            trunc_w = risk.overlay_weights(sig.iloc[:cut], trunc_sigma, target)
            pd.testing.assert_series_equal(trunc_w, full_w.iloc[:cut])

    # All-positive returns -> downside sigma is NaN during warm-up and 0.0 after.
    idx = pd.date_range("2024-01-01T00:00:00Z", periods=80, freq="1h", tz="UTC")
    up_close = pd.Series(100.0 * (1.002 ** np.arange(80)), index=idx, dtype="float64")
    ds = risk.ewma_sigma(up_close, half_life_bars=hl, downside=True)
    assert ds.iloc[:hl].isna().all()
    assert (ds.iloc[hl:] == 0.0).all()


# 6. overlay_weights: NaN/<=0 sigma -> factor 1 (no RuntimeWarning), high sigma scales down, <= 1 always.
def test_overlay_weights_scaling_and_no_warnings() -> None:
    idx = pd.date_range("2024-01-01T00:00:00Z", periods=9, freq="1h", tz="UTC")
    sig = pd.Series([1, 1, 1, 1, 1, 1, 1, 1, 0], index=idx, dtype="float64")
    sigma_hat = pd.Series(
        [np.nan, 0.0, -0.5, 0.2, 0.5, 1.0, 2.0, 1e-12, 2.0],
        index=idx,
        dtype="float64",
    )

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        w = risk.overlay_weights(sig, sigma_hat, sigma_target=0.5)

    expected = np.array([1.0, 1.0, 1.0, 1.0, 1.0, 0.5, 0.25, 1.0, 0.0], dtype=np.float64)
    np.testing.assert_allclose(w.to_numpy(), expected, rtol=0.0, atol=1e-12)
    assert (w <= 1.0).all()
    assert (w >= 0.0).all()

    with pytest.raises(ValueError):
        risk.overlay_weights(sig, sigma_hat, sigma_target=0.0)


# 7. run_config with overlay=None equals cli.backtest on synthetic 2-symbol dataset (incl. late-listed coin).
def test_run_config_matches_cli_backtest_and_overlay_metrics(tmp_path: Path) -> None:
    dfs = {
        SYMBOLS[0]: _make_hourly_df("2023-12-01T00:00:00Z", n_bars=960, seed=11, base_price=100.0),
        # Late-listed second symbol starts 48 hours later.
        SYMBOLS[1]: _make_hourly_df("2023-12-03T00:00:00Z", n_bars=912, seed=22, base_price=50.0),
    }
    loaded = _write_parquets(tmp_path / "data", dfs)
    base_cfg = _make_base_cfg(train_end="2023-12-20", validation_end="2024-01-10")
    targets = risk.sigma_targets(base_cfg, half_life_bars=24, loaded_data=loaded)
    risk_cfg = _make_risk_cfg(
        tmp_path / "base.yaml", half_life_bars=24, band=0.2, sigma_target=targets
    )
    sig_entry = risk_cfg["signals"][0]

    for split_name in ("train", "validation"):
        bt_res = cli.backtest(
            sig_entry["strategy"],
            sig_entry["params"],
            base_cfg,
            split_name,
            loaded_data=loaded,
        )
        rc_base = risk.run_config(
            risk_cfg,
            base_cfg,
            split_name,
            sig_entry,
            overlay=None,
            cost_mult=1.0,
            loaded_data=loaded,
        )
        pd.testing.assert_series_equal(rc_base["portfolio_equity"], bt_res["portfolio_equity"])
        assert rc_base["portfolio_metrics"] == bt_res["portfolio_metrics"]
        assert rc_base["num_rebalances"] == 0

    # Verify overlay run & late-listed coin held_weight averaging (fillna(0.0)).
    rc_vt = risk.run_config(
        risk_cfg,
        base_cfg,
        "train",
        sig_entry,
        overlay="VT",
        cost_mult=1.0,
        loaded_data=loaded,
    )
    assert 0.0 <= rc_vt["avg_weight"] <= 1.0
    assert rc_vt["turnover_per_year"] == rc_vt["portfolio_metrics"]["turnover_per_year"]
    assert rc_vt["total_costs_pct"] == rc_vt["portfolio_metrics"]["total_costs_pct"]
    port_idx = rc_vt["portfolio_equity"].index
    expected_avg_w = float(
        np.mean(
            [
                rc_vt["symbol_held_weights"][sym].reindex(port_idx).fillna(0.0).to_numpy()
                for sym in SYMBOLS
            ]
        )
    )
    assert rc_vt["avg_weight"] == pytest.approx(expected_avg_w, abs=1e-12)


# 8. Risk commands refuse holdout/test; load_risk_config rejects invalid configs.
def test_split_guards_and_load_risk_config_validation(tmp_path: Path) -> None:
    # Real pre-registration config in repo validates cleanly with require_targets=False
    # (works both before and after Train sigma_target values are filled in).
    repo_cfg = Path(__file__).resolve().parents[1] / "configs" / "risk_overlays.yaml"
    loaded_repo = risk.load_risk_config(repo_cfg, require_targets=False)
    assert loaded_repo["half_life_bars"] == 720
    assert loaded_repo["band"] == 0.2
    assert loaded_repo["overlays"] == ["VT", "DVT"]

    base_cfg = _make_base_cfg()
    base_path = _write_yaml(tmp_path / "base.yaml", base_cfg)

    # Empty sigma_target is accepted when require_targets=False and rejected when True.
    empty_path = _write_yaml(tmp_path / "empty_targets.yaml", _make_risk_cfg(base_path))
    assert risk.load_risk_config(empty_path, require_targets=False)["sigma_target"] == {
        "VT": {},
        "DVT": {},
    }
    with pytest.raises(ValueError, match="empty|missing"):
        risk.load_risk_config(empty_path, require_targets=True)
    good_targets = {
        "VT": {SYMBOLS[0]: 0.5, SYMBOLS[1]: 0.6},
        "DVT": {SYMBOLS[0]: 0.3, SYMBOLS[1]: 0.4},
    }
    valid_cfg = _make_risk_cfg(base_path, sigma_target=good_targets)
    valid_path = _write_yaml(tmp_path / "valid.yaml", valid_cfg)
    assert risk.load_risk_config(valid_path, require_targets=True)["overlays"] == ["VT", "DVT"]

    # VT: null allowed when require_targets=False, rejected when True.
    null_cfg = _make_risk_cfg(base_path, sigma_target={"VT": None, "DVT": {}})
    null_path = _write_yaml(tmp_path / "null_targets.yaml", null_cfg)
    assert risk.load_risk_config(null_path, require_targets=False)["sigma_target"]["VT"] == {}
    with pytest.raises(ValueError):
        risk.load_risk_config(null_path, require_targets=True)

    # Reject unknown overlay, bad band, bad half_life, invalid signals, bool in criteria, incomplete targets.
    bad_cases: list[dict[str, Any]] = [
        {**valid_cfg, "overlays": ["TS"]},
        {**valid_cfg, "band": -0.1},
        {**valid_cfg, "band": 1.0},
        {**valid_cfg, "band": True},
        {**valid_cfg, "half_life_bars": 0},
        {**valid_cfg, "half_life_bars": True},
        {**valid_cfg, "signals": []},
        {
            **valid_cfg,
            "signals": [
                {"id": "dup", "strategy": "donchian", "params": {"n_entry": 24, "n_exit": 12}},
                {"id": "dup", "strategy": "sma_cross", "params": {"fast": 6, "slow": 24}},
            ],
        },
        {
            **valid_cfg,
            "signals": [{"id": "x", "strategy": "nonexistent", "params": {}}],
        },
        {
            **valid_cfg,
            "signals": [
                {"id": "bad_d", "strategy": "donchian", "params": {"n_entry": 12, "n_exit": 24}},
            ],
        },
        {
            **valid_cfg,
            "criteria": {
                "mdd_rel_reduction_min": True,
                "sharpe_drop_max": 0.1,
                "cost_mult_positive": 2,
            },
        },
        {
            **valid_cfg,
            "sigma_target": {"VT": {SYMBOLS[0]: 0.5}, "DVT": good_targets["DVT"]},
        },
        {
            **valid_cfg,
            "sigma_target": {
                "VT": {SYMBOLS[0]: -0.5, SYMBOLS[1]: 0.6},
                "DVT": good_targets["DVT"],
            },
        },
    ]
    for idx, bad in enumerate(bad_cases):
        p = _write_yaml(tmp_path / f"bad_{idx}.yaml", bad)
        with pytest.raises(ValueError):
            risk.load_risk_config(p, require_targets=True)

    # Risk functions refuse holdout, test, and trainval directly.
    for bad_split in ("holdout", "test", "trainval", "other"):
        with pytest.raises(ValueError):
            risk.run_config(valid_cfg, base_cfg, bad_split, valid_cfg["signals"][0], overlay=None)
        with pytest.raises(ValueError):
            risk.evaluate(valid_cfg, base_cfg, bad_split)

    # CLI argparse refuses --split holdout and --split test.
    for bad_split in ("holdout", "test"):
        with pytest.raises(SystemExit) as exc_info:
            cli.main(["risk-backtest", "--split", bad_split, "--risk-config", str(valid_path)])
        assert exc_info.value.code != 0

    # sigma_targets raises ValueError when train split is too short or DVT median == 0.
    short_dfs = {
        sym: _make_hourly_df("2023-12-30T00:00:00Z", n_bars=20, seed=idx + 1)
        for idx, sym in enumerate(SYMBOLS)
    }
    with pytest.raises(ValueError, match="No valid"):
        risk.sigma_targets(base_cfg, half_life_bars=24, loaded_data=short_dfs)

    up_idx = pd.date_range("2023-12-01T00:00:00Z", periods=100, freq="1h", tz="UTC")
    up_close = 100.0 * (1.001 ** np.arange(100))
    up_df = pd.DataFrame(
        {
            "open": up_close,
            "high": up_close * 1.001,
            "low": up_close * 0.999,
            "close": up_close,
            "volume": np.full(100, 100.0),
            "quote_volume": up_close * 100.0,
            "trades": np.full(100, 10, dtype=np.int64),
            "filled": np.zeros(100, dtype=np.bool_),
        },
        index=up_idx,
    )
    up_df.index.name = "open_time"
    with pytest.raises(ValueError, match="Non-positive"):
        risk.sigma_targets(
            base_cfg,
            half_life_bars=24,
            loaded_data={SYMBOLS[0]: up_df, SYMBOLS[1]: up_df},
        )


# 9. kill_switch_table: ordering q99 <= stop_new <= warn <= 0, deterministic, n < 365, n == 0, BL formulas.
def test_kill_switch_table_properties() -> None:
    rng = np.random.default_rng(7)
    r = rng.normal(0.001, 0.03, size=200)  # n < 365

    ks1 = risk.kill_switch_table(r, seed=42, n_boot=300, mean_block=20.0)
    ks2 = risk.kill_switch_table(r, seed=42, n_boot=300, mean_block=20.0)
    assert ks1 == ks2
    assert ks1["days"] == 200
    assert ks1["q99"] <= ks1["stop_new"] <= ks1["warn"] <= 0.0
    assert ks1["daily_loss_limit"] >= 0.0

    # Empty series -> None values.
    ks_empty = risk.kill_switch_table(np.array([], dtype=np.float64), seed=42, n_boot=100)
    assert ks_empty["days"] == 0
    assert ks_empty["warn"] is None
    assert ks_empty["stop_new"] is None
    assert ks_empty["q99"] is None
    assert ks_empty["daily_loss_limit"] is None
    assert ks_empty["bailey_lopez_de_prado"]["raw_mean"]["max_ql_95"] is None

    # Negative mean -> Bailey-Lopez de Prado values are None.
    r_neg = np.array([-0.02, -0.01, -0.03, 0.005, -0.015] * 20, dtype=np.float64)
    ks_neg = risk.kill_switch_table(r_neg, seed=42, n_boot=100)
    assert ks_neg["bailey_lopez_de_prado"]["raw_mean"]["max_ql_95"] is None
    assert ks_neg["bailey_lopez_de_prado"]["raw_mean"]["tuw_95_years"] is None
    assert ks_neg["bailey_lopez_de_prado"]["half_mean"]["max_ql_95"] is None
    assert ks_neg["bailey_lopez_de_prado"]["half_mean"]["tuw_95_years"] is None

    # Exact Sharpe 0.5 check: TuW95 == (Z95 / 0.5)^2 ~= 10.822 years; half-mean doubles MaxQL and quadruples TuW.
    base_arr = rng.normal(0.0, 1.0, size=400)
    base_arr = (base_arr - np.mean(base_arr)) / np.std(base_arr, ddof=1)
    sigma_daily = 0.02
    mu_daily = 0.5 * sigma_daily / np.sqrt(365.0)
    r_sr05 = mu_daily + sigma_daily * base_arr
    ks_sr = risk.kill_switch_table(r_sr05, seed=42, n_boot=50)
    bl_raw = ks_sr["bailey_lopez_de_prado"]["raw_mean"]
    bl_half = ks_sr["bailey_lopez_de_prado"]["half_mean"]
    assert bl_raw["tuw_95_years"] == pytest.approx((risk.Z95 / 0.5) ** 2, rel=1e-6)
    assert bl_half["max_ql_95"] == pytest.approx(2.0 * bl_raw["max_ql_95"], rel=1e-9)
    assert bl_half["tuw_95_years"] == pytest.approx(4.0 * bl_raw["tuw_95_years"], rel=1e-9)


# 10. evaluate, zero-MDD guard, kill_switch_report, markdown rendering, and CLI subcommands.
def test_evaluate_killswitch_and_cli_subcommands(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dfs = {
        SYMBOLS[0]: _make_hourly_df("2023-12-01T00:00:00Z", n_bars=1440, seed=101, base_price=100.0),
        SYMBOLS[1]: _make_hourly_df("2023-12-01T00:00:00Z", n_bars=1440, seed=202, base_price=50.0),
    }
    data_dir = tmp_path / "data"
    loaded = _write_parquets(data_dir, dfs)
    base_cfg = _make_base_cfg(train_end="2023-12-31", validation_end="2024-01-31")
    base_path = _write_yaml(tmp_path / "base.yaml", base_cfg)

    empty_risk_cfg = _make_risk_cfg(base_path, half_life_bars=24, band=0.2)
    empty_risk_path = _write_yaml(tmp_path / "risk_empty.yaml", empty_risk_cfg)

    targets = risk.sigma_targets(base_cfg, half_life_bars=24, loaded_data=loaded)
    yaml_block = risk.format_sigma_targets_yaml(targets)
    parsed_block = yaml.safe_load(yaml_block)
    assert set(parsed_block["sigma_target"].keys()) == {"VT", "DVT"}
    for ov in ("VT", "DVT"):
        for sym in SYMBOLS:
            assert isinstance(parsed_block["sigma_target"][ov][sym], (int, float))
            assert float(parsed_block["sigma_target"][ov][sym]) > 0.0

    filled_risk_cfg = _make_risk_cfg(base_path, half_life_bars=24, band=0.2, sigma_target=targets)
    filled_risk_path = _write_yaml(tmp_path / "risk_filled.yaml", filled_risk_cfg)

    res = risk.evaluate(
        filled_risk_cfg,
        base_cfg,
        "train",
        seed=42,
        n_boot=50,
        loaded_data=loaded,
        risk_config_path=filled_risk_path,
    )
    assert res["n_partB"] == 4
    assert res["buy_hold"]["sharpe"] is not None
    assert len(res["configs"]) == 6  # 2 signals * (base + VT + DVT)
    assert len(res["criteria"]) == 4
    for cfg_item in res["configs"]:
        assert set(cfg_item["cost_sensitivity"].keys()) == {"1x", "2x", "3x"}
        assert "ann_excess" in cfg_item["vs_buy_hold_vol_matched"]
        assert cfg_item["kill_switch_2x"]["days"] > 0

    md = risk.render_markdown(res)
    assert "Diagnostics on already-seen data (SPEC 8.1.1), not evidence; holdout never run." in md
    assert "N_partB = 4" in md
    assert "single-split PASS is not approval" in md
    assert "daily Sharpe" in md

    # Zero-MDD / None-Sharpe guard (flat prices -> base never trades -> mdd_base == 0, sharpe == None).
    flat_dfs = {
        sym: _make_flat_hourly_df("2023-12-01T00:00:00Z", n_bars=960, price=100.0)
        for sym in SYMBOLS
    }
    res_flat = risk.evaluate(
        filled_risk_cfg,
        base_cfg,
        "train",
        seed=42,
        n_boot=20,
        loaded_data=flat_dfs,
    )
    for cr in res_flat["criteria"]:
        assert cr["mdd_rel_reduction"] is None
        assert cr["sharpe_drop"] is None
        assert cr["pass_split"] is False

    # Part A kill_switch_report on pooled trainval.
    ks_rep = risk.kill_switch_report(
        filled_risk_cfg,
        base_cfg,
        cost_mult=2.0,
        seed=42,
        n_boot=50,
        loaded_data=loaded,
        risk_config_path=filled_risk_path,
    )
    assert ks_rep["split"] == "trainval"
    assert ks_rep["cost_mult"] == 2.0
    assert len(ks_rep["entries"]) == 6
    ks_md = risk.render_kill_switch_markdown(ks_rep)
    assert "trainval" in ks_md
    assert "holdout never run" in ks_md

    # CLI tests with monkeypatched data paths, runs_dir, and fast bootstrap.
    runs_dir = tmp_path / "runs"
    monkeypatch.setattr(cli, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(risk, "DEFAULT_N_BOOT", 40)
    monkeypatch.setattr(data, "load", lambda sym, interval="1d", data_dir=data.DATA_DIR: loaded[sym][0])
    monkeypatch.setattr(
        data, "processed_path", lambda sym, interval="1d", data_dir=data.DATA_DIR: loaded[sym][1]
    )

    # 1) risk-sigma-targets prints YAML block and does NOT write files.
    rc_sig = cli.main(["risk-sigma-targets", "--risk-config", str(empty_risk_path)])
    out_sig = capsys.readouterr()
    assert rc_sig == 0
    assert "sigma_target:" in out_sig.out
    assert not runs_dir.exists()

    # 2) risk-backtest refuses empty sigma_target with "Error:" on stderr and rc 1.
    rc_empty = cli.main(
        ["risk-backtest", "--split", "train", "--risk-config", str(empty_risk_path)]
    )
    out_empty = capsys.readouterr()
    assert rc_empty == 1
    assert "Error:" in out_empty.err

    # 3) risk-backtest succeeds on validation and writes risk.md + strict risk.json.
    rc_bt = cli.main(
        ["risk-backtest", "--split", "validation", "--risk-config", str(filled_risk_path)]
    )
    out_bt = capsys.readouterr()
    assert rc_bt == 0
    bt_dir = Path(out_bt.out.strip())
    assert bt_dir.exists()
    assert (bt_dir / "risk.md").exists()
    assert (bt_dir / "risk.json").exists()
    parsed_bt = json.loads((bt_dir / "risk.json").read_text(encoding="utf-8"))
    assert parsed_bt["split"] == "validation"
    assert parsed_bt["n_partB"] == 4

    # 4) risk-killswitch writes killswitch.md + strict killswitch.json.
    rc_ks = cli.main(["risk-killswitch", "--risk-config", str(filled_risk_path)])
    out_ks = capsys.readouterr()
    assert rc_ks == 0
    ks_dir = Path(out_ks.out.strip())
    assert ks_dir.exists()
    assert (ks_dir / "killswitch.md").exists()
    assert (ks_dir / "killswitch.json").exists()
    parsed_ks = json.loads((ks_dir / "killswitch.json").read_text(encoding="utf-8"))
    assert parsed_ks["split"] == "trainval"
    assert parsed_ks["cost_mult"] == 2.0
