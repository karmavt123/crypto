"""Kill-switch state machine and replay helper (SPEC 19.3, PROJECT.md section 5, SPEC 22).

Independent of any strategy: the switch only sees (timestamp, equity) and reports what it forbids.

Tiers implemented here:
  - tier 1  ``warn``: drawdown from the equity peak exceeds ``warn_dd``. Alarm only, never acts.
  - tier 1b ``stop_new``: drawdown exceeds ``stop_new_dd``. Forbids new positions. LATCHED.
  - tier 2  ``day_halt``: loss within the current UTC day exceeds ``daily_loss_limit``.
            Forbids new positions until the end of that UTC day (existing positions may still exit);
            with ``flatten_on_day_halt`` it also requires a full exit until the end of that day.
  - tier 3  ``hard_stop``: equity falls below ``floor_equity``. Forbids new positions and requires
            a full exit. LATCHED.
  - tier 4  ``fault``: reported by the caller (stale data, API errors, position mismatch).
            Forbids new positions. LATCHED. Optionally requires a full exit.

Latched states never clear on their own. Two manual actions exist (SPEC 22.3 item 7):
  - ``clear_fault``: clears only the tier-4 fault (laptop off for long, network down). Keeps the equity
    peak and every other latch. Use it when the cause was technical, not a loss.
  - ``rearm``: clears every latch and restarts the peak at the given equity. Use it only after the owner has
    reviewed why tier 1b or tier 3 fired (keeping the old peak would make tier 1b fire again at once).
Thresholds are strict (``>`` / ``<``): a value exactly on the threshold does not trigger.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class KillSwitchConfig:
    warn_dd: float  # positive fraction, e.g. 0.2795 means a drawdown of 27.95%
    stop_new_dd: float
    daily_loss_limit: float  # positive fraction of the equity at the start of the UTC day
    floor_equity: float | None = None  # absolute equity floor; None disables tier 3
    flatten_on_fault: bool = False
    flatten_on_day_halt: bool = False  # tier 2 also sells everything until the end of the UTC day

    def __post_init__(self) -> None:
        for name in ("warn_dd", "stop_new_dd", "daily_loss_limit"):
            val = getattr(self, name)
            if not (isinstance(val, (int, float)) and np.isfinite(val) and 0.0 < val < 1.0):
                raise ValueError(f"{name} must be a finite number in (0, 1), got {val!r}")
        if self.warn_dd > self.stop_new_dd:
            raise ValueError("warn_dd must not exceed stop_new_dd")
        if self.floor_equity is not None and not (np.isfinite(self.floor_equity) and self.floor_equity > 0.0):
            raise ValueError("floor_equity must be a positive finite number or None")


@dataclass
class Status:
    ts: Any
    equity: float
    drawdown: float
    daily_loss: float
    warn: bool
    stop_new: bool
    day_halt: bool
    hard_stop: bool
    fault: str | None
    events: list[str] = field(default_factory=list)  # tiers that became active on this step

    @property
    def allow_new_positions(self) -> bool:
        return not (self.stop_new or self.day_halt or self.hard_stop or self.fault)


class KillSwitch:
    def __init__(self, cfg: KillSwitchConfig, initial_equity: float) -> None:
        if not (np.isfinite(initial_equity) and initial_equity > 0.0):
            raise ValueError("initial_equity must be a positive finite number")
        self.cfg = cfg
        self.peak = float(initial_equity)
        self.day: Any = None
        self.day_start_equity = float(initial_equity)
        self.last_equity = float(initial_equity)
        self.warn = False
        self.stop_new = False
        self.day_halt = False
        self.hard_stop = False
        self.fault: str | None = None

    # ------------------------------------------------------------------ state
    def must_flatten(self) -> bool:
        return bool(
            self.hard_stop
            or (self.fault is not None and self.cfg.flatten_on_fault)
            or (self.day_halt and self.cfg.flatten_on_day_halt)
        )

    def step(self, ts: Any, equity: float) -> Status:
        """Feed the equity marked at the close of the bar stamped ``ts``."""
        eq = float(equity)
        events: list[str] = []
        day = pd.Timestamp(ts).floor("D")
        if self.day is None or day != self.day:
            self.day = day
            self.day_start_equity = self.last_equity
            self.day_halt = False
        self.last_equity = eq
        if eq > self.peak:
            self.peak = eq
        dd = 1.0 - eq / self.peak
        loss = 1.0 - eq / self.day_start_equity

        warn_now = dd > self.cfg.warn_dd
        if warn_now and not self.warn:
            events.append("warn")
        self.warn = warn_now
        if dd > self.cfg.stop_new_dd and not self.stop_new:
            self.stop_new = True
            events.append("stop_new")
        if loss > self.cfg.daily_loss_limit and not self.day_halt:
            self.day_halt = True
            events.append("day_halt")
        floor = self.cfg.floor_equity
        if floor is not None and eq < floor and not self.hard_stop:
            self.hard_stop = True
            events.append("hard_stop")
        return Status(ts, eq, dd, loss, self.warn, self.stop_new, self.day_halt, self.hard_stop, self.fault, events)

    def report_fault(self, reason: str) -> None:
        if not reason:
            raise ValueError("fault reason must be non-empty")
        if self.fault is None:
            self.fault = reason

    def clear_fault(self, equity: float) -> bool:
        """Manual clear of a tier-4 fault only. Returns False (and changes nothing) when there is no fault.

        Keeps the equity peak and the tier 1b, tier 2 and tier 3 states. The day baseline is moved to ``equity``
        so that downtime is not measured as a one-day loss; drawdown from the peak and the absolute floor still
        see every loss, because they do not depend on the day baseline.
        """
        if not (np.isfinite(equity) and equity > 0.0):
            raise ValueError("equity must be a positive finite number")
        if self.fault is None:
            return False
        self.fault = None
        self.last_equity = float(equity)
        self.day_start_equity = float(equity)
        return True

    def rearm(self, equity: float) -> None:
        """Manual re-enable by the owner: clears every latch and restarts the peak at ``equity``."""
        self.peak = float(equity)
        self.warn = self.stop_new = self.day_halt = self.hard_stop = False
        self.fault = None
        self.last_equity = float(equity)
        self.day_start_equity = float(equity)

    # ----------------------------------------------------------- persistence
    def to_dict(self) -> dict[str, Any]:
        return {
            "cfg": asdict(self.cfg),
            "peak": self.peak,
            "day": None if self.day is None else pd.Timestamp(self.day).isoformat(),
            "day_start_equity": self.day_start_equity,
            "last_equity": self.last_equity,
            "warn": self.warn,
            "stop_new": self.stop_new,
            "day_halt": self.day_halt,
            "hard_stop": self.hard_stop,
            "fault": self.fault,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "KillSwitch":
        ks = cls(KillSwitchConfig(**d["cfg"]), float(d["last_equity"]))
        ks.peak = float(d["peak"])
        ks.day = None if d["day"] is None else pd.Timestamp(d["day"])
        ks.day_start_equity = float(d["day_start_equity"])
        ks.last_equity = float(d["last_equity"])
        ks.warn, ks.stop_new = bool(d["warn"]), bool(d["stop_new"])
        ks.day_halt, ks.hard_stop = bool(d["day_halt"]), bool(d["hard_stop"])
        ks.fault = d["fault"]
        return ks


# ---------------------------------------------------------------------------
# Offline helpers (backtest replay)
# ---------------------------------------------------------------------------
def run_series(
    cfg: KillSwitchConfig,
    initial_equity: float,
    index: pd.DatetimeIndex,
    equity: np.ndarray,
) -> dict[str, Any]:
    """Run the switch over an equity path. ``block[t]``/``flat[t]`` are decided after the close of bar t."""
    n = len(equity)
    if len(index) != n:
        raise ValueError("index and equity must have the same length")
    ks = KillSwitch(cfg, initial_equity)
    block = np.zeros(n, dtype=bool)
    flat = np.zeros(n, dtype=bool)
    events: list[tuple[Any, str]] = []
    for i in range(n):
        st = ks.step(index[i], float(equity[i]))
        block[i] = not st.allow_new_positions
        flat[i] = ks.must_flatten()
        for e in st.events:
            events.append((index[i], e))
    return {"block": block, "flat": flat, "events": events}


def apply_gate(weight: np.ndarray, block: np.ndarray, flat: np.ndarray) -> np.ndarray:
    """Gate a target-weight path: ``flat`` forces 0; ``block`` forbids raising the previously held weight."""
    w = np.nan_to_num(np.asarray(weight, dtype=np.float64), nan=0.0)
    out = np.empty_like(w)
    prev = 0.0
    for t in range(len(w)):
        if flat[t]:
            v = 0.0
        elif block[t]:
            v = min(w[t], prev)
        else:
            v = w[t]
        out[t] = v
        prev = v
    return out


def replay_with_switch(
    cfg: KillSwitchConfig,
    initial_equity: float,
    index: pd.DatetimeIndex,
    weights: dict[str, np.ndarray],
    run_equity: Callable[[dict[str, np.ndarray]], np.ndarray],
    max_iter: int = 80,
) -> dict[str, Any]:
    """Exact causal replay of a strategy under the switch.

    ``run_equity`` maps gated weights (decision at the close of bar t, filled at the next open) to the
    portfolio equity path. The mask at bar t depends only on equity up to the close of t, which depends
    only on weights decided before t, so iterating "run, recompute masks" reaches a unique fixed point
    in at most one iteration per newly triggered event.
    """
    n = len(index)
    block = np.zeros(n, dtype=bool)
    flat = np.zeros(n, dtype=bool)
    for it in range(1, max_iter + 1):
        gated = {s: apply_gate(w, block, flat) for s, w in weights.items()}
        eq = run_equity(gated)
        res = run_series(cfg, initial_equity, index, eq)
        if np.array_equal(res["block"], block) and np.array_equal(res["flat"], flat):
            return {"equity": eq, "weights": gated, "events": res["events"], "block": block, "flat": flat, "iterations": it}
        block, flat = res["block"], res["flat"]
    raise RuntimeError(f"kill-switch replay did not converge in {max_iter} iterations")
