"""Execution, recovery, fee accounting, dry-run paper broker, and drill tests (SPEC 22.5)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from crypto_bt import forward
from crypto_bt.bot.config import BotConfig
from crypto_bt.bot.exchange import (
    AssetBalance,
    BinanceSpot,
    DryRunExchange,
    ReadOnlyExchangeError,
)
from crypto_bt.bot.fake_exchange import FakeExchange, default_filters_for
from crypto_bt.bot.ledger import Ledger
from crypto_bt.bot.notify import ListNotifier
from crypto_bt.bot.runner import cmd_drill, cmd_init, run_round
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


def _write_candles_for_targets(
    fwd_dir: Path,
    symbols: list[str],
    last_bar_open: datetime,
    target_by_symbol: dict[str, int],
    n_bars: int = 25,
) -> dict[str, Decimal]:
    """Write valid 1h candles ending at last_bar_open producing exact 0/1 Donchian(10,5) targets."""
    start = last_bar_open - timedelta(hours=n_bars - 1)
    idx = pd.date_range(start, periods=n_bars, freq="1h", tz="UTC", name="open_time")
    last_closes: dict[str, Decimal] = {}
    for sym in symbols:
        tgt = target_by_symbol[sym]
        closes = np.full(n_bars, 100.0, dtype=np.float64)
        opens = np.full(n_bars, 100.0, dtype=np.float64)
        highs = np.full(n_bars, 100.0, dtype=np.float64)
        lows = np.full(n_bars, 100.0, dtype=np.float64)
        if tgt == 1:
            # Breakout above prior 10-bar high (100)
            closes[-1] = 105.0
            highs[-1] = 106.0
            lows[-1] = 99.0
        df = pd.DataFrame(
            {
                "open": opens,
                "high": highs,
                "low": lows,
                "close": closes,
                "volume": np.full(n_bars, 50.0, dtype=np.float64),
                "quote_volume": closes * 50.0,
                "trades": np.full(n_bars, 20, dtype=np.int64),
                "filled": np.zeros(n_bars, dtype=np.bool_),
            },
            index=idx,
        )
        p = forward._candle_path(fwd_dir, sym, "1h")
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(p)
        last_closes[sym] = Decimal(str(closes[-1]))
    return last_closes


def _make_cfg(
    tmp_path: Path,
    symbols: list[str],
    *,
    mode: str = "testnet",
    budget: Decimal = Decimal("1000"),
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
        kill_switch=KillSwitchConfig(
            warn_dd=0.2795,
            stop_new_dd=0.4678,
            daily_loss_limit=0.0838,
            floor_equity=float(budget * len(symbols) * Decimal("0.6")),
        ),
    )


def _read_journal(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_timeout_after_fill_recovers_without_duplicate_order(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    # Order fills on exchange, then times out before returning response.
    ex.queue_order_fault("timeout_after_fill")
    res = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res["status"] == "ok"
    assert res["fault"] is None
    # Exactly ONE order executed on FakeExchange (no duplicate!).
    assert len(ex.order_history) == 1
    state = load_state(cfg.state_path)
    assert state["pending_order"] is None
    assert Decimal(state["ledger"]["books"]["BTCUSDT"]["qty"]) > 0
    # Recovered buy counts toward daily_buy_usdt.
    assert Decimal(state["daily_buy_usdt"]) > 0

    # Next hour still target=1 -> reconcile passes, no second buy!
    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    px1 = _write_candles_for_targets(cfg.forward_dir, symbols, bar1, {"BTCUSDT": 1})
    ex.set_all_klines_for_bar(bar1, px1)
    res2 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res2["status"] == "ok"
    assert len(ex.order_history) == 1


def test_timeout_before_fill_defers_and_places_once_after_reconcile(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    ex.queue_order_fault("timeout_before_fill")
    res1 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res1["status"] == "ok"
    assert len(ex.order_history) == 0
    state1 = load_state(cfg.state_path)
    assert state1["pending_order"] is not None
    orig_cid = state1["pending_order"]["client_order_id"]

    # Re-run on same bar: Step 3 gets OrderNotFound, Step 4 reconciles OK and clears pending,
    # Step 7 sends cleanly with the SAME deterministic clientOrderId (attempt 0 reused safely).
    res2 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res2["status"] == "ok"
    assert len(ex.order_history) == 1
    assert ex.order_history[0].client_order_id == orig_cid
    assert load_state(cfg.state_path)["pending_order"] is None


def test_crash_between_send_and_record_recovers_on_restart_and_alerts(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    # Simulate a hard process kill right after place_market_order fills on the exchange.
    orig_place = ex.place_market_order

    class SimulatedKill(BaseException):
        pass

    def crash_after_fill(*args, **kwargs):
        orig_place(*args, **kwargs)
        raise SimulatedKill("process killed after fill")

    ex.place_market_order = crash_after_fill  # type: ignore[method-assign]
    with pytest.raises(SimulatedKill):
        run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)

    # State on disk still has running=True and pending_order set, while exchange is filled.
    crashed_state = load_state(cfg.state_path)
    assert crashed_state["running"] is True
    assert crashed_state["pending_order"] is not None
    assert len(ex.order_history) == 1

    # Restore exchange and restart bot on next invocation.
    ex.place_market_order = orig_place  # type: ignore[method-assign]
    notif = ListNotifier()
    res = run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert res["status"] == "ok"
    assert res["fault"] is None
    # Still only ONE order total, books reconciled, restart alert sent.
    assert len(ex.order_history) == 1
    assert any("restarted after a crash" in m.lower() for _, m in notif.messages)
    assert load_state(cfg.state_path)["running"] is False
    assert load_state(cfg.state_path)["pending_order"] is None


def test_partial_fill_net_of_fee_sell_and_below_min_notional_skip(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock, fee_rate=Decimal("0.001"))
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    # Partial fill (50% EXPIRED) on buy
    ex.queue_order_fault("partial_fill", ratio=Decimal("0.5"))
    res1 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res1["status"] == "ok"
    assert ex.order_history[0].status == "EXPIRED"
    st1 = load_state(cfg.state_path)
    book1 = st1["ledger"]["books"]["BTCUSDT"]
    qty_after_partial = Decimal(book1["qty"])
    usdt_after_partial = Decimal(book1["usdt"])
    assert qty_after_partial > 0
    assert usdt_after_partial > Decimal("400")  # ~500 USDT unspent

    # Next hour: target flips to 0 -> sells net-of-fee book qty floored to stepSize (dust remains).
    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    px1 = _write_candles_for_targets(cfg.forward_dir, symbols, bar1, {"BTCUSDT": 0})
    ex.set_all_klines_for_bar(bar1, px1)
    res2 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res2["status"] == "ok"
    assert len(ex.order_history) == 2
    assert ex.order_history[1].side == "SELL"
    assert ex.order_history[1].executed_qty <= qty_after_partial

    # Next hour: target=0 again, remaining dust is below MIN_NOTIONAL -> skipped & journaled once per bar.
    st2 = load_state(cfg.state_path)
    dust_qty = Decimal(st2["ledger"]["books"]["BTCUSDT"]["qty"])
    assert dust_qty < default_filters_for("BTCUSDT").lot_step_size
    if dust_qty > 0:
        res3 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
        assert res3["status"] == "ok"
        assert len(ex.order_history) == 2
        below_events = [e for e in _read_journal(cfg.journal_path) if e["event"] == "order_below_min"]
        assert len(below_events) == 1
        # Running again on the same bar does NOT spam order_below_min twice.
        run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
        below_events2 = [e for e in _read_journal(cfg.journal_path) if e["event"] == "order_below_min"]
        assert len(below_events2) == 1


def test_below_min_notional_buy_skipped_and_journaled(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols, budget=Decimal("5"))  # Below minNotional=10
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("100")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    res = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res["status"] == "ok"
    assert len(ex.order_history) == 0
    events = [e for e in _read_journal(cfg.journal_path) if e["event"] == "order_below_min"]
    assert len(events) == 1


def test_pending_new_order_kept_and_faults_after_three_rounds(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    ex.queue_order_fault("non_terminal", status="NEW")
    r0 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r0["status"] == "ok"
    assert load_state(cfg.state_path)["pending_order"] is not None
    assert len(ex.order_history) == 1

    # Rounds 1 and 2: still NEW -> kept pending, no new order placed, no fault yet.
    for expected_rounds in (1, 2):
        clock.advance(hours=1)
        b = clock().replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
        px_i = _write_candles_for_targets(cfg.forward_dir, symbols, b, {"BTCUSDT": 1})
        ex.set_all_klines_for_bar(b, px_i)
        r = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
        assert r["fault"] is None
        assert load_state(cfg.state_path)["pending_order"]["non_terminal_rounds"] == expected_rounds
        assert len(ex.order_history) == 1

    # Round 3: still NEW after 3 rounds -> latched fault!
    clock.advance(hours=1)
    b3 = clock().replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    px3 = _write_candles_for_targets(cfg.forward_dir, symbols, b3, {"BTCUSDT": 1})
    ex.set_all_klines_for_bar(b3, px3)
    notif = ListNotifier()
    r3 = run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert r3["fault"] is not None
    assert "order_stuck_non_terminal" in r3["fault"]
    assert any("fault" in m.lower() for _, m in notif.messages)


def test_attempt_suffix_increments_after_terminal_order(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    # First attempt partially fills (EXPIRED = terminal), leaving ~500 USDT.
    ex.queue_order_fault("partial_fill", ratio=Decimal("0.5"))
    run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert len(ex.order_history) == 1
    cid0 = ex.order_history[0].client_order_id
    assert cid0.endswith("-0")

    # Second run on the SAME bar buys the remaining ~500 USDT with incremented attempt suffix "-1".
    run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert len(ex.order_history) == 2
    cid1 = ex.order_history[1].client_order_id
    assert cid1.endswith("-1")
    assert cid0[:-2] == cid1[:-2]


def test_fees_zero_fee_foreign_asset_base_on_sell_and_foreign_fault(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols)
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    # 1) Zero-fee with commissionAsset="BNB" on BTCUSDT -> ignored, NO fault!
    ex = FakeExchange(
        prices=px,
        balances={"USDT": Decimal("2000"), "BNB": Decimal("5")},
        clock_fn=clock,
        fee_rate=Decimal("0"),
        fee_mode="BNB",
    )
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)
    r_zero = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert r_zero["status"] == "ok" and r_zero["fault"] is None

    # 2) Fee charged in BASE asset on SELL -> applied to base asset accurately & reconciles!
    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    cfg2 = _make_cfg(tmp_path / "base_sell", symbols)
    ex2 = FakeExchange(
        prices=px,
        balances={"USDT": Decimal("2000"), "BTC": Decimal("1")},
        clock_fn=clock,
        fee_rate=Decimal("0.001"),
        fee_mode="base",
    )
    ex2.set_all_klines_for_bar(bar1, px)
    cmd_init(cfg2, ex2, now_fn=clock)
    # Buy at bar1 with fee in base
    _write_candles_for_targets(cfg2.forward_dir, symbols, bar1, {"BTCUSDT": 1})
    r_buy = run_round(cfg2, ex2, notifier=ListNotifier(), now_fn=clock)
    assert r_buy["fault"] is None
    qty_before_sell = Decimal(load_state(cfg2.state_path)["ledger"]["books"]["BTCUSDT"]["qty"])
    # Partial sell (50%) at bar2 with fee in base: FakeExchange & Ledger both deduct executed_qty + base_fee.
    clock.advance(hours=1)
    bar2 = bar1 + timedelta(hours=1)
    px2 = _write_candles_for_targets(cfg2.forward_dir, symbols, bar2, {"BTCUSDT": 0})
    ex2.set_all_klines_for_bar(bar2, px2)
    ex2.queue_order_fault("partial_fill", ratio=Decimal("0.5"))
    r_sell = run_round(cfg2, ex2, notifier=ListNotifier(), now_fn=clock)
    assert r_sell["status"] == "ok" and r_sell["fault"] is None
    sell_ord = ex2.order_history[-1]
    sell_fee = sell_ord.fills[0].commission
    assert sell_ord.fills[0].commission_asset == "BTC" and sell_fee > 0
    qty_after_sell = Decimal(load_state(cfg2.state_path)["ledger"]["books"]["BTCUSDT"]["qty"])
    assert qty_after_sell == qty_before_sell - sell_ord.executed_qty - sell_fee
    # Reconcile passes on next bar too!
    clock.advance(hours=1)
    bar3 = bar2 + timedelta(hours=1)
    px3 = _write_candles_for_targets(cfg2.forward_dir, symbols, bar3, {"BTCUSDT": 1})
    ex2.set_all_klines_for_bar(bar3, px3)
    r_rec = run_round(cfg2, ex2, notifier=ListNotifier(), now_fn=clock)
    assert r_rec["status"] == "ok" and r_rec["fault"] is None

    # 3) Foreign fee > 0 (commissionAsset="BNB" on BTCUSDT) -> latched fault!
    cfg3 = _make_cfg(tmp_path / "foreign_fee", symbols)
    ex3 = FakeExchange(
        prices=px3,
        balances={"USDT": Decimal("2000"), "BNB": Decimal("5")},
        clock_fn=clock,
        fee_rate=Decimal("0.001"),
        fee_mode="BNB",
    )
    _write_candles_for_targets(cfg3.forward_dir, symbols, bar3, {"BTCUSDT": 1})
    ex3.set_all_klines_for_bar(bar3, px3)
    cmd_init(cfg3, ex3, now_fn=clock)
    notif3 = ListNotifier()
    r_for = run_round(cfg3, ex3, notifier=notif3, now_fn=clock)
    assert r_for["fault"] is not None
    assert "foreign_fee_asset" in r_for["fault"]
    assert any("foreign_fee_asset" in m for _, m in notif3.messages)


def test_dry_run_paper_broker_single_fill_exact_slippage_fee_and_read_only_client(
    tmp_path: Path,
) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols, mode="dry-run")
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 1})

    # Public client is read_only=True -> any accidental write raises ReadOnlyExchangeError.
    public_client = FakeExchange(prices=px, balances={}, clock_fn=clock, read_only=True)
    public_client.set_all_klines_for_bar(bar0, px)
    with pytest.raises(ReadOnlyExchangeError):
        public_client.place_market_order("BTCUSDT", "BUY", "v5-don-BTC-B-1-0", quote_qty=Decimal("100"))

    # Also verify real BinanceSpot(read_only=True) raises on writes.
    ro_binance = BinanceSpot(cfg.base_url, read_only=True)
    with pytest.raises(ReadOnlyExchangeError):
        ro_binance.balances()

    dry_ex = DryRunExchange(
        public_client,
        slippage=cfg.paper.slippage,  # 0.0005
        fee_rate=cfg.paper.fee,  # 0.001
    )
    cmd_init(cfg, dry_ex, now_fn=clock)

    # Hour 1: target=1 -> executes one paper buy with exact 5bp slippage and 10bp fee in BTC.
    res1 = run_round(cfg, dry_ex, notifier=ListNotifier(), now_fn=clock)
    assert res1["status"] == "ok"
    assert len(res1["orders_sent"]) == 1
    assert public_client.write_calls == []

    st1 = load_state(cfg.state_path)
    book1 = st1["ledger"]["books"]["BTCUSDT"]
    expected_fill_px = px["BTCUSDT"] * (Decimal("1") + Decimal("0.0005"))
    # Executed qty floored to 0.00001 step; net qty = executed * (1 - 0.001)
    step = default_filters_for("BTCUSDT").lot_step_size
    expected_exec_qty = ((Decimal("1000") / expected_fill_px) // step) * step
    expected_net_qty = expected_exec_qty * (Decimal("1") - Decimal("0.001"))
    assert Decimal(book1["qty"]) == expected_net_qty
    assert Decimal(book1["usdt"]) == Decimal("1000") - expected_exec_qty * expected_fill_px

    # Hour 2: still target=1 -> MUST NOT repeat buy order!
    clock.advance(hours=1)
    bar1 = bar0 + timedelta(hours=1)
    px1 = _write_candles_for_targets(cfg.forward_dir, symbols, bar1, {"BTCUSDT": 1})
    public_client.set_all_klines_for_bar(bar1, px1)
    # Construct a fresh DryRunExchange instance (simulating new hourly process)
    dry_ex2 = DryRunExchange(public_client, slippage=cfg.paper.slippage, fee_rate=cfg.paper.fee)
    res2 = run_round(cfg, dry_ex2, notifier=ListNotifier(), now_fn=clock)
    assert res2["status"] == "ok"
    assert res2["orders_sent"] == []
    assert public_client.write_calls == []


def test_drill_uses_separate_bucket_reconciles_and_refused_in_live(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols, mode="testnet")
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    bar0 = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    px = _write_candles_for_targets(cfg.forward_dir, symbols, bar0, {"BTCUSDT": 0})

    ex = FakeExchange(prices=px, balances={"USDT": Decimal("2000")}, clock_fn=clock)
    ex.set_all_klines_for_bar(bar0, px)
    cmd_init(cfg, ex, now_fn=clock)

    # Execute drill buy for 50 USDT
    d_buy = cmd_drill(cfg, ex, side="buy", symbol="BTCUSDT", usdt_amount=Decimal("50"), now_fn=clock)
    assert d_buy["status"] == "filled"
    assert d_buy["client_order_id"].startswith("drill-BTC-B-")

    st = load_state(cfg.state_path)
    # Strategy book is UNTOUCHED (still 1000 USDT, 0 BTC), drill bucket holds the delta!
    assert Decimal(st["ledger"]["books"]["BTCUSDT"]["usdt"]) == Decimal("1000")
    assert Decimal(st["ledger"]["books"]["BTCUSDT"]["qty"]) == Decimal("0")
    assert Decimal(st["ledger"]["drill"]["BTC"]) > 0
    assert Decimal(st["ledger"]["drill"]["USDT"]) < 0
    # Kill-switch equity excludes drill bucket.
    ledger = Ledger.from_dict(st["ledger"])
    assert ledger.total_equity(px) == Decimal("1000")

    # Regular round reconciles cleanly because expected = baseline + books + drill!
    res = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res["status"] == "ok" and res["fault"] is None

    # Drill sell cleans up drill BTC and still reconciles!
    d_sell = cmd_drill(cfg, ex, side="sell", symbol="BTCUSDT", usdt_amount=Decimal("50"), now_fn=clock)
    assert d_sell["status"] == "filled"
    res2 = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res2["status"] == "ok" and res2["fault"] is None

    # Drill is refused in live mode.
    live_cfg = _make_cfg(tmp_path / "live", symbols, mode="live")
    with pytest.raises(PermissionError, match="forbidden in live"):
        cmd_drill(live_cfg, ex, side="buy", symbol="BTCUSDT", usdt_amount=Decimal("20"), now_fn=clock)


def _drill_world(tmp_path: Path, *, usdt: str, target: int):
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols, mode="testnet")
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    ex = FakeExchange(balances={"USDT": Decimal(usdt)}, clock_fn=clock)

    def set_target(tgt: int) -> None:
        bar = clock.current.replace(minute=0) - timedelta(hours=1)
        px = _write_candles_for_targets(cfg.forward_dir, symbols, bar, {"BTCUSDT": tgt})
        ex.set_all_klines_for_bar(bar, px)

    set_target(target)
    cmd_init(cfg, ex, now_fn=clock)
    return cfg, clock, ex, set_target


@pytest.mark.parametrize("fault", ["reject", "partial_fill"])
def test_failed_strategy_orders_alert_every_round(tmp_path: Path, fault: str) -> None:
    cfg, clock, ex, set_target = _drill_world(tmp_path, usdt="1000", target=1)
    notif = ListNotifier()

    # ratio=0 means the order expires without any fill.
    ex.queue_order_fault(fault, ratio=Decimal("0"))
    run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert [m for _, m in notif.messages if "BUY failed for BTCUSDT" in m]

    notif.messages.clear()
    run_round(cfg, ex, notifier=notif, now_fn=clock)
    assert notif.messages == []  # a filled order raises no alert

    for _ in range(2):
        clock.advance(hours=1)
        set_target(0)
        ex.queue_order_fault(fault, ratio=Decimal("0"))
        run_round(cfg, ex, notifier=notif, now_fn=clock)
    sells = [lvl for lvl, m in notif.messages if "SELL failed for BTCUSDT" in m]
    assert sells == ["ERROR", "ERROR"]


def test_drill_refused_while_kill_switch_blocks(tmp_path: Path) -> None:
    cfg, clock, ex, _ = _drill_world(tmp_path, usdt="2000", target=0)

    def drill(side: str) -> dict:
        return cmd_drill(cfg, ex, side=side, symbol="BTCUSDT", usdt_amount=Decimal("50"), now_fn=clock)

    drill("buy")
    sent = len(ex.order_history)
    for latch, sides in (
        ({"fault": "x"}, ("buy", "sell")),
        ({"hard_stop": True}, ("buy", "sell")),
        ({"day_halt": True}, ("buy",)),
        ({"stop_new": True}, ("buy",)),
    ):
        st = load_state(cfg.state_path)
        saved = dict(st["kill_switch"])
        st["kill_switch"].update(latch)
        save_state(cfg.state_path, st)
        for side in sides:
            with pytest.raises(RuntimeError, match="kill switch"):
                drill(side)
        st["kill_switch"] = saved
        save_state(cfg.state_path, st)
    assert len(ex.order_history) == sent
    assert drill("sell")["status"] == "filled"


def test_drill_cannot_touch_strategy_coin_or_cash(tmp_path: Path) -> None:
    # Wallet holds exactly the strategy budget, so a drill has no spare cash of its own.
    cfg, clock, ex, set_target = _drill_world(tmp_path, usdt="1000", target=0)
    with pytest.raises(ValueError, match="spare USDT"):
        cmd_drill(cfg, ex, side="buy", symbol="BTCUSDT", usdt_amount=Decimal("20"), now_fn=clock)

    clock.advance(hours=1)
    set_target(1)
    run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert Decimal(load_state(cfg.state_path)["ledger"]["books"]["BTCUSDT"]["qty"]) > 0
    with pytest.raises(ValueError, match="no drill-bought"):
        cmd_drill(cfg, ex, side="sell", symbol="BTCUSDT", usdt_amount=Decimal("20"), now_fn=clock)
    assert len(ex.order_history) == 1  # only the strategy's own buy


def test_dry_run_drill_uses_extra_paper_cash_not_strategy_cash(tmp_path: Path) -> None:
    symbols = ["BTCUSDT"]
    cfg = _make_cfg(tmp_path, symbols, mode="dry-run")
    clock = FakeClock(datetime(2026, 12, 10, 1, 20, tzinfo=timezone.utc))
    public = FakeExchange(clock_fn=clock, read_only=True)

    def set_target(tgt: int) -> None:
        bar = clock.current.replace(minute=0) - timedelta(hours=1)
        px = _write_candles_for_targets(cfg.forward_dir, symbols, bar, {"BTCUSDT": tgt})
        public.set_all_klines_for_bar(bar, px)

    set_target(0)
    ex = DryRunExchange(public, slippage=Decimal("0.0005"), fee_rate=Decimal("0.001"))
    cmd_init(cfg, ex, now_fn=clock)
    for side in ("buy", "sell"):
        assert (
            cmd_drill(cfg, ex, side=side, symbol="BTCUSDT", usdt_amount=Decimal("20"), now_fn=clock)["status"]
            == "filled"
        )

    # The strategy can still spend its full 1000 USDT, and the books still reconcile.
    clock.advance(hours=1)
    set_target(1)
    res = run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)
    assert res["status"] == "ok" and res["fault"] is None
    assert [o["outcome"] for o in res["orders_sent"]] == ["filled"]
    clock.advance(hours=1)
    set_target(1)
    assert run_round(cfg, ex, notifier=ListNotifier(), now_fn=clock)["fault"] is None
