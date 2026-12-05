"""Performance and trade metrics computed from daily equity and trades."""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd


def _holding_exposure(
    n: int,
    trades: list[dict],
    n_symbols: int | None = None,
) -> float | None:
    """Compute time-averaged share of portfolio capital invested.

    Builds a per-symbol held-day mask and returns the sum of held days across
    all symbols divided by ``n * denom``, where ``denom`` is ``n_symbols`` if
    provided or the number of distinct symbols present in ``trades`` (1 for a
    single-coin call). Days before a coin's listing count as not invested, so
    for a multi-symbol portfolio this need not equal the mean of per-coin
    exposures on splits where a coin starts late.
    """
    if n_symbols is not None and n_symbols <= 0:
        raise ValueError("n_symbols must be positive")

    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for trade in trades:
        by_symbol[str(trade.get("symbol", ""))].append(trade)

    n_seen = len(by_symbol)
    if n_symbols is not None and n_symbols < n_seen:
        raise ValueError(
            f"n_symbols ({n_symbols}) cannot be less than symbols seen in trades ({n_seen})"
        )

    if n == 0:
        return None
    if not trades:
        return 0.0

    denom = n_symbols if n_symbols is not None else n_seen
    total_held_days = 0
    for sym_trades in by_symbol.values():
        held = np.zeros(n, dtype=bool)
        open_idx: int | None = None
        for trade in sym_trades:
            side = trade.get("side")
            idx = int(trade["index"])
            if side == "buy":
                open_idx = idx
            elif side == "sell" and open_idx is not None:
                start = max(0, min(open_idx, n))
                end = max(0, min(idx, n))
                if end > start:
                    held[start:end] = True
                open_idx = None
        if open_idx is not None:
            start = max(0, min(open_idx, n))
            if n > start:
                held[start:n] = True
        total_held_days += int(held.sum())

    return float(total_held_days / (n * denom))


def compute(
    equity: pd.Series,
    trades: list[dict],
    initial: float | None = None,
    n_symbols: int | None = None,
    periods_per_year: float = 365.0,
) -> dict[str, float | int | None]:
    """Compute summary metrics from an equity Series and trade fill list.

    Any ratio with a zero denominator or zero trades returns None.
    When ``n_symbols`` is given (e.g. for a multi-coin portfolio), ``exposure``
    is the time-averaged share of portfolio capital invested across all
    ``n_symbols`` accounts; bars before a coin's listing count as not invested,
    so it need not equal the mean of per-coin exposures on splits where a coin
    starts late.
    """
    ppy = float(periods_per_year)
    if not np.isfinite(ppy) or ppy <= 0.0:
        raise ValueError(f"periods_per_year must be positive and finite, got {periods_per_year!r}")
    bpd = ppy / 365.0

    n = len(equity)
    exposure = _holding_exposure(n, trades, n_symbols=n_symbols)
    if n == 0:
        return {
            "total_return": None,
            "cagr": None,
            "max_drawdown": None,
            "max_drawdown_duration_days": None,
            "sharpe": None,
            "sortino": None,
            "calmar": None,
            "num_trades": 0,
            "trades_per_year": None,
            "turnover_per_year": None,
            "win_rate": None,
            "avg_pnl": None,
            "exposure": exposure,
            "total_costs_pct": None,
        }

    eq = equity.astype("float64")
    start_val = float(initial) if initial is not None else float(eq.iloc[0])
    end_val = float(eq.iloc[-1])

    total_return = (end_val / start_val - 1.0) if start_val > 0.0 else None

    if isinstance(eq.index, pd.DatetimeIndex) and n >= 2:
        days = (eq.index[-1] - eq.index[0]).total_seconds() / 86400.0
    else:
        days = float(n - 1) / bpd
    years = days / 365.0

    if years > 0.0 and start_val > 0.0 and end_val > 0.0:
        cagr: float | None = float((end_val / start_val) ** (1.0 / years) - 1.0)
    else:
        cagr = None

    running_max = eq.cummax()
    with np.errstate(divide="ignore", invalid="ignore"):
        dd = np.where(running_max > 0.0, eq / running_max - 1.0, 0.0)
    max_drawdown = float(np.min(dd))

    max_dd_dur = 0
    cur_dd_dur = 0
    underwater = eq.to_numpy() < running_max.to_numpy()
    for is_under in underwater:
        if is_under:
            cur_dd_dur += 1
            if cur_dd_dur > max_dd_dur:
                max_dd_dur = cur_dd_dur
        else:
            cur_dd_dur = 0

    if bpd == 1.0:
        max_dd_dur_days: int | float = int(max_dd_dur)
    else:
        max_dd_dur_days = round(max_dd_dur / bpd, 2)

    bar_returns = eq.pct_change(fill_method=None).dropna()
    sharpe: float | None = None
    sortino: float | None = None
    if len(bar_returns) >= 2:
        r = bar_returns.to_numpy(dtype=np.float64)
        mean_r = float(np.mean(r))
        std_r = float(np.std(r, ddof=1))
        if std_r > 0.0 and np.isfinite(std_r):
            sharpe = float(np.sqrt(ppy) * mean_r / std_r)

        downside = np.minimum(r, 0.0)
        downside_dev = float(np.sqrt(np.mean(downside * downside)))
        if downside_dev > 0.0 and np.isfinite(downside_dev):
            sortino = float(np.sqrt(ppy) * mean_r / downside_dev)

    if cagr is not None and max_drawdown != 0.0:
        calmar: float | None = float(cagr / abs(max_drawdown))
    else:
        calmar = None

    round_trips = [t for t in trades if t.get("side") == "sell"]
    num_trades = len(round_trips)
    trades_per_year: float | None = float(num_trades / years) if years > 0.0 else None

    mean_eq = float(np.mean(eq.to_numpy(dtype=np.float64)))
    if years > 0.0 and np.isfinite(mean_eq) and mean_eq > 0.0:
        fill_notional = 0.0
        for t in trades:
            qty_val = t.get("qty")
            fp_val = t.get("fill_price")
            if qty_val is None or fp_val is None:
                continue
            try:
                q_f = float(qty_val)
                fp_f = float(fp_val)
            except (TypeError, ValueError):
                continue
            if np.isfinite(q_f) and np.isfinite(fp_f):
                fill_notional += q_f * fp_f
        turnover_per_year: float | None = float(fill_notional / mean_eq / years)
    else:
        turnover_per_year = None

    if num_trades > 0:
        pnls = [float(t["pnl"]) for t in round_trips]
        win_rate: float | None = float(sum(1 for p in pnls if p > 0.0) / num_trades)
        avg_pnl: float | None = float(sum(pnls) / num_trades)
    else:
        win_rate = None
        avg_pnl = None

    total_costs = sum(
        float(t.get("fee", 0.0)) + float(t.get("slippage_cost", 0.0)) for t in trades
    )
    total_costs_pct = float(total_costs / start_val) if start_val > 0.0 else None

    return {
        "total_return": total_return,
        "cagr": cagr,
        "max_drawdown": max_drawdown,
        "max_drawdown_duration_days": max_dd_dur_days,
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": calmar,
        "num_trades": num_trades,
        "trades_per_year": trades_per_year,
        "turnover_per_year": turnover_per_year,
        "win_rate": win_rate,
        "avg_pnl": avg_pnl,
        "exposure": exposure,
        "total_costs_pct": total_costs_pct,
    }
