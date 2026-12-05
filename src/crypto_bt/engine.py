"""Core single-asset execution engine (long-only, all-in/all-out)."""

from __future__ import annotations

import numpy as np


def run(
    open_: np.ndarray,
    close: np.ndarray,
    signal: np.ndarray,
    fee: float,
    slippage: float,
    initial: float,
) -> tuple[np.ndarray, list[dict]]:
    """Simulate execution on aligned arrays of equal length.

    Signal at index t is the target position (0 or 1) for t+1 and executes at
    open_[t+1]. The last signal (at n-1) is never executed.

    Returns (equity, trades) where equity[t] = cash + qty * close[t] and trades
    lists every fill; closing "sell" fills also record the round-trip pnl.
    """
    open_arr = np.asarray(open_, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    sig_arr = np.asarray(signal)

    if not (open_arr.ndim == close_arr.ndim == sig_arr.ndim == 1):
        raise ValueError("open_, close, and signal must be 1D arrays")
    n = len(open_arr)
    if not (len(close_arr) == n and len(sig_arr) == n):
        raise ValueError("open_, close, and signal must have equal length")
    if initial <= 0:
        raise ValueError("initial must be positive")
    if fee < 0 or slippage < 0:
        raise ValueError("fee and slippage must be non-negative")
    if n > 0 and not np.all((sig_arr == 0) | (sig_arr == 1)):
        raise ValueError("signal must contain only 0 and 1")

    equity = np.empty(n, dtype=np.float64)
    trades: list[dict] = []
    if n == 0:
        return equity, trades

    cash = float(initial)
    qty = 0.0
    position = 0
    entry_cash = 0.0

    equity[0] = cash

    for t in range(1, n):
        target = int(sig_arr[t - 1])
        if target == 1 and position == 0:
            raw_price = float(open_arr[t])
            fill_price = raw_price * (1.0 + slippage)
            entry_cash = cash
            fee_usdt = entry_cash * fee
            qty = (entry_cash / fill_price) * (1.0 - fee)
            slippage_usdt = abs(fill_price - raw_price) * qty
            cash = 0.0
            position = 1
            trades.append(
                {
                    "side": "buy",
                    "index": t,
                    "price": raw_price,
                    "fill_price": fill_price,
                    "qty": qty,
                    "fee": fee_usdt,
                    "slippage_cost": slippage_usdt,
                    "reason": "signal",
                    "pnl": None,
                }
            )
        elif target == 0 and position == 1:
            raw_price = float(open_arr[t])
            fill_price = raw_price * (1.0 - slippage)
            sell_qty = qty
            gross = sell_qty * fill_price
            fee_usdt = gross * fee
            cash = gross * (1.0 - fee)
            slippage_usdt = abs(fill_price - raw_price) * sell_qty
            realized_pnl = cash - entry_cash
            qty = 0.0
            position = 0
            entry_cash = 0.0
            trades.append(
                {
                    "side": "sell",
                    "index": t,
                    "price": raw_price,
                    "fill_price": fill_price,
                    "qty": sell_qty,
                    "fee": fee_usdt,
                    "slippage_cost": slippage_usdt,
                    "reason": "signal",
                    "pnl": realized_pnl,
                }
            )

        equity[t] = cash + qty * float(close_arr[t])

    return equity, trades
