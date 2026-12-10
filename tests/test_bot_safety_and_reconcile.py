"""Tests for baselines, reconciliation, skip timers, Testnet reset, hard limits, kill switch, and rate/auth faults."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import forward
from crypto_bt.bot.config import BotConfig, LimitsConfig, SafetyConfig
from crypto_bt.bot.exchange import (
    AssetBalance,
    AuthError,
    NetworkError,
    RateLimitError,
    TimestampError,
)
from crypto_bt.bot.fake_exchange import FakeExchange
from crypto_bt.bot.ledger import OrderSizing
from crypto_bt.bot.notify import ListNotifier
from crypto_bt.bot.runner import (
    InsufficientBalanceError,
    cmd_clear_fault,
    cmd_init,
    cmd_rearm,
    cmd_reset_books,
    run_round,
)
from crypto_bt.bot.store import load_state, save_state
from crypto_bt.killswitch import KillSwitchConfig


class FakeClock:
    def __init__(self, dt: datetime) -> None:
        self.current = dt

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


def _write_test_registry(path: Path, symbols: list[str]) -> Path:
    reg = {
        "registry_version": 1,
        "label": "test",
        "n_registered": 1,
        "market": {"symbols": symbols, "interval": "1h"},
        "costs": {"fee_per_side": 0.001, "slippage_per_side": 0.0005},
        "capital": {"initial_usdt": 1000},
        "forward_days_required": 92,
        "max_gap_bars": 6,
        "entries": [
            {"id": "bh", "strategy": "buy_hold", "params": {}},
            {
                "id": "donchian_v21",
                "strategy": "donchian",
                "params": {"n_entry": 10, "n_exit": 5, "band": 0.0},
            },
        ],
    }
    path.write_text(yaml.safe_dump(reg, sort_keys=False), encoding="utf-8")
    return path


def _write_candles(
    fwd_dir: Path,
    symbols: list[str],
    last_bar_open: datetime,
    targets: dict[str, int],
    *,
    base_price: float = 100.0,
    last_filled: bool = False,
    n_bars: int = 25,
) -> dict[str, Decimal]:
    start = last_bar_open - timedelta(hours=n_bars - 1)
    idx = pd.date_range(start, periods=n_bars, freq="1h", tz="UTC", name="open_time")
    out: dict[str, Decimal] = {}
    for sym in symbols:
        closes = np.full(n_bars, base_price, dtype=np.float64)
        opens = np.full(n_bars, base_price, dtype=np.float64)
        highs = np.full(n_bars, base_price, dtype=np.float64)
        lows = np.full(n_bars, base_price, dtype=np.float64)
        if targets[sym] == 1:
            closes[-1] = base_price * 1.05
            highs[-1] = base_price * 1.06
            lows[-1] = base_price * 0.99
        filled = np.zeros(n_bars, dtype=np.bool_)
        if last_filled:
            filled[-1] = True
        df = pd.DataFrame(
            {
                "open": opens,
                "high": highs,
                "low": lows,
                "close": closes,
                "volume": np.full(n_bars, 50.0, dtype=np.float64),
                "quote_volume": closes * 50.0,
                "trades": np.full(n_bars, 20, dtype=np.int64),
                "filled": filled,
            },
            index=idx,
        )
        p = forward._candle_path(fwd_dir, sym, "1h")
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(p)
        out[sym] = Decimal(str(closes[-1]))
    return out


def _make_cfg(
    tmp_path: Path,
    symbols: list[str],
    *,
    mode: str = "testnet",
    budget: Decimal = Decimal("1000"),
    ks_cfg: KillSwitchConfig | None = None,
    limits: LimitsConfig | None = None,
    safety: SafetyConfig | None = None,
) -> BotConfig:
    tmp_path.mkdir(parents=True, exist_ok=True)
    reg_path = _write_test_registry(tmp_path / "reg.yaml", symbols)
    return BotConfig(
        mode=mode,
        base_url="https://testnet.binance.vision" if mode == "testnet" else "https://api.binance.com",
        registry_path=reg_path,
        forward_dir=tmp_path / "fwd",
        strategy_entry="donchian_v21",
        symbols=tuple(symbols),
        state_path=tmp_path / "state.json",
        journal_path=tmp_path / "journal.jsonl",
        lock_path=tmp_path / "bot.lock",
        budget_usdt_per_coin=budget,
        kill_switch=ks_cfg
        or KillSwitchConfig(
            warn_dd=0.2795,
            stop_new_dd=0.4678,
            daily_loss_limit=0.0838,
            floor_equity=float(budget * len(symbols) * Decimal("0.6")),
        ),
        limits=limits or LimitsConfig(),
        safety=safety or SafetyConfig(),
    )


def _read_journal(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# 1. Initial baselines & FREE USDT check
# ---------------------------------------------------------------------------
def test_initial_baselines_ignore_preexisting_assets_and_check_free_usdt(tmp_path: Path) -> None:
    symbols = ["BTCUSDT", "ETHUSDT"]
    cfg = _make_cfg(tmp_path, symbols, budget=Decimal("1000"))  # needs 2000 free USDT
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1, "ETHUSDT": 0})

    # Total USDT is 2500, but only 1500 is FREE (1000 locked) -> init MUST fail!
    ex_low = FakeExchange(
        prices=px,
        balances={"USDT": AssetBalance(Decimal("1500"), Decimal("1000")), "BTC": Decimal("1")},
        clock_fn=clock,
    )
    with pytest.raises(InsufficientBalanceError):
        cmd_init(cfg, ex_low, now_fn=clock)
    assert not cfg.state_path.exists()

    # Pre-existing 1 BTC + 3500 free USDT (1500 above total budget 2000) -> init & reconcile pass!
    ex = FakeExchange(
        prices=px,
        balances={"USDT": Decimal("3500"), "BTC": Decimal("1")},
        clock_fn=clock,
    )
    ex.set_all_klines_for_bar(bar0, px)
    init_res = cmd_init(cfg, ex, now_fn=clock)
    assert init_res["baselines"]["USDT"] == "1500"
    assert init_res["baselines"]["BTC"] == "1"

    # Second init refused
    with pytest.raises(FileExistsError):
        cmd_init(cfg, ex, now_fn=clock)

    res = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res["status"] == "ok" and res["fault"] is None
    assert len(ex.order_history) == 1  # bought BTCUSDT only


# ---------------------------------------------------------------------------
# 2. Reconcile mismatch (balance drift + unexpected open order) aborts BEFORE kill switch
# ---------------------------------------------------------------------------
def test_reconcile_mismatch_and_unexpected_open_order_abort_before_killswitch(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    # Inject balance drift -> reconcile fails BEFORE kill-switch step (last_stepped_bar stays None)
    ex.apply_balance_drift("USDT", Decimal("-50"))
    notif = ListNotifier()
    res = run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert res["status"] == "fault" and res["reason"] == "reconcile_mismatch"
    assert len(ex.order_history) == 0
    st = load_state(cfg.state_path)
    assert st["kill_switch"]["fault"] is not None
    assert st["last_stepped_bar_utc"] is None  # kill switch did NOT step on bogus books!
    assert any("fault" in m.lower() for _, m in notif.messages)

    # Now test unexpected open order on our symbol
    cfg2 = _make_cfg(tmp_path / "oo", symbols)
    _write_candles(cfg2.forward_dir, symbols, bar0, {"BTCUSDT": 1})
    ex2 = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex2.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg2, ex2, now_fn=clock)
    ex2.add_open_order("BTCUSDT", "manual-limit-order-1")
    res2 = run_round(cfg2, ex2, notifier=ListNotifier(), now_fn=clock)
    assert res2["status"] == "fault" and res2["reason"] == "reconcile_mismatch"
    assert len(res2["unexpected_open_orders"]) == 1
    assert len(ex2.order_history) == 0


# ---------------------------------------------------------------------------
# 3. Skip timer (stale, filled, clock skew, -1021, price dev) -> 24h fault; testnet dev only logged
# ---------------------------------------------------------------------------
def test_skip_timer_non_latched_then_faults_after_24h_and_clears_on_success(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 0})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    # 1) Clock skew > 5s -> skip, NOT latched
    ex.server_time_offset_ms = 10_000
    r_skew = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_skew["status"] == "skipped" and not r_skew["faulted"]
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is None
    ex.server_time_offset_ms = 0

    # 2) -1021 timestamp error -> skip, counts toward same skip timer
    clock.advance(hours=2)
    ex.queue_fault("balances", TimestampError("outside recvWindow"))
    r_ts = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_ts["status"] == "skipped" and "1021" in r_ts["reason"]
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is None

    # 3) Forward last bar has filled=True -> skip, NOT latched
    clock.advance(hours=2)
    b_fill = clock().replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    _write_candles(cfg.forward_dir, symbols, b_fill, {"BTCUSDT": 0}, last_filled=True)
    ex.set_all_klines_for_bar(b_fill, px)
    r_fill = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_fill["status"] == "skipped" and "filled" in r_fill["reason"]
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is None

    # 4) Trading ticker deviates > 10% from trading close -> skip, NOT latched
    clock.advance(hours=2)
    b_dev = clock().replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    _write_candles(cfg.forward_dir, symbols, b_dev, {"BTCUSDT": 0})
    ex.set_all_klines_for_bar(b_dev, {"BTCUSDT": Decimal("100")})
    ex.prices["BTCUSDT"] = Decimal("120")  # 20% deviation from trading close 100
    r_dev = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_dev["status"] == "skipped" and "price_deviation" in r_dev["reason"]
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is None

    # 5) Stale forward candles after > 24h continuous skipping -> LATCHED FAULT!
    for _ in range(18):  # machine stays on: hourly skipped rounds, 2+2+2+18 = 24h is not yet > 24h
        clock.advance(hours=1)
        assert run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)["faulted"] is False
    clock.advance(hours=1)  # total elapsed since first_skip = 25h > 24h
    notif = ListNotifier()
    r_stale = run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert r_stale["status"] == "skipped" and r_stale["faulted"] is True
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is not None
    assert any("skipped_too_long" in m for _, m in notif.messages)

    # Clear fault, restore fresh data, and verify successful round clears first_skip_utc.
    ex.prices["BTCUSDT"] = Decimal("100")
    cmd_clear_fault(cfg, ex, now_fn=clock)
    b_ok = clock().replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    _write_candles(cfg.forward_dir, symbols, b_ok, {"BTCUSDT": 0})
    ex.set_all_klines_for_bar(b_ok, {"BTCUSDT": Decimal("100")})
    r_ok = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_ok["status"] == "ok"
    assert load_state(cfg.state_path)["first_skip_utc"] is None


def test_testnet_real_vs_testnet_deviation_journaled_never_skips(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols, mode="testnet")
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    # Real Forward close is 100, while Testnet trades at 250 (150% away from real, 0% away from testnet close)
    _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1}, base_price=100.0)
    ex = FakeExchange(prices={"BTCUSDT": Decimal("250")}, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, {"BTCUSDT": Decimal("250")})
    cmd_init(cfg, ex, now_fn=clock)

    res = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res["status"] == "ok"
    assert len(ex.order_history) == 1
    dev_events = [e for e in _read_journal(cfg.journal_path) if e["event"] == "testnet_price_deviation"]
    assert len(dev_events) == 1


# ---------------------------------------------------------------------------
# 4. Testnet reset (normal + with pending order) & reset-books refused in live
# ---------------------------------------------------------------------------
def test_testnet_reset_halts_and_reset_books_then_rearm_resumes(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols, mode="testnet")
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)
    assert run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)["status"] == "ok"
    assert len(ex.order_history) == 1

    # Testnet resets: wipes orders and gives fresh balances
    ex.testnet_reset({"USDT": Decimal("10000"), "BTC": Decimal("0")})
    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    px1 = _write_candles(cfg.forward_dir, symbols, bar1, {"BTCUSDT": 1})
    ex.set_all_klines_for_bar(bar1, px1)
    r_reset = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_reset["status"] == "fault" and r_reset["reason"] == "reconcile_mismatch"
    assert len(ex.order_history) == 0

    # reset-books re-records baselines and still requires manual rearm
    cmd_reset_books(cfg, ex, now_fn=clock)
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is not None
    # Before rearm, no orders placed!
    r_before = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_before["orders_sent"] == []

    # After rearm, bot resumes normally!
    cmd_rearm(cfg, ex, now_fn=clock)
    r_after = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_after["status"] == "ok" and r_after["fault"] is None
    assert len(ex.order_history) == 1

    # reset-books refused in live mode
    live_cfg = _make_cfg(tmp_path / "live", symbols, mode="live")
    with pytest.raises(PermissionError, match="forbidden in live"):
        cmd_reset_books(live_cfg, ex, now_fn=clock)


def test_testnet_reset_with_pending_order_reconciles_first_and_never_resends(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols, mode="testnet")
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    # Timeout before fill leaves pending_order in state.
    ex.queue_order_fault("timeout_before_fill")
    run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert load_state(cfg.state_path)["pending_order"] is not None

    # Testnet resets while pending_order exists (get_order will return OrderNotFound!).
    ex.testnet_reset({"USDT": Decimal("9999"), "BTC": Decimal("2")})
    res = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res["status"] == "fault" and res["reason"] == "reconcile_mismatch"
    # MUST NOT resend the pending order!
    assert len(ex.order_history) == 0


# ---------------------------------------------------------------------------
# 5. Hard limits (profitable sell allowed, >1.05x buy fault, >2x daily buy fault)
# ---------------------------------------------------------------------------
def test_hard_limits_profitable_sell_allowed_and_buy_caps_fault(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols, budget=Decimal("1000"))
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px0 = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1}, base_price=100.0)

    ex = FakeExchange(prices=px0, balances={"USDT": Decimal("5000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px0)
    cmd_init(cfg, ex, now_fn=clock)

    # Buy at 105
    assert run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)["status"] == "ok"
    assert len(ex.order_history) == 1

    # Price triples to 300 (position value ~3000 > initial budget 1000) -> SELL is NOT blocked!
    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    px1 = _write_candles(cfg.forward_dir, symbols, bar1, {"BTCUSDT": 0}, base_price=300.0)
    ex.set_all_klines_for_bar(bar1, px1)
    res_sell = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res_sell["status"] == "ok" and res_sell["fault"] is None
    assert len(ex.order_history) == 2 and ex.order_history[1].side == "SELL"

    # 1.05x per-order buy cap: simulate a sizing bug requesting 1.10x coin ledger value -> fault!
    clock.advance(hours=1)
    bar2 = bar1 + timedelta(hours=1)
    px2 = _write_candles(cfg.forward_dir, symbols, bar2, {"BTCUSDT": 1}, base_price=300.0)
    ex.set_all_klines_for_bar(bar2, px2)

    def buggy_sizer(budget_usdt, ref_price, flt):
        oversized = budget_usdt * Decimal("1.10")
        return OrderSizing(quantity=None, quote_order_qty=oversized, est_notional=oversized)

    notif = ListNotifier()
    res_over = run_round(cfg, ex, notifier=notif, now_fn=clock, buy_sizer=buggy_sizer)
    assert res_over["fault"] is not None and "hard_limit_exceeded" in res_over["fault"]
    assert len(ex.order_history) == 2  # refused, NOT sent!

    # Daily buy cap (> 2.0x total equity): clear fault, preload daily_buy_usdt near 2.0x cap -> fault!
    cmd_clear_fault(cfg, ex, now_fn=clock)
    st = load_state(cfg.state_path)
    cur_usdt = Decimal(st["ledger"]["books"]["BTCUSDT"]["usdt"])
    st["daily_buy_usdt"] = str(cur_usdt * Decimal("1.5"))  # 1.5x + 1.0x = 2.5x > 2.0x cap!
    save_state(cfg.state_path, st)
    res_daily = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res_daily["fault"] is not None and "daily buy total" in res_daily["fault"]
    assert len(ex.order_history) == 2

    # Next UTC day resets daily_buy_usdt so buy succeeds after clear-fault.
    cmd_clear_fault(cfg, ex, now_fn=clock)
    clock.current = datetime(2026, 12, 11, 0, 20, tzinfo=timezone.utc)
    bar_next_day = datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)
    px_nd = _write_candles(cfg.forward_dir, symbols, bar_next_day, {"BTCUSDT": 1}, base_price=300.0)
    ex.set_all_klines_for_bar(bar_next_day, px_nd)
    res_nd = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res_nd["status"] == "ok" and res_nd["fault"] is None
    assert len(ex.order_history) == 3 and ex.order_history[2].side == "BUY"


# ---------------------------------------------------------------------------
# 6. Kill switch: tier-3 flatten retries, persists across restart, fault vs tier-3, clear-fault vs rearm
# ---------------------------------------------------------------------------
def test_tier3_flatten_retries_persists_fault_vs_tier3_and_clear_vs_rearm(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    ks_cfg = KillSwitchConfig(warn_dd=0.10, stop_new_dd=0.20, daily_loss_limit=0.50, floor_equity=700.0)
    cfg = _make_cfg(tmp_path, symbols, budget=Decimal("1000"), ks_cfg=ks_cfg)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px0 = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1}, base_price=100.0)

    ex = FakeExchange(prices=px0, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px0)
    cmd_init(cfg, ex, now_fn=clock)
    assert run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)["status"] == "ok"
    assert len(ex.order_history) == 1  # holding ~9.51 BTC worth ~1000

    # Price crashes to 50 -> equity ~475 < floor 700 -> tier-3 hard_stop!
    # Also latch a tier-4 fault BEFORE the round: tier-3 sell-all MUST STILL RUN because reconcile passes!
    st = load_state(cfg.state_path)
    st["kill_switch"]["fault"] = "prior_technical_fault"
    save_state(cfg.state_path, st)

    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    px1 = _write_candles(cfg.forward_dir, symbols, bar1, {"BTCUSDT": 1}, base_price=50.0)
    ex.set_all_klines_for_bar(bar1, {"BTCUSDT": Decimal("50")})

    # First flatten attempt gets rejected -> alerts ERROR and retries next round!
    ex.queue_order_fault("reject", message="temporary liquidity reject")
    notif1 = ListNotifier()
    r1 = run_round(cfg, ex, notifier=notif1, now_fn=clock)
    assert load_state(cfg.state_path)["kill_switch"]["hard_stop"] is True
    assert any("flatten sell failed" in m.lower() for _, m in notif1.messages)
    assert Decimal(load_state(cfg.state_path)["ledger"]["books"]["BTCUSDT"]["qty"]) > 0

    # Next round: retries tier-3 sell-all (even with fault still latched!) -> succeeds!
    clock.advance(hours=1)
    bar2 = bar1 + timedelta(hours=1)
    _write_candles(cfg.forward_dir, symbols, bar2, {"BTCUSDT": 1}, base_price=50.0)
    ex.set_all_klines_for_bar(bar2, {"BTCUSDT": Decimal("50")})
    r2 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r2["status"] == "ok"
    assert len(ex.order_history) == 2 and ex.order_history[1].side == "SELL"
    assert "-F-" in ex.order_history[1].client_order_id

    # Restart / next round with price back up: still halted!
    clock.advance(hours=1)
    bar3 = bar2 + timedelta(hours=1)
    _write_candles(cfg.forward_dir, symbols, bar3, {"BTCUSDT": 1}, base_price=100.0)
    ex.set_all_klines_for_bar(bar3, {"BTCUSDT": Decimal("100")})
    r3 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r3["orders_sent"] == []
    assert load_state(cfg.state_path)["kill_switch"]["hard_stop"] is True

    # clear-fault clears ONLY tier-4 fault; peak, stop_new, and hard_stop remain latched!
    cf = cmd_clear_fault(cfg, ex, now_fn=clock)
    assert cf["cleared"] is True
    st_cf = load_state(cfg.state_path)
    assert st_cf["kill_switch"]["fault"] is None
    assert st_cf["kill_switch"]["hard_stop"] is True
    assert st_cf["kill_switch"]["stop_new"] is True
    assert st_cf["kill_switch"]["peak"] == pytest.approx(1000.0)

    # clear-fault / rearm refuse if price unavailable or equity <= 0
    ex.network_down = True
    with pytest.raises(RuntimeError, match="Cannot compute current equity"):
        cmd_rearm(cfg, ex, now_fn=clock)
    ex.network_down = False
    saved_st = load_state(cfg.state_path)
    zero_st = json.loads(json.dumps(saved_st))
    zero_st["ledger"]["books"]["BTCUSDT"] = {"usdt": "0", "qty": "0"}
    save_state(cfg.state_path, zero_st)
    with pytest.raises(ValueError, match="must be positive"):
        cmd_clear_fault(cfg, ex, now_fn=clock)
    save_state(cfg.state_path, saved_st)

    # Config threshold change is reloaded and journaled; rearm clears all latches and restarts peak.
    cfg_new_ks = replace(
        cfg,
        kill_switch=KillSwitchConfig(warn_dd=0.15, stop_new_dd=0.25, daily_loss_limit=0.50, floor_equity=300.0),
    )
    cmd_rearm(cfg_new_ks, ex, now_fn=clock)
    st_rearm = load_state(cfg_new_ks.state_path)
    assert st_rearm["kill_switch"]["hard_stop"] is False
    assert st_rearm["kill_switch"]["stop_new"] is False
    assert st_rearm["kill_switch"]["fault"] is None
    assert any(e["event"] == "kill_switch_config_changed" for e in _read_journal(cfg.journal_path))


def test_fault_without_tier3_forbids_strategy_sell_and_buy(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px0 = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})
    ex = FakeExchange(prices=px0, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px0)
    cmd_init(cfg, ex, now_fn=clock)
    run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert len(ex.order_history) == 1

    # Latch tier-4 fault (no hard_stop) -> even target=0 strategy sell is forbidden!
    st = load_state(cfg.state_path)
    st["kill_switch"]["fault"] = "manual_test_fault"
    save_state(cfg.state_path, st)

    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    px1 = _write_candles(cfg.forward_dir, symbols, bar1, {"BTCUSDT": 0})
    ex.set_all_klines_for_bar(bar1, px1)
    res = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res["orders_sent"] == []
    assert len(ex.order_history) == 1


# ---------------------------------------------------------------------------
# 7. Rate limit 429/418 backoff, AuthError fault, and >3h downtime alert
# ---------------------------------------------------------------------------
def test_rate_limit_backoff_418_alert_auth_fault_and_downtime_alert(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px0 = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px0, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px0)
    cmd_init(cfg, ex, now_fn=clock)

    # 429 without Retry-After -> backs off 60s
    ex.queue_order_fault("rate_limit", status_code=429, retry_after_s=None)
    notif = ListNotifier()
    run_round(cfg, ex, notifier=notif, now_fn=clock)
    st1 = load_state(cfg.state_path)
    assert st1["backoff_until_utc"] is not None
    assert st1["backoff_streak"] == 1
    assert notif.messages == []  # 429 does not alert; 418 does

    # Running 30s later -> skips due to active backoff (and starts skip timer)
    clock.advance(seconds=30)
    r_bo = run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert r_bo["status"] == "skipped" and "rate_limit_backoff" in r_bo["reason"]
    assert load_state(cfg.state_path)["first_skip_utc"] is not None

    # Advance past backoff; 418 with Retry-After=300 -> backs off 300s AND alerts!
    clock.advance(seconds=60)
    ex.queue_order_fault("rate_limit", status_code=418, retry_after_s=300)
    run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert any("418" in m for _, m in notif.messages)

    # Advance 4 hours (> downtime_alert_hours=3h) with stale data: fires downtime alert ONCE even across skips!
    clock.advance(hours=4)
    notif_dt = ListNotifier()
    r_dt1 = run_round(cfg, ex, notifier=notif_dt, now_fn=clock)
    assert r_dt1["status"] == "skipped"
    assert sum(1 for _, m in notif_dt.messages if "resumed after" in m.lower()) == 1
    # Second skipped round 5 minutes later MUST NOT repeat the downtime alert.
    clock.advance(minutes=5)
    r_dt2 = run_round(cfg, ex, notifier=notif_dt, now_fn=clock)
    assert r_dt2["status"] == "skipped"
    assert sum(1 for _, m in notif_dt.messages if "resumed after" in m.lower()) == 1

    # Fresh round completes cleanly.
    bar_late = clock().replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    px_late = _write_candles(cfg.forward_dir, symbols, bar_late, {"BTCUSDT": 0})
    ex.set_all_klines_for_bar(bar_late, px_late)
    run_round(cfg, ex, notifier=notif_dt, now_fn=clock)

    # AuthError (-2015) -> latched fault & alert
    clock.advance(hours=1)
    bar_auth = bar_late + timedelta(hours=1)
    px_auth = _write_candles(cfg.forward_dir, symbols, bar_auth, {"BTCUSDT": 1})
    ex.set_all_klines_for_bar(bar_auth, px_auth)
    ex.queue_fault("balances", AuthError("Invalid API-key -2015"))
    notif_auth = ListNotifier()
    r_auth = run_round(cfg, ex, notifier=notif_auth, now_fn=clock)
    assert r_auth["status"] == "fault" and r_auth["reason"] == "auth_error"
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is not None
    assert any("auth_error" in m for _, m in notif_auth.messages)


def test_repeated_fault_journals_every_round_but_alerts_only_once(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    ex.apply_balance_drift("USDT", Decimal("-50"))
    notif = ListNotifier()
    r1 = run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert r1["status"] == "fault" and r1["reason"] == "reconcile_mismatch"
    assert len(notif.messages) == 1
    assert notif.messages[0][0] == "ERROR"

    # Next hour: same reconcile mismatch journals again with already_faulted=True, no duplicate alert.
    clock.advance(hours=1)
    r2 = run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert r2["status"] == "fault" and r2["reason"] == "reconcile_mismatch"
    assert len(notif.messages) == 1

    fault_events = [e for e in _read_journal(cfg.journal_path) if e["event"] == "fault_latched"]
    assert len(fault_events) == 2
    assert fault_events[0]["already_faulted"] is False
    assert fault_events[1]["already_faulted"] is True


def test_tier1b_stop_new_blocks_new_buy_allows_exit_and_resumes_after_rearm(tmp_path: Path) -> None:
    symbols = ["BTCUSDT", "ETHUSDT"]
    ks_cfg = KillSwitchConfig(
        warn_dd=0.05,
        stop_new_dd=0.10,
        daily_loss_limit=0.50,
        floor_equity=500.0,
    )
    cfg = _make_cfg(tmp_path, symbols, budget=Decimal("1000"), ks_cfg=ks_cfg)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px0 = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1, "ETHUSDT": 0}, base_price=100.0)

    ex = FakeExchange(prices=px0, balances={"USDT": Decimal("3000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px0)
    cmd_init(cfg, ex, now_fn=clock)

    # Bar 0: buy BTCUSDT, keep ETHUSDT in USDT only.
    r0 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r0["status"] == "ok"
    assert len(ex.order_history) == 1 and ex.order_history[0].symbol == "BTCUSDT"
    assert ex.order_history[0].side == "BUY"

    # Bar 1: BTC drops to 70 -> portfolio drawdown ~16.7% (> stop_new_dd 10%, < daily_loss_limit 50%).
    # BTC (target=0, holding position) MUST still sell; ETH (target=1, USDT only) MUST NOT buy.
    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    px1_btc = _write_candles(cfg.forward_dir, ["BTCUSDT"], bar1, {"BTCUSDT": 0}, base_price=70.0)
    px1_eth = _write_candles(cfg.forward_dir, ["ETHUSDT"], bar1, {"ETHUSDT": 1}, base_price=100.0)
    ex.set_all_klines_for_bar(bar1, {**px1_btc, **px1_eth})

    r1 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r1["status"] == "ok"
    st1 = load_state(cfg.state_path)
    assert st1["kill_switch"]["stop_new"] is True
    assert st1["kill_switch"]["day_halt"] is False
    assert st1["kill_switch"]["hard_stop"] is False
    assert st1["kill_switch"]["fault"] is None
    assert len(r1["orders_sent"]) == 1
    assert r1["orders_sent"][0]["symbol"] == "BTCUSDT"
    assert r1["orders_sent"][0]["side"] == "SELL"
    assert Decimal(st1["ledger"]["books"]["ETHUSDT"]["qty"]) == Decimal("0")
    assert Decimal(st1["ledger"]["books"]["ETHUSDT"]["usdt"]) == Decimal("1000")

    # Bar 2 (before rearm): stop_new remains latched -> target=1 on USDT-only ETHUSDT still places no BUY.
    clock.advance(hours=1)
    bar2 = bar1 + timedelta(hours=1)
    px2_btc = _write_candles(cfg.forward_dir, ["BTCUSDT"], bar2, {"BTCUSDT": 0}, base_price=70.0)
    px2_eth = _write_candles(cfg.forward_dir, ["ETHUSDT"], bar2, {"ETHUSDT": 1}, base_price=100.0)
    ex.set_all_klines_for_bar(bar2, {**px2_btc, **px2_eth})
    r2 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r2["status"] == "ok"
    assert r2["orders_sent"] == []
    assert Decimal(load_state(cfg.state_path)["ledger"]["books"]["ETHUSDT"]["qty"]) == Decimal("0")

    # Rearm clears stop_new -> next round buys ETHUSDT normally.
    cmd_rearm(cfg, ex, now_fn=clock)
    assert load_state(cfg.state_path)["kill_switch"]["stop_new"] is False
    clock.advance(hours=1)
    bar3 = bar2 + timedelta(hours=1)
    px3_btc = _write_candles(cfg.forward_dir, ["BTCUSDT"], bar3, {"BTCUSDT": 0}, base_price=70.0)
    px3_eth = _write_candles(cfg.forward_dir, ["ETHUSDT"], bar3, {"ETHUSDT": 1}, base_price=100.0)
    ex.set_all_klines_for_bar(bar3, {**px3_btc, **px3_eth})
    r3 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r3["status"] == "ok"
    assert len(r3["orders_sent"]) == 1
    assert r3["orders_sent"][0]["symbol"] == "ETHUSDT"
    assert r3["orders_sent"][0]["side"] == "BUY"
    assert r3["orders_sent"][0]["outcome"] == "filled"
    assert Decimal(load_state(cfg.state_path)["ledger"]["books"]["ETHUSDT"]["qty"]) > 0


def test_tier2_day_halt_blocks_new_buy_allows_exit_and_resumes_next_utc_day(tmp_path: Path) -> None:
    symbols = ["BTCUSDT", "ETHUSDT"]
    ks_cfg = KillSwitchConfig(
        warn_dd=0.40,
        stop_new_dd=0.50,
        daily_loss_limit=0.10,
        floor_equity=500.0,
        flatten_on_day_halt=False,
    )
    cfg = _make_cfg(tmp_path, symbols, budget=Decimal("1000"), ks_cfg=ks_cfg)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px0 = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1, "ETHUSDT": 0}, base_price=100.0)

    ex = FakeExchange(prices=px0, balances={"USDT": Decimal("3000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px0)
    cmd_init(cfg, ex, now_fn=clock)

    # Bar 0 (2026-12-10 00:00 UTC): buy BTCUSDT, keep ETHUSDT in USDT only.
    r0 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r0["status"] == "ok"
    assert len(ex.order_history) == 1 and ex.order_history[0].symbol == "BTCUSDT"

    # Bar 1 (2026-12-10 01:00 UTC): BTC drops to 70 -> daily loss ~16.7% (> 10% limit, < 50% stop_new_dd).
    # BTC (target=0, holding position) MUST still sell; ETH (target=1, USDT only) MUST NOT buy.
    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    px1_btc = _write_candles(cfg.forward_dir, ["BTCUSDT"], bar1, {"BTCUSDT": 0}, base_price=70.0)
    px1_eth = _write_candles(cfg.forward_dir, ["ETHUSDT"], bar1, {"ETHUSDT": 1}, base_price=100.0)
    ex.set_all_klines_for_bar(bar1, {**px1_btc, **px1_eth})

    r1 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r1["status"] == "ok"
    st1 = load_state(cfg.state_path)
    assert st1["kill_switch"]["day_halt"] is True
    assert st1["kill_switch"]["stop_new"] is False
    assert st1["kill_switch"]["hard_stop"] is False
    assert st1["kill_switch"]["fault"] is None
    assert len(r1["orders_sent"]) == 1
    assert r1["orders_sent"][0]["symbol"] == "BTCUSDT"
    assert r1["orders_sent"][0]["side"] == "SELL"
    assert Decimal(st1["ledger"]["books"]["ETHUSDT"]["qty"]) == Decimal("0")
    assert Decimal(st1["ledger"]["books"]["ETHUSDT"]["usdt"]) == Decimal("1000")

    # Bar 2 (same UTC day 2026-12-10 02:00 UTC): day_halt still active -> ETHUSDT buy still blocked.
    clock.advance(hours=1)
    bar2 = bar1 + timedelta(hours=1)
    px2_btc = _write_candles(cfg.forward_dir, ["BTCUSDT"], bar2, {"BTCUSDT": 0}, base_price=70.0)
    px2_eth = _write_candles(cfg.forward_dir, ["ETHUSDT"], bar2, {"ETHUSDT": 1}, base_price=100.0)
    ex.set_all_klines_for_bar(bar2, {**px2_btc, **px2_eth})
    r2 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r2["status"] == "ok"
    assert r2["orders_sent"] == []
    assert load_state(cfg.state_path)["kill_switch"]["day_halt"] is True
    assert Decimal(load_state(cfg.state_path)["ledger"]["books"]["ETHUSDT"]["qty"]) == Decimal("0")

    # Next UTC day (bar open 2026-12-11 00:00 UTC, now = 2026-12-11 01:20 UTC):
    # day_halt clears automatically and ETHUSDT BUY executes.
    clock.current = datetime(2026, 12, 11, 1, 20, tzinfo=timezone.utc)
    bar_next = datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)
    px3_btc = _write_candles(cfg.forward_dir, ["BTCUSDT"], bar_next, {"BTCUSDT": 0}, base_price=70.0)
    px3_eth = _write_candles(cfg.forward_dir, ["ETHUSDT"], bar_next, {"ETHUSDT": 1}, base_price=100.0)
    ex.set_all_klines_for_bar(bar_next, {**px3_btc, **px3_eth})
    r3 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r3["status"] == "ok"
    st3 = load_state(cfg.state_path)
    assert st3["kill_switch"]["day_halt"] is False
    assert len(r3["orders_sent"]) == 1
    assert r3["orders_sent"][0]["symbol"] == "ETHUSDT"
    assert r3["orders_sent"][0]["side"] == "BUY"
    assert r3["orders_sent"][0]["outcome"] == "filled"
    assert Decimal(st3["ledger"]["books"]["ETHUSDT"]["qty"]) > 0


def test_stale_forward_missing_bar_and_stale_exchange_kline_skip_without_fault(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 2, 20, tzinfo=timezone.utc))
    expected_bar = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)
    stale_bar = expected_bar - timedelta(hours=1)

    # 1) Stale Forward data: last candle open time is older than floor(now, 1h) - 1h.
    px_stale = _write_candles(cfg.forward_dir, symbols, stale_bar, {"BTCUSDT": 1})
    ex = FakeExchange(prices=px_stale, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(expected_bar, px_stale)  # exchange kline is fresh
    cmd_init(cfg, ex, now_fn=clock)

    r_fwd_stale = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_fwd_stale["status"] == "skipped"
    assert "forward_data_stale" in r_fwd_stale["reason"]
    assert r_fwd_stale["faulted"] is False
    assert len(ex.order_history) == 0
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is None

    # 2) Missing bar in the middle of Forward candles -> forward.load_forward_candles raises (data.validate).
    px_fresh = _write_candles(cfg.forward_dir, symbols, expected_bar, {"BTCUSDT": 1})
    candle_path = forward._candle_path(cfg.forward_dir, "BTCUSDT", "1h")
    df_gap = pd.read_parquet(candle_path)
    df_gap = df_gap.drop(df_gap.index[10])
    df_gap.to_parquet(candle_path)
    ex.set_all_klines_for_bar(expected_bar, px_fresh)

    r_gap = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_gap["status"] == "skipped"
    assert "forward_data_invalid" in r_gap["reason"]
    assert r_gap["faulted"] is False
    assert len(ex.order_history) == 0
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is None

    # 3) Fresh Forward data, but trading-exchange kline is stale -> skipped, no orders, no fault.
    px_fresh = _write_candles(cfg.forward_dir, symbols, expected_bar, {"BTCUSDT": 1})
    # Passing expected_bar - 2h gives closed klines ending at expected_bar - 1h (stale by 1h).
    ex.set_all_klines_for_bar(expected_bar - timedelta(hours=2), px_fresh)

    r_ex_stale = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_ex_stale["status"] == "skipped"
    assert "exchange_kline_stale" in r_ex_stale["reason"]
    assert r_ex_stale["faulted"] is False
    assert len(ex.order_history) == 0
    assert load_state(cfg.state_path)["kill_switch"]["fault"] is None

    # Control: once both Forward and trading-exchange klines are fresh, the BUY executes.
    ex.set_all_klines_for_bar(expected_bar, px_fresh)
    r_ok = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_ok["status"] == "ok" and r_ok["fault"] is None
    assert len(ex.order_history) == 1 and ex.order_history[0].side == "BUY"


def test_second_run_in_same_bar_does_not_step_kill_switch_again(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    r1 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r1["status"] == "ok"
    ks_after_first = load_state(cfg.state_path)["kill_switch"]

    # Same bar, run again (restart / overlapping scheduler) with a different exchange close.
    clock.advance(minutes=5)
    ex.set_all_klines_for_bar(bar0, {"BTCUSDT": px["BTCUSDT"] * Decimal("0.5")})
    run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)

    steps = [e for e in _read_journal(cfg.journal_path) if e["event"] == "kill_switch_step"]
    assert len(steps) == 1
    assert load_state(cfg.state_path)["kill_switch"] == ks_after_first


def test_machine_off_time_does_not_count_toward_skip_fault(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 0})
    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)
    ex.server_time_offset_ms = 10_000  # every round skips

    def skip() -> dict:
        return run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)

    skip()
    clock.advance(hours=2)
    assert skip()["skip_hours"] == pytest.approx(2.0)

    # Off for 30h, and the first round back also skips: no fault, the 2h counted so far are kept.
    clock.advance(hours=30)
    r = skip()
    assert r["faulted"] is False and r["skip_hours"] == pytest.approx(2.0)

    # Still on and skipping every hour: the 24h limit still latches.
    for _ in range(22):
        clock.advance(hours=1)
        assert skip()["faulted"] is False
    clock.advance(hours=1)
    assert skip()["faulted"] is True
