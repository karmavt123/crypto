"""Fractional-weight single-asset execution engine (long-only, no leverage)."""

from __future__ import annotations

import math

import numpy as np


def run_weights(
    open_: np.ndarray,
    close: np.ndarray,
    weight: np.ndarray,
    fee: float,
    slippage: float,
    initial: float,
    band: float = 0.0,
) -> tuple[np.ndarray, list[dict], np.ndarray]:
    """Simulate fractional-weight execution on aligned arrays of equal length.

    ``weight[t]`` in ``[0, 1]`` is the target fraction of equity to hold from
    bar ``t + 1``, executed at ``open_[t + 1]``; ``weight[-1]`` is never
    executed. Full entries (from flat) and full exits (to flat) always execute
    regardless of ``band``. While invested, rebalances occur only when
    ``abs(target - current_weight) > band``.

    Returns ``(equity, trades, held_weight)`` where:
      - ``equity[t] = cash + qty * close[t]`` (``equity[0] = initial``)
      - ``trades`` lists every fill (``"buy"``, ``"sell"``, or ``"rebalance"``)
      - ``held_weight[t] = qty * close[t] / equity[t]`` (``0.0`` when flat)
    """
    open_arr = np.asarray(open_, dtype=np.float64)
    close_arr = np.asarray(close, dtype=np.float64)
    w_arr = np.asarray(weight, dtype=np.float64)

    if not (open_arr.ndim == close_arr.ndim == w_arr.ndim == 1):
        raise ValueError("open_, close, and weight must be 1D arrays")
    n = len(open_arr)
    if not (len(close_arr) == n and len(w_arr) == n):
        raise ValueError("open_, close, and weight must have equal length")

    if isinstance(initial, bool) or not math.isfinite(float(initial)) or float(initial) <= 0.0:
        raise ValueError("initial must be finite and positive")
    if isinstance(fee, bool) or not math.isfinite(float(fee)) or float(fee) < 0.0:
        raise ValueError("fee must be finite and non-negative")
    if isinstance(slippage, bool) or not math.isfinite(float(slippage)) or float(slippage) < 0.0:
        raise ValueError("slippage must be finite and non-negative")
    if (
        isinstance(band, bool)
        or not math.isfinite(float(band))
        or float(band) < 0.0
        or float(band) >= 1.0
    ):
        raise ValueError("band must be finite and in [0, 1)")

    if n > 0:
        if not np.all(np.isfinite(w_arr)):
            raise ValueError("weight must not contain NaN or Inf")
        if np.any((w_arr < 0.0) | (w_arr > 1.0)):
            raise ValueError("weight must be in [0, 1]")

    equity = np.empty(n, dtype=np.float64)
    held_weight = np.empty(n, dtype=np.float64)
    trades: list[dict] = []
    if n == 0:
        return equity, trades, held_weight

    fee_f = float(fee)
    slippage_f = float(slippage)
    band_f = float(band)

    cash = float(initial)
    qty = 0.0
    entry_equity = 0.0

    equity[0] = cash
    held_weight[0] = 0.0

    for t in range(1, n):
        p = float(open_arr[t])
        equity_open = cash + qty * p
        target = float(w_arr[t - 1])

        if equity_open > 0.0 and p > 0.0:
            cw = (qty * p / equity_open) if qty > 0.0 else 0.0

            if target == 0.0 and qty > 0.0:
                fill_price = p * (1.0 - slippage_f)
                sell_qty = qty
                gross = sell_qty * fill_price
                fee_usdt = gross * fee_f
                cash = cash + gross * (1.0 - fee_f)
                slippage_usdt = abs(fill_price - p) * sell_qty
                realized_pnl = cash - entry_equity
                qty = 0.0
                entry_equity = 0.0
                trades.append(
                    {
                        "side": "sell",
                        "index": t,
                        "price": p,
                        "fill_price": fill_price,
                        "qty": sell_qty,
                        "fee": fee_usdt,
                        "slippage_cost": slippage_usdt,
                        "reason": "signal",
                        "pnl": realized_pnl,
                    }
                )
            elif target > 0.0 and qty == 0.0:
                trade_val = min(cash, target * equity_open - qty * p)
                if trade_val > 0.0:
                    entry_equity = equity_open
                    fill_price = p * (1.0 + slippage_f)
                    fee_usdt = trade_val * fee_f
                    delta_qty = (trade_val / fill_price) * (1.0 - fee_f)
                    slippage_usdt = abs(fill_price - p) * delta_qty
                    qty += delta_qty
                    cash -= trade_val
                    trades.append(
                        {
                            "side": "buy",
                            "index": t,
                            "price": p,
                            "fill_price": fill_price,
                            "qty": delta_qty,
                            "fee": fee_usdt,
                            "slippage_cost": slippage_usdt,
                            "reason": "signal",
                            "pnl": None,
                        }
                    )
            elif (
                qty > 0.0
                and not (target == 1.0 and cash == 0.0)
                and abs(target - cw) > band_f
            ):
                if target > cw:
                    trade_val = min(cash, target * equity_open - qty * p)
                    if trade_val > 0.0:
                        fill_price = p * (1.0 + slippage_f)
                        fee_usdt = trade_val * fee_f
                        delta_qty = (trade_val / fill_price) * (1.0 - fee_f)
                        slippage_usdt = abs(fill_price - p) * delta_qty
                        qty += delta_qty
                        cash -= trade_val
                        trades.append(
                            {
                                "side": "rebalance",
                                "direction": "up",
                                "index": t,
                                "price": p,
                                "fill_price": fill_price,
                                "qty": delta_qty,
                                "fee": fee_usdt,
                                "slippage_cost": slippage_usdt,
                                "reason": "rebalance",
                                "pnl": None,
                            }
                        )
                else:
                    sell_qty = (qty * p - target * equity_open) / p
                    sell_qty = max(0.0, min(qty, sell_qty))
                    if sell_qty > 0.0:
                        fill_price = p * (1.0 - slippage_f)
                        gross = sell_qty * fill_price
                        fee_usdt = gross * fee_f
                        cash += gross * (1.0 - fee_f)
                        slippage_usdt = abs(fill_price - p) * sell_qty
                        qty -= sell_qty
                        if qty < 0.0:
                            qty = 0.0
                        trades.append(
                            {
                                "side": "rebalance",
                                "direction": "down",
                                "index": t,
                                "price": p,
                                "fill_price": fill_price,
                                "qty": sell_qty,
                                "fee": fee_usdt,
                                "slippage_cost": slippage_usdt,
                                "reason": "rebalance",
                                "pnl": None,
                            }
                        )

        c_t = float(close_arr[t])
        eq_t = cash + qty * c_t
        equity[t] = eq_t
        held_weight[t] = (qty * c_t / eq_t) if (qty > 0.0 and eq_t > 0.0) else 0.0

    return equity, trades, held_weight
