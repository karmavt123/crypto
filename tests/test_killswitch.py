"""Offline tests for the kill-switch state machine and replay (SPEC 19.3, SPEC 22)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from crypto_bt import engine_frac
from crypto_bt.killswitch import (
    KillSwitch,
    KillSwitchConfig,
    apply_gate,
    replay_with_switch,
    run_series,
)

CFG = KillSwitchConfig(warn_dd=0.10, stop_new_dd=0.20, daily_loss_limit=0.05, floor_equity=700.0)


def _hours(n: int, start: str = "2024-01-01T00:00:00Z") -> pd.DatetimeIndex:
    return pd.date_range(start, periods=n, freq="1h", tz="UTC")


def test_config_validation() -> None:
    with pytest.raises(ValueError):
        KillSwitchConfig(warn_dd=0.3, stop_new_dd=0.2, daily_loss_limit=0.05)
    with pytest.raises(ValueError):
        KillSwitchConfig(warn_dd=0.1, stop_new_dd=0.2, daily_loss_limit=0.0)
    with pytest.raises(ValueError):
        KillSwitchConfig(warn_dd=0.1, stop_new_dd=0.2, daily_loss_limit=0.05, floor_equity=-1.0)


def test_no_trigger_on_calm_path_and_strict_thresholds() -> None:
    ks = KillSwitch(CFG, 1000.0)
    idx = _hours(5)
    for ts, eq in zip(idx, [1000.0, 1005.0, 1002.0, 1010.0, 1010.0]):
        st = ks.step(ts, eq)
        assert st.allow_new_positions and not st.events
    # exactly on the warn threshold (10% below the 1010 peak) does not trigger; just past it does
    assert not ks.step(idx[-1] + pd.Timedelta("1h"), 1010.0 * 0.90).warn
    assert ks.step(idx[-1] + pd.Timedelta("2h"), 1010.0 * 0.90 - 0.01).warn


def test_warn_is_alarm_only_and_clears_on_recovery() -> None:
    # a loose daily limit so the 12% drop is only a drawdown event, not also a daily-loss event
    ks = KillSwitch(KillSwitchConfig(0.10, 0.20, 0.50, floor_equity=700.0), 1000.0)
    idx = _hours(4)
    ks.step(idx[0], 1000.0)
    st = ks.step(idx[1], 880.0)  # 12% drawdown
    assert st.warn and st.events == ["warn"] and st.allow_new_positions
    st = ks.step(idx[2], 990.0)
    assert not st.warn and st.allow_new_positions


def test_stop_new_is_latched_until_manual_rearm() -> None:
    ks = KillSwitch(CFG, 1000.0)
    idx = _hours(40, "2024-01-01T00:00:00Z")
    ks.step(idx[0], 1000.0)
    st = ks.step(idx[1], 790.0)  # 21% drawdown
    assert st.stop_new and "stop_new" in st.events and not st.allow_new_positions
    st = ks.step(idx[30], 1200.0)  # full recovery and a new peak
    assert st.stop_new and not st.allow_new_positions  # still latched
    ks.rearm(1200.0)
    st = ks.step(idx[31], 1200.0)
    assert st.allow_new_positions and not st.stop_new and not st.hard_stop


def test_daily_halt_resets_next_utc_day() -> None:
    ks = KillSwitch(CFG, 1000.0)
    ks.step(pd.Timestamp("2024-01-01T21:00Z"), 1000.0)
    ks.step(pd.Timestamp("2024-01-01T23:00Z"), 1000.0)
    st = ks.step(pd.Timestamp("2024-01-02T01:00Z"), 940.0)  # 6% below the end of the previous day
    assert st.day_halt and "day_halt" in st.events and not st.allow_new_positions
    st = ks.step(pd.Timestamp("2024-01-02T22:00Z"), 940.0)
    assert st.day_halt
    st = ks.step(pd.Timestamp("2024-01-03T00:00Z"), 940.0)  # new day, loss measured from 940
    assert not st.day_halt and st.allow_new_positions


def test_hard_stop_latched_and_requires_flatten() -> None:
    ks = KillSwitch(CFG, 1000.0)
    idx = _hours(5)
    ks.step(idx[0], 1000.0)
    st = ks.step(idx[1], 699.0)
    assert st.hard_stop and "hard_stop" in st.events and ks.must_flatten()
    st = ks.step(idx[2], 2000.0)
    assert st.hard_stop and ks.must_flatten()
    ks.rearm(2000.0)
    assert not ks.must_flatten()


def test_fault_blocks_and_optionally_flattens() -> None:
    ks = KillSwitch(CFG, 1000.0)
    ks.report_fault("stale price data")
    st = ks.step(pd.Timestamp("2024-01-01T00:00Z"), 1000.0)
    assert st.fault == "stale price data" and not st.allow_new_positions and not ks.must_flatten()
    ks2 = KillSwitch(KillSwitchConfig(0.1, 0.2, 0.05, flatten_on_fault=True), 1000.0)
    ks2.report_fault("position mismatch")
    assert ks2.must_flatten()
    with pytest.raises(ValueError):
        ks2.report_fault("")


def test_state_roundtrip_continues_identically() -> None:
    idx = _hours(60)
    rng = np.random.default_rng(3)
    eq = 1000.0 * np.exp(np.cumsum(rng.normal(0.0, 0.02, size=60)))
    full = KillSwitch(CFG, 1000.0)
    ref = [full.step(idx[i], eq[i]) for i in range(60)]
    part = KillSwitch(CFG, 1000.0)
    for i in range(30):
        part.step(idx[i], eq[i])
    restored = KillSwitch.from_dict(part.to_dict())
    for i in range(30, 60):
        st = restored.step(idx[i], eq[i])
        assert (st.warn, st.stop_new, st.day_halt, st.hard_stop, st.drawdown) == (
            ref[i].warn,
            ref[i].stop_new,
            ref[i].day_halt,
            ref[i].hard_stop,
            ref[i].drawdown,
        )


def test_run_series_is_causal() -> None:
    n = 400
    idx = _hours(n)
    rng = np.random.default_rng(11)
    eq = 1000.0 * np.exp(np.cumsum(rng.normal(-0.0005, 0.02, size=n)))
    full = run_series(CFG, 1000.0, idx, eq)
    for cut in (50, 137, 399):
        part = run_series(CFG, 1000.0, idx[:cut], eq[:cut])
        assert np.array_equal(part["block"], full["block"][:cut])
        assert np.array_equal(part["flat"], full["flat"][:cut])


def test_apply_gate_semantics() -> None:
    w = np.array([0, 1, 1, 0, 1, 1, 1, 0], dtype=float)
    none = np.zeros(8, dtype=bool)
    assert np.array_equal(apply_gate(w, none, none), w)
    block = np.array([0, 0, 1, 1, 1, 1, 0, 0], dtype=bool)
    # blocked from t=2: the held position (w=1 at t=1) may continue, exit at t=3 is allowed,
    # re-entry at t=4,5 is forbidden, the block lifts at t=6
    assert np.array_equal(apply_gate(w, block, none), np.array([0, 1, 1, 0, 0, 0, 1, 0], dtype=float))
    flat = np.array([0, 0, 0, 0, 1, 1, 1, 1], dtype=bool)
    assert np.array_equal(apply_gate(w, none, flat), np.array([0, 1, 1, 0, 0, 0, 0, 0], dtype=float))
    assert np.array_equal(apply_gate(np.array([np.nan, 1.0]), np.zeros(2, bool), np.zeros(2, bool)), [0.0, 1.0])


def _price_path(n: int, shocks: dict[int, float], seed: int = 5) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    ret = rng.normal(0.0001, 0.004, size=n)
    for i, r in shocks.items():
        ret[i] = r
    close = 100.0 * np.exp(np.cumsum(ret))
    open_ = np.empty(n)
    open_[0] = 100.0
    open_[1:] = close[:-1]
    return open_, close


def _runner(open_: np.ndarray, close: np.ndarray, fee: float = 0.001, slip: float = 0.0005):
    def run(weights: dict[str, np.ndarray]) -> np.ndarray:
        eq, _, _ = engine_frac.run_weights(open_, close, weights["X"], fee=fee, slippage=slip, initial=1000.0)
        return eq

    return run


def test_replay_without_trigger_equals_plain_engine() -> None:
    n = 600
    open_, close = _price_path(n, {})
    w = np.ones(n)
    cfg = KillSwitchConfig(0.40, 0.60, 0.50, floor_equity=100.0)
    run = _runner(open_, close)
    res = replay_with_switch(cfg, 1000.0, _hours(n), {"X": w}, run)
    assert res["events"] == [] and res["iterations"] == 1
    np.testing.assert_array_equal(res["equity"], run({"X": w}))


def test_replay_hard_stop_exits_next_open_and_stays_flat() -> None:
    n = 600
    open_, close = _price_path(n, {200: -0.45})  # one-bar crash of about 36%
    w = np.ones(n)
    cfg = KillSwitchConfig(warn_dd=0.10, stop_new_dd=0.20, daily_loss_limit=0.90, floor_equity=700.0)
    res = replay_with_switch(cfg, 1000.0, _hours(n), {"X": w}, _runner(open_, close))
    kinds = [k for _, k in res["events"]]
    assert "hard_stop" in kinds
    t_hard = next(i for i, (ts, k) in enumerate(res["events"]) if k == "hard_stop")
    ts_hard = res["events"][t_hard][0]
    i_hard = list(_hours(n)).index(ts_hard)
    assert i_hard == 200
    gated = res["weights"]["X"]
    assert np.all(gated[i_hard:] == 0.0)
    # the exit fills at the next open (bar 201), so equity is flat from bar 202 on
    eq = res["equity"]
    assert np.allclose(eq[202:], eq[202])
    # the crash bar itself is not avoided (the switch cannot see it coming)
    assert eq[200] < 0.70 * 1000.0 + 1.0


def test_replay_stop_new_blocks_reentry() -> None:
    n = 800
    open_, close = _price_path(n, {100: -0.30})
    w = np.ones(n)
    w[300:340] = 0.0  # the strategy exits at 300 and wants back in at 340
    cfg = KillSwitchConfig(warn_dd=0.10, stop_new_dd=0.20, daily_loss_limit=0.90, floor_equity=None)
    res = replay_with_switch(cfg, 1000.0, _hours(n), {"X": w}, _runner(open_, close))
    gated = res["weights"]["X"]
    assert any(k == "stop_new" for _, k in res["events"])
    assert gated[100] == 1.0 and gated[299] == 1.0  # existing position is kept
    assert np.all(gated[300:] == 0.0)  # never re-enters after the exit


def test_flatten_on_day_halt_only_during_the_halted_day() -> None:
    cfg = KillSwitchConfig(0.40, 0.60, 0.05, flatten_on_day_halt=True)
    ks = KillSwitch(cfg, 1000.0)
    ks.step(pd.Timestamp("2024-01-01T22:00Z"), 1000.0)
    ks.step(pd.Timestamp("2024-01-01T23:00Z"), 1000.0)
    ks.step(pd.Timestamp("2024-01-02T01:00Z"), 940.0)
    assert ks.day_halt and ks.must_flatten()
    ks.step(pd.Timestamp("2024-01-03T00:00Z"), 940.0)
    assert not ks.day_halt and not ks.must_flatten()


def test_replay_day_halt_flatten_exits_and_reenters_next_day() -> None:
    n = 200
    open_, close = _price_path(n, {60: -0.12})  # one hourly shock inside day 3 (bars 48..71)
    w = np.ones(n)
    cfg = KillSwitchConfig(0.40, 0.60, 0.05, flatten_on_day_halt=True)
    res = replay_with_switch(cfg, 1000.0, _hours(n), {"X": w}, _runner(open_, close))
    gated = res["weights"]["X"]
    assert any(k == "day_halt" for _, k in res["events"])
    assert np.all(gated[60:72] == 0.0)  # flat until the end of that UTC day (bar 71)
    assert np.all(gated[72:] == 1.0)  # strategy still long: back in from the next day


def test_clear_fault_clears_only_the_fault_and_keeps_peak_and_latches() -> None:
    ks = KillSwitch(CFG, 1000.0)
    ks.step(pd.Timestamp("2024-01-01T00:00Z"), 1000.0)
    ks.step(pd.Timestamp("2024-01-01T01:00Z"), 1100.0)  # peak 1100
    assert ks.clear_fault(1100.0) is False  # nothing to clear, nothing changes
    ks.report_fault("stale price data")
    st = ks.step(pd.Timestamp("2024-01-01T02:00Z"), 980.0)  # 10.9% below the peak: warn, no stop_new
    assert st.fault and st.warn and not st.stop_new
    assert ks.clear_fault(980.0) is True
    assert ks.fault is None and ks.peak == 1100.0 and ks.warn  # peak and warn state kept
    st2 = ks.step(pd.Timestamp("2024-01-01T03:00Z"), 980.0)
    assert st2.allow_new_positions and st2.warn and not st2.events
    with pytest.raises(ValueError):
        ks.clear_fault(0.0)


def test_clear_fault_does_not_lift_tier_1b_or_tier_3_latches() -> None:
    ks = KillSwitch(CFG, 1000.0)
    ks.step(pd.Timestamp("2024-01-01T00:00Z"), 1000.0)
    st = ks.step(pd.Timestamp("2024-01-01T01:00Z"), 690.0)  # 31% below the peak and below the 700 floor
    assert st.stop_new and st.hard_stop
    ks.report_fault("api key rejected")
    assert ks.clear_fault(690.0) is True
    st2 = ks.step(pd.Timestamp("2024-01-01T02:00Z"), 690.0)
    assert st2.stop_new and st2.hard_stop and not st2.allow_new_positions and ks.must_flatten()
    # rearm is the only way out, and it restarts the peak
    ks.rearm(690.0)
    st3 = ks.step(pd.Timestamp("2024-01-01T03:00Z"), 690.0)
    assert st3.stop_new is False and st3.hard_stop is True  # still below the absolute floor of 700
    ks.rearm(800.0)
    st4 = ks.step(pd.Timestamp("2024-01-01T04:00Z"), 800.0)
    assert st4.allow_new_positions and ks.peak == 800.0


def test_clear_fault_rebases_the_day_so_downtime_is_not_a_one_day_loss() -> None:
    ks = KillSwitch(CFG, 1000.0)
    ks.step(pd.Timestamp("2024-01-01T00:00Z"), 1000.0)
    ks.report_fault("stale for more than 24 hours")
    # three days later the market fell 8% (below the 10% warn line, above the 5% daily limit)
    ks.clear_fault(920.0)
    st = ks.step(pd.Timestamp("2024-01-04T00:00Z"), 920.0)
    assert not st.day_halt and st.daily_loss == pytest.approx(0.0)
    assert st.drawdown == pytest.approx(0.08)  # the loss is still visible to the drawdown tiers
