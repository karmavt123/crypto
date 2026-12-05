"""Unit tests for the core execution engine."""

from __future__ import annotations

import numpy as np
import pytest

from crypto_bt import engine


def test_fee_and_slippage_four_day_hand_computed() -> None:
    # 4-day example: buy at open[1]=100, hold day 2, sell at open[3]=120.
    initial = 1000.0
    fee = 0.001
    slippage = 0.0005

    open_ = np.array([100.0, 100.0, 110.0, 120.0])
    close = np.array([100.0, 105.0, 115.0, 125.0])
    signal = np.array([1, 1, 0, 1])  # last signal (index 3) must NOT execute

    equity, trades = engine.run(open_, close, signal, fee=fee, slippage=slippage, initial=initial)

    # Hand calculations:
    # t=0: flat -> equity = 1000.0
    # t=1: buy at open[1]=100.0
    #   buy_fill = 100.0 * 1.0005 = 100.05
    #   qty = (1000.0 / 100.05) * (1 - 0.001) = 999.0 / 100.05
    #   buy_fee = 1000.0 * 0.001 = 1.0
    #   buy_slip = |100.05 - 100.0| * qty = 0.05 * qty
    #   equity[1] = qty * 105.0
    # t=2: hold -> equity[2] = qty * 115.0
    # t=3: sell at open[3]=120.0
    #   sell_fill = 120.0 * 0.9995 = 119.94
    #   gross = qty * 119.94
    #   sell_fee = gross * 0.001
    #   cash = gross * 0.999
    #   sell_slip = |119.94 - 120.0| * qty = 0.06 * qty
    #   equity[3] = cash
    buy_fill = 100.05
    qty = (1000.0 / buy_fill) * (1.0 - fee)
    buy_fee = 1.0
    buy_slip = 0.05 * qty

    sell_fill = 119.94
    gross = qty * sell_fill
    sell_fee = gross * fee
    final_cash = gross * (1.0 - fee)
    sell_slip = 0.06 * qty
    expected_pnl = final_cash - initial

    expected_equity = np.array([1000.0, qty * 105.0, qty * 115.0, final_cash])
    assert equity == pytest.approx(expected_equity, rel=1e-12)

    assert len(trades) == 2

    buy = trades[0]
    assert buy["side"] == "buy"
    assert buy["index"] == 1
    assert buy["price"] == pytest.approx(100.0)
    assert buy["fill_price"] == pytest.approx(buy_fill, rel=1e-12)
    assert buy["qty"] == pytest.approx(qty, rel=1e-12)
    assert buy["fee"] == pytest.approx(buy_fee, rel=1e-12)
    assert buy["slippage_cost"] == pytest.approx(buy_slip, rel=1e-12)
    assert buy["reason"] == "signal"
    assert buy["pnl"] is None

    sell = trades[1]
    assert sell["side"] == "sell"
    assert sell["index"] == 3
    assert sell["price"] == pytest.approx(120.0)
    assert sell["fill_price"] == pytest.approx(sell_fill, rel=1e-12)
    assert sell["qty"] == pytest.approx(qty, rel=1e-12)
    assert sell["fee"] == pytest.approx(sell_fee, rel=1e-12)
    assert sell["slippage_cost"] == pytest.approx(sell_slip, rel=1e-12)
    assert sell["reason"] == "signal"
    assert sell["pnl"] == pytest.approx(expected_pnl, rel=1e-12)


def test_buy_hold_zero_costs() -> None:
    initial = 1000.0
    open_ = np.array([95.0, 100.0, 110.0, 108.0, 130.0])
    close = np.array([99.0, 105.0, 107.0, 125.0, 145.0])
    signal = np.ones(len(open_), dtype=np.int64)

    equity, trades = engine.run(open_, close, signal, fee=0.0, slippage=0.0, initial=initial)

    assert equity[-1] / initial == pytest.approx(close[-1] / open_[1], rel=1e-12)
    assert len(trades) == 1
    assert trades[0]["side"] == "buy"
    assert trades[0]["index"] == 1


@pytest.mark.parametrize(
    "signal",
    [
        # Two completed round trips, ends flat
        np.array([1, 1, 0, 0, 1, 0, 0, 0]),
        # One completed round trip + one open position at the end
        np.array([1, 1, 0, 0, 1, 1, 1, 1]),
    ],
)
def test_equity_pnl_consistency(signal: np.ndarray) -> None:
    initial = 1000.0
    fee = 0.001
    slippage = 0.0005
    open_ = np.array([100.0, 102.0, 108.0, 105.0, 98.0, 101.0, 112.0, 115.0])
    close = np.array([101.0, 107.0, 104.0, 99.0, 100.0, 111.0, 114.0, 120.0])

    equity, trades = engine.run(open_, close, signal, fee=fee, slippage=slippage, initial=initial)

    realized_pnl = sum(t["pnl"] for t in trades if t["side"] == "sell")

    if trades and trades[-1]["side"] == "buy":
        open_trade = trades[-1]
        entry_cost = open_trade["qty"] * open_trade["fill_price"] + open_trade["fee"]
        unrealized_pnl = open_trade["qty"] * close[-1] - entry_cost
    else:
        unrealized_pnl = 0.0

    assert equity[-1] == pytest.approx(initial + realized_pnl + unrealized_pnl, rel=1e-12)
