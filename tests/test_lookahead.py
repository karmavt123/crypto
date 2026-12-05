"""Look-ahead bias test helper (reusable for all strategies) and strategy tests."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from crypto_bt.strategies import buy_hold, donchian, rsi_mr, sma_cross


def _make_ohlcv(n: int = 300, seed: int = 7) -> pd.DataFrame:
    """Create a synthetic OHLCV series with oscillating trend + noise so signals change."""
    rng = np.random.default_rng(seed)
    index = pd.date_range("2020-01-01", periods=n, freq="D", tz="UTC", name="open_time")
    t = np.arange(n, dtype=np.float64)
    wave = 100.0 + 0.05 * t + 35.0 * np.sin(2.0 * np.pi * t / 60.0)
    close = wave + rng.uniform(-0.4, 0.4, size=n)
    open_ = np.concatenate(([close[0]], close[:-1]))
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.0, 0.005, size=n))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.0, 0.005, size=n))
    volume = rng.uniform(10.0, 500.0, size=n)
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
        index=index,
    )


def assert_no_lookahead(signal_fn, df: pd.DataFrame, **params) -> None:
    """Assert that for EVERY cut index t, altering data after t does not change
    signals at indices 0..t."""
    base = signal_fn(df, **params)
    assert isinstance(base, pd.Series)
    assert base.index.equals(df.index)
    assert base.dtype == np.int64
    assert set(base.unique()).issubset({0, 1})

    rng = np.random.default_rng(123)
    for t in range(len(df)):
        if t + 1 < len(df):
            mutated = df.copy()
            n_after = len(df) - (t + 1)
            price_scale = rng.uniform(0.2, 5.0, size=n_after)
            for col in ("open", "high", "low", "close"):
                vals = mutated[col].to_numpy(dtype=np.float64, copy=True)
                vals[t + 1 :] = vals[t + 1 :] * price_scale
                mutated[col] = vals
            if "volume" in mutated.columns:
                vol = mutated["volume"].to_numpy(dtype=np.float64, copy=True)
                vol[t + 1 :] = vol[t + 1 :] * rng.uniform(0.1, 10.0, size=n_after)
                mutated["volume"] = vol

            mutated_sig = signal_fn(mutated, **params)
            pd.testing.assert_series_equal(
                base.iloc[: t + 1],
                mutated_sig.iloc[: t + 1],
                check_names=False,
            )

        truncated_sig = signal_fn(df.iloc[: t + 1], **params)
        pd.testing.assert_series_equal(
            base.iloc[: t + 1],
            truncated_sig,
            check_names=False,
        )


def test_buy_hold_no_lookahead() -> None:
    df = _make_ohlcv(n=30)
    assert_no_lookahead(buy_hold.signals, df)


@pytest.mark.parametrize(
    ("signal_fn", "params"),
    [
        (sma_cross.signals, {"fast": 5, "slow": 20}),
        (sma_cross.signals, {"fast": 10, "slow": 50}),
        (sma_cross.signals, {"fast": 5, "slow": 20, "band": 0.01}),
        (sma_cross.signals, {"fast": 10, "slow": 50, "band": 0.003}),
        (donchian.signals, {"n_entry": 20, "n_exit": 10}),
        (donchian.signals, {"n_entry": 10, "n_exit": 5}),
        (donchian.signals, {"n_entry": 20, "n_exit": 10, "band": 0.01}),
        (donchian.signals, {"n_entry": 10, "n_exit": 5, "band": 0.003}),
        (rsi_mr.signals, {"period": 14, "buy_th": 30, "sell_th": 70}),
        (rsi_mr.signals, {"period": 7, "buy_th": 25, "sell_th": 60}),
    ],
)
def test_strategies_no_lookahead_and_non_constant(signal_fn, params: dict) -> None:
    df = _make_ohlcv(n=300, seed=7)
    sig = signal_fn(df, **params)
    assert set(sig.unique()) == {0, 1}, f"Signal is constant for {signal_fn.__module__} {params}"
    assert_no_lookahead(signal_fn, df, **params)


def test_helper_catches_leaky_strategy() -> None:
    df = _make_ohlcv(n=20)

    def leaky_signals(frame: pd.DataFrame) -> pd.Series:
        future_up = (frame["close"].shift(-1) > frame["close"]).fillna(False)
        return future_up.astype("int64")

    with pytest.raises(AssertionError):
        assert_no_lookahead(leaky_signals, df)
