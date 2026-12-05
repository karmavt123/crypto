"""Unit tests for portfolio equity combination."""

from __future__ import annotations

import pandas as pd
import pytest

from crypto_bt import portfolio


def test_late_starting_coin_creates_no_jump_when_flat() -> None:
    idx_early = pd.date_range("2020-01-01", periods=10, freq="D", tz="UTC", name="open_time")
    idx_late = pd.date_range("2020-01-05", periods=6, freq="D", tz="UTC", name="open_time")

    eq_a = pd.Series(1000.0, index=idx_early)
    eq_b = pd.Series(1000.0, index=idx_late)

    combined = portfolio.combine({"A": eq_a, "B": eq_b}, initial=1000.0)

    assert len(combined) == 10
    assert combined.index.equals(idx_early)
    assert combined.to_list() == pytest.approx([2000.0] * 10)


def test_portfolio_forward_fills_after_last_date() -> None:
    idx_a = pd.date_range("2020-01-01", periods=4, freq="D", tz="UTC", name="open_time")
    idx_b = pd.date_range("2020-01-02", periods=2, freq="D", tz="UTC", name="open_time")

    eq_a = pd.Series([1000.0, 1100.0, 1200.0, 1300.0], index=idx_a)
    eq_b = pd.Series([1000.0, 1050.0], index=idx_b)

    combined = portfolio.combine({"A": eq_a, "B": eq_b}, initial=1000.0)

    # Day 0: A=1000, B=1000 (idle) -> 2000
    # Day 1: A=1100, B=1000        -> 2100
    # Day 2: A=1200, B=1050        -> 2250
    # Day 3: A=1300, B=1050 (ffill)-> 2350
    assert combined.to_list() == pytest.approx([2000.0, 2100.0, 2250.0, 2350.0])
