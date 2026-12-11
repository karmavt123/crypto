"""Bot round orchestration, signal computation, order recovery, and manual commands (SPEC 22)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re
from typing import Any

import pandas as pd

from crypto_bt import forward, timeframe
from crypto_bt.bot.config import BotConfig, verify_live_confirmation
from crypto_bt.bot.exchange import (
    AssetBalance,
    AuthError,
    DryRunExchange,
    Exchange,
    ExchangeError,
    Kline,
    NetworkError,
    NetworkTimeoutError,
    OrderNotFoundError,
    OrderRejectedError,
    OrderResult,
    RateLimitError,
    SymbolFilters,
    TERMINAL_ORDER_STATUSES,
    TimestampError,
)
from crypto_bt.bot.ledger import (
    Ledger,
    OrderSizing,
    check_buy_hard_limits,
    size_buy,
    size_sell,
    symbol_assets,
)
from crypto_bt.bot.notify import Notifier, NullNotifier
from crypto_bt.bot.store import Journal, ProcessLock, dec_str, load_state, save_state
from crypto_bt.killswitch import KillSwitch
from crypto_bt.strategies import STRATEGIES

_ALNUM_RE = re.compile(r"[^A-Za-z0-9]")
MAX_BACKOFF_S = 3600
BASE_BACKOFF_S = 60
MAX_ATTEMPT_KEYS = 500


class InsufficientBalanceError(ValueError):
    """Raised by init/reset-books when free USDT is below total configured budget."""


def _utc_now(now_fn: Callable[[], datetime] | None) -> datetime:
    dt = datetime.now(timezone.utc) if now_fn is None else now_fn()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_utc(iso_str: str) -> datetime:
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _short_entry(entry_id: str) -> str:
    cleaned = _ALNUM_RE.sub("", entry_id)
    return (cleaned[:3] or "st").lower()


def _coin_code(symbol: str) -> str:
    sym = symbol.upper()
    coin = sym[:-4] if sym.endswith("USDT") and len(sym) > 4 else sym
    cleaned = _ALNUM_RE.sub("", coin)
    return (cleaned[:8] or "COIN").upper()


def build_base_order_key(
    *,
    purpose: str,
    entry_id: str,
    symbol: str,
    side_code: str,
    epoch_s: int,
) -> str:
    """Build deterministic order key using only [A-Za-z0-9_-] so key + '-<attempt>' <= 36 chars."""
    coin = _coin_code(symbol)
    if purpose == "drill":
        return f"drill-{coin}-{side_code}-{int(epoch_s)}"
    short = _short_entry(entry_id)
    return f"v5-{short}-{coin}-{side_code}-{int(epoch_s)}"


def format_client_order_id(base_key: str, attempt: int) -> str:
    cid = f"{base_key}-{int(attempt)}"
    if len(cid) > 36:
        raise ValueError(f"Generated clientOrderId exceeds 36 chars: {cid!r}")
    return cid


def _prune_attempt_counts(attempts: dict[str, int]) -> dict[str, int]:
    if len(attempts) <= MAX_ATTEMPT_KEYS:
        return attempts
    # dict preserves insertion order; keep the most recent entries.
    keys = list(attempts.keys())[-MAX_ATTEMPT_KEYS:]
    return {k: attempts[k] for k in keys}


def _find_registry_entry(registry: dict[str, Any], entry_id: str) -> dict[str, Any]:
    for entry in registry["entries"]:
        if str(entry["id"]) == entry_id:
            return entry
    raise ValueError(f"Strategy entry {entry_id!r} not found in registry")


def compute_entry_targets(
    registry: dict[str, Any],
    entry_id: str,
    candles: Mapping[str, pd.DataFrame],
    symbols: Sequence[str],
) -> dict[str, int]:
    """Compute target 0/1 positions for ONE registered entry only (avoids slow entries like ml_v3)."""
    entry = _find_registry_entry(registry, entry_id)
    strategy = str(entry["strategy"])
    params = dict(entry.get("params") or {})
    strategy_fn = STRATEGIES[strategy]
    targets: dict[str, int] = {}
    for sym in symbols:
        df = candles[sym]
        series = strategy_fn(df, **params)
        if series.empty:
            raise ValueError(f"Strategy {entry_id!r} returned empty signal for {sym}")
        val = int(series.iloc[-1])
        if val not in (0, 1):
            raise ValueError(f"Expected 0/1 target for {sym}, got {val!r}")
        targets[sym] = val
    return targets


def _load_killswitch(
    state: dict[str, Any],
    cfg: BotConfig,
    journal: Journal,
    now_iso: str,
) -> KillSwitch:
    saved = dict(state["kill_switch"])
    new_cfg = asdict(cfg.kill_switch)
    old_cfg = saved.get("cfg")
    if old_cfg != new_cfg:
        journal.write(
            "kill_switch_config_changed",
            now_iso,
            old_cfg=old_cfg,
            new_cfg=new_cfg,
        )
    saved["cfg"] = new_cfg
    return KillSwitch.from_dict(saved)


def _sync_state_and_save(
    cfg: BotConfig,
    state: dict[str, Any],
    ledger: Ledger,
    ks: KillSwitch,
    exchange: Exchange,
    *,
    secrets: Sequence[str] = (),
) -> None:
    state["ledger"] = ledger.to_dict()
    state["kill_switch"] = ks.to_dict()
    state["attempt_counts"] = _prune_attempt_counts(state.get("attempt_counts") or {})
    if isinstance(exchange, DryRunExchange):
        state["paper_account"] = exchange.export_paper_state()
    save_state(cfg.state_path, state, secrets=secrets)


def _record_skip(
    *,
    state: dict[str, Any],
    ks: KillSwitch,
    cfg: BotConfig,
    journal: Journal,
    notifier: Notifier,
    now: datetime,
    reason: str,
) -> dict[str, Any]:
    now_iso = now.isoformat()
    if state.get("first_skip_utc") is None:
        state["first_skip_utc"] = now_iso
    else:
        # A long gap between skips means the machine was off: that time is not "continuous skipping".
        gap = now - _parse_utc(state.get("last_skip_utc") or state["first_skip_utc"])
        if gap > timedelta(hours=cfg.safety.downtime_alert_hours):
            state["first_skip_utc"] = (_parse_utc(state["first_skip_utc"]) + gap).isoformat()
    state["last_skip_utc"] = now_iso
    first_skip = _parse_utc(state["first_skip_utc"])
    skip_hours = (now - first_skip).total_seconds() / 3600.0
    journal.write(
        "round_skipped",
        now_iso,
        reason=reason,
        first_skip_utc=state["first_skip_utc"],
        skip_hours=round(skip_hours, 4),
    )
    faulted = False
    if skip_hours > cfg.safety.skip_fault_hours:
        fault_reason = (
            f"skipped_too_long: {reason} ({skip_hours:.2f}h > {cfg.safety.skip_fault_hours}h)"
        )
        was_fault = ks.fault is not None
        ks.report_fault(fault_reason)
        faulted = True
        if not was_fault:
            journal.write("fault_latched", now_iso, reason=fault_reason)
            notifier.send(f"Bot fault latched: {fault_reason}", level="ERROR")
    return {
        "status": "skipped",
        "reason": reason,
        "skip_hours": skip_hours,
        "faulted": faulted,
    }


def _apply_rate_limit(
    *,
    state: dict[str, Any],
    exc: RateLimitError,
    journal: Journal,
    notifier: Notifier,
    now: datetime,
) -> int:
    streak = int(state.get("backoff_streak", 0))
    if exc.retry_after_s is not None and exc.retry_after_s > 0:
        wait_s = min(int(exc.retry_after_s), MAX_BACKOFF_S)
    else:
        wait_s = min(BASE_BACKOFF_S * (2 ** streak), MAX_BACKOFF_S)
    state["backoff_streak"] = streak + 1
    until = now + timedelta(seconds=wait_s)
    state["backoff_until_utc"] = until.isoformat()
    journal.write(
        "rate_limited",
        now.isoformat(),
        status_code=exc.status_code,
        retry_after_s=exc.retry_after_s,
        backoff_s=wait_s,
        backoff_until_utc=state["backoff_until_utc"],
    )
    if exc.status_code == 418:
        notifier.send(
            f"Binance IP ban (HTTP 418); backing off for {wait_s}s until {until.isoformat()}",
            level="ERROR",
        )
    return wait_s


def _latch_fault(
    ks: KillSwitch,
    reason: str,
    journal: Journal,
    notifier: Notifier,
    now_iso: str,
    **extra: Any,
) -> None:
    already = ks.fault is not None
    ks.report_fault(reason)
    journal.write("fault_latched", now_iso, reason=reason, already_faulted=already, **extra)
    if not already:
        notifier.send(f"Bot fault latched: {reason}", level="ERROR")


def _compute_measurements(
    *,
    side: str,
    executed_qty: Decimal,
    cumm_quote: Decimal,
    transact_time_ms: int | None,
    bar_close_time_ms: int | None,
    bar_open_price: Decimal | None,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if transact_time_ms is not None and bar_close_time_ms is not None:
        out["latency_s"] = round((transact_time_ms - bar_close_time_ms) / 1000.0, 3)
    if executed_qty > 0:
        avg_price = cumm_quote / executed_qty
        out["avg_fill_price"] = dec_str(avg_price)
        if bar_open_price is not None and bar_open_price > 0:
            if side.upper() == "BUY":
                slip = (avg_price - bar_open_price) / bar_open_price
            else:
                slip = (bar_open_price - avg_price) / bar_open_price
            out["adverse_slippage"] = dec_str(slip)
    return out


def _add_daily_buy(
    state: dict[str, Any],
    quote_usdt: Decimal,
    *,
    now: datetime,
    transact_time_ms: int | None = None,
) -> None:
    today = now.strftime("%Y-%m-%d")
    if state.get("daily_buy_utc_date") != today:
        state["daily_buy_utc_date"] = today
        state["daily_buy_usdt"] = "0"
    if transact_time_ms is not None:
        order_day = datetime.fromtimestamp(transact_time_ms / 1000.0, tz=timezone.utc).strftime(
            "%Y-%m-%d"
        )
        if order_day != today:
            return
    cur = Decimal(str(state.get("daily_buy_usdt", "0")))
    state["daily_buy_usdt"] = dec_str(cur + quote_usdt)


# _send_order outcomes where nothing traded: the position is not where the strategy wants it.
FAILED_ORDER_OUTCOMES = frozenset(
    {"rejected", "no_fill", "fault", "not_found_deferred", "rate_limited", "timestamp_skip"}
)


def _book_terminal_order(
    *,
    order: OrderResult,
    pending: dict[str, Any],
    exchange: Exchange,
    ledger: Ledger,
    ks: KillSwitch,
    state: dict[str, Any],
    journal: Journal,
    notifier: Notifier,
    now: datetime,
    recovered: bool,
) -> None:
    """Apply fills from a terminal order (calling my_trades if fills missing) and drop pending."""
    now_iso = now.isoformat()
    symbol = order.symbol
    base, quote = symbol_assets(symbol)
    purpose = str(pending["purpose"])
    bucket = "drill" if purpose == "drill" else "book"

    fills = list(order.fills)
    if order.executed_qty > 0 and not fills:
        fills = exchange.my_trades(symbol, order.order_id)

    acc = ledger.apply_fill(
        symbol=symbol,
        base_asset=base,
        quote_asset=quote,
        side=order.side,
        executed_qty=order.executed_qty,
        cummulative_quote_qty=order.cummulative_quote_qty,
        fills=fills,
        bucket=bucket,
    )

    if acc.applied and order.side.upper() == "BUY" and purpose == "strategy":
        _add_daily_buy(
            state,
            order.cummulative_quote_qty,
            now=now,
            transact_time_ms=order.transact_time_ms,
        )

    bar_open_px = (
        Decimal(str(pending["bar_open_price"]))
        if pending.get("bar_open_price") is not None
        else None
    )
    meas = _compute_measurements(
        side=order.side,
        executed_qty=order.executed_qty,
        cumm_quote=order.cummulative_quote_qty,
        transact_time_ms=order.transact_time_ms,
        bar_close_time_ms=pending.get("bar_close_time_ms"),
        bar_open_price=bar_open_px,
    )

    attempts = state.setdefault("attempt_counts", {})
    base_key = str(pending["base_key"])
    attempts[base_key] = max(int(attempts.get(base_key, 0)), int(pending["attempt"]) + 1)
    state["pending_order"] = None

    event_name = (
        "pending_order_recovered"
        if recovered
        else ("order_filled" if acc.applied else "order_terminal_no_fill")
    )
    journal.write(
        event_name,
        now_iso,
        symbol=symbol,
        side=order.side,
        purpose=purpose,
        client_order_id=order.client_order_id,
        order_id=order.order_id,
        status=order.status,
        orig_qty=order.orig_qty,
        executed_qty=order.executed_qty,
        cummulative_quote_qty=order.cummulative_quote_qty,
        commissions=acc.commissions,
        foreign_fees=acc.foreign_fees,
        partial=bool(acc.applied and order.orig_qty > 0 and order.executed_qty < order.orig_qty),
        **meas,
    )

    if acc.foreign_fees:
        _latch_fault(
            ks,
            f"foreign_fee_asset on {symbol}: { {k: dec_str(v) for k, v in acc.foreign_fees.items()} }",
            journal,
            notifier,
            now_iso,
            symbol=symbol,
            foreign_fees=acc.foreign_fees,
        )


def _send_order(
    *,
    cfg: BotConfig,
    exchange: Exchange,
    ledger: Ledger,
    ks: KillSwitch,
    state: dict[str, Any],
    journal: Journal,
    notifier: Notifier,
    now: datetime,
    symbol: str,
    side: str,
    purpose: str,
    side_code: str,
    epoch_s: int,
    sizing: OrderSizing,
    bar_open_price: Decimal | None,
    bar_close_time_ms: int | None,
    secrets: Sequence[str] = (),
) -> tuple[str, OrderResult | None]:
    """Send a single MARKET order with atomic pre-send persistence and timeout recovery.

    Returns (outcome, order_or_none) where outcome is one of:
    'filled', 'no_fill', 'pending', 'not_found_deferred', 'rejected',
    'rate_limited', 'timestamp_skip', 'fault'.
    """
    now_iso = now.isoformat()
    base_key = build_base_order_key(
        purpose=purpose,
        entry_id=cfg.strategy_entry,
        symbol=symbol,
        side_code=side_code,
        epoch_s=epoch_s,
    )
    attempts = state.setdefault("attempt_counts", {})
    attempt = int(attempts.get(base_key, 0))
    client_order_id = format_client_order_id(base_key, attempt)

    pending = {
        "client_order_id": client_order_id,
        "base_key": base_key,
        "attempt": attempt,
        "symbol": symbol,
        "side": side.upper(),
        "purpose": purpose,
        "bar_open_price": dec_str(bar_open_price) if bar_open_price is not None else None,
        "bar_close_time_ms": bar_close_time_ms,
        "requested_qty": dec_str(sizing.quantity) if sizing.quantity is not None else None,
        "requested_quote_qty": (
            dec_str(sizing.quote_order_qty) if sizing.quote_order_qty is not None else None
        ),
        "created_utc": now_iso,
        "non_terminal_rounds": 0,
    }
    state["pending_order"] = pending
    _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)

    journal.write(
        "order_sending",
        now_iso,
        symbol=symbol,
        side=side.upper(),
        purpose=purpose,
        client_order_id=client_order_id,
        quantity=sizing.quantity,
        quote_order_qty=sizing.quote_order_qty,
    )

    try:
        res = exchange.place_market_order(
            symbol=symbol,
            side=side.upper(),
            client_order_id=client_order_id,
            quantity=sizing.quantity,
            quote_qty=sizing.quote_order_qty,
        )
    except OrderRejectedError as exc:
        attempts[base_key] = attempt + 1
        state["pending_order"] = None
        journal.write(
            "order_rejected",
            now_iso,
            symbol=symbol,
            side=side.upper(),
            purpose=purpose,
            client_order_id=client_order_id,
            code=exc.code,
            error=exc.msg,
        )
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
        return "rejected", None
    except RateLimitError as exc:
        state["pending_order"] = None
        _apply_rate_limit(state=state, exc=exc, journal=journal, notifier=notifier, now=now)
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
        return "rate_limited", None
    except AuthError as exc:
        state["pending_order"] = None
        _latch_fault(ks, f"auth_error: {exc}", journal, notifier, now_iso)
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
        return "fault", None
    except TimestampError as exc:
        state["pending_order"] = None
        journal.write(
            "order_timestamp_error",
            now_iso,
            symbol=symbol,
            client_order_id=client_order_id,
            error=str(exc),
        )
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
        return "timestamp_skip", None
    except (NetworkTimeoutError, NetworkError) as exc:
        journal.write(
            "order_send_uncertain",
            now_iso,
            symbol=symbol,
            client_order_id=client_order_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        # Immediately check order state on the exchange; never blind-resend.
        try:
            queried = exchange.get_order(symbol, client_order_id)
        except OrderNotFoundError:
            # Keep pending_order in state; next round reconciles before any resend.
            journal.write(
                "order_not_found_after_timeout_deferred",
                now_iso,
                symbol=symbol,
                client_order_id=client_order_id,
            )
            _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
            return "not_found_deferred", None
        except AuthError as qexc:
            _latch_fault(ks, f"auth_error: {qexc}", journal, notifier, now_iso)
            _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
            return "fault", None
        except RateLimitError as qexc:
            _apply_rate_limit(state=state, exc=qexc, journal=journal, notifier=notifier, now=now)
            _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
            return "rate_limited", None
        except ExchangeError as qexc:
            _latch_fault(
                ks,
                f"order_state_unknown: {client_order_id} ({type(qexc).__name__})",
                journal,
                notifier,
                now_iso,
            )
            _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
            return "fault", None

        if queried.status in TERMINAL_ORDER_STATUSES:
            try:
                _book_terminal_order(
                    order=queried,
                    pending=pending,
                    exchange=exchange,
                    ledger=ledger,
                    ks=ks,
                    state=state,
                    journal=journal,
                    notifier=notifier,
                    now=now,
                    recovered=True,
                )
            except AuthError as mexc:
                _latch_fault(ks, f"auth_error: {mexc}", journal, notifier, now_iso)
                _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
                return "fault", None
            except ExchangeError as mexc:
                _latch_fault(
                    ks,
                    f"order_state_unknown: my_trades failed for {client_order_id} ({type(mexc).__name__})",
                    journal,
                    notifier,
                    now_iso,
                )
                _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
                return "fault", None
            _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
            return ("filled" if queried.executed_qty > 0 else "no_fill"), queried

        journal.write(
            "order_pending_non_terminal",
            now_iso,
            symbol=symbol,
            client_order_id=client_order_id,
            status=queried.status,
        )
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
        return "pending", queried

    # Normal response from place_market_order
    if res.status in TERMINAL_ORDER_STATUSES:
        try:
            _book_terminal_order(
                order=res,
                pending=pending,
                exchange=exchange,
                ledger=ledger,
                ks=ks,
                state=state,
                journal=journal,
                notifier=notifier,
                now=now,
                recovered=False,
            )
        except AuthError as mexc:
            _latch_fault(ks, f"auth_error: {mexc}", journal, notifier, now_iso)
            _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
            return "fault", None
        except ExchangeError as mexc:
            _latch_fault(
                ks,
                f"order_state_unknown: my_trades failed for {client_order_id} ({type(mexc).__name__})",
                journal,
                notifier,
                now_iso,
            )
            _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
            return "fault", None
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
        return ("filled" if res.executed_qty > 0 else "no_fill"), res

    journal.write(
        "order_pending_non_terminal",
        now_iso,
        symbol=symbol,
        client_order_id=client_order_id,
        status=res.status,
    )
    _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
    return "pending", res


# ---------------------------------------------------------------------------
# Main hourly round
# ---------------------------------------------------------------------------
def run_round(
    cfg: BotConfig,
    exchange: Exchange,
    *,
    notifier: Notifier | None = None,
    now_fn: Callable[[], datetime] | None = None,
    live_confirmed: bool = False,
    secrets: Sequence[str] = (),
    registry: dict[str, Any] | None = None,
    buy_sizer: Callable[[Decimal, Decimal, SymbolFilters], OrderSizing | None] = size_buy,
) -> dict[str, Any]:
    """Execute one hourly bot round (SPEC 22)."""
    verify_live_confirmation(cfg, live_confirmed)
    notif = NullNotifier() if notifier is None else notifier
    journal = Journal(cfg.journal_path, secrets=secrets)

    with ProcessLock(cfg.lock_path):
        now = _utc_now(now_fn)
        now_iso = now.isoformat()
        state = load_state(cfg.state_path)
        ledger = Ledger.from_dict(state["ledger"])
        if isinstance(exchange, DryRunExchange):
            exchange.load_paper_state(state.get("paper_account"))
        ks = _load_killswitch(state, cfg, journal, now_iso)

        # Restart-after-crash & downtime alerts
        if state.get("running"):
            journal.write("restart_after_crash", now_iso)
            notif.send("Bot restarted after a crash (previous round did not finish cleanly)", level="WARN")

        last_done = state.get("last_completed_utc")
        if last_done is not None:
            elapsed_h = (now - _parse_utc(last_done)).total_seconds() / 3600.0
            if elapsed_h > cfg.safety.downtime_alert_hours and not state.get("downtime_alerted", False):
                journal.write("downtime_detected", now_iso, elapsed_hours=round(elapsed_h, 3))
                notif.send(
                    f"Bot resumed after {elapsed_h:.1f}h since last completed round "
                    f"(> {cfg.safety.downtime_alert_hours}h)",
                    level="WARN",
                )
                state["downtime_alerted"] = True

        # Persist running=True before any exchange interaction so an abrupt crash is detectable.
        state["running"] = True
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)

        def _finish(result: dict[str, Any]) -> dict[str, Any]:
            state["running"] = False
            _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
            return result

        # Check rate-limit backoff before calling the exchange.
        backoff_until = state.get("backoff_until_utc")
        if backoff_until is not None and now < _parse_utc(backoff_until):
            res = _record_skip(
                state=state,
                ks=ks,
                cfg=cfg,
                journal=journal,
                notifier=notif,
                now=now,
                reason=f"rate_limit_backoff_until:{backoff_until}",
            )
            return _finish(res)

        # Step 2: Clock skew check
        try:
            server_ms = exchange.server_time_ms()
        except AuthError as exc:
            _latch_fault(ks, f"auth_error: {exc}", journal, notif, now_iso)
            return _finish({"status": "fault", "reason": "auth_error"})
        except RateLimitError as exc:
            _apply_rate_limit(state=state, exc=exc, journal=journal, notifier=notif, now=now)
            res = _record_skip(
                state=state, ks=ks, cfg=cfg, journal=journal, notifier=notif, now=now, reason="rate_limited"
            )
            return _finish(res)
        except TimestampError:
            res = _record_skip(
                state=state, ks=ks, cfg=cfg, journal=journal, notifier=notif, now=now, reason="timestamp_error_1021"
            )
            return _finish(res)
        except ExchangeError as exc:
            res = _record_skip(
                state=state,
                ks=ks,
                cfg=cfg,
                journal=journal,
                notifier=notif,
                now=now,
                reason=f"exchange_error_server_time:{type(exc).__name__}",
            )
            return _finish(res)

        local_ms = int(now.timestamp() * 1000)
        skew_s = abs(server_ms - local_ms) / 1000.0
        if skew_s > cfg.safety.clock_skew_max_s:
            res = _record_skip(
                state=state,
                ks=ks,
                cfg=cfg,
                journal=journal,
                notifier=notif,
                now=now,
                reason=f"clock_skew:{skew_s:.3f}s>{cfg.safety.clock_skew_max_s}s",
            )
            return _finish(res)

        # Step 3: Resolve any pending order from a prior crash/timeout/non-terminal state
        pending_not_found: dict[str, Any] | None = None
        active_pending_cid: str | None = None
        non_terminal_symbol: str | None = None
        pending_adjustments: dict[str, Decimal] | None = None

        pending = state.get("pending_order")
        if pending is not None:
            p_sym = str(pending["symbol"])
            p_cid = str(pending["client_order_id"])
            try:
                queried = exchange.get_order(p_sym, p_cid)
            except OrderNotFoundError:
                pending_not_found = pending
                journal.write(
                    "pending_order_not_found_awaiting_reconcile",
                    now_iso,
                    symbol=p_sym,
                    client_order_id=p_cid,
                )
            except AuthError as exc:
                _latch_fault(ks, f"auth_error: {exc}", journal, notif, now_iso)
                return _finish({"status": "fault", "reason": "auth_error"})
            except TimestampError:
                res = _record_skip(
                    state=state, ks=ks, cfg=cfg, journal=journal, notifier=notif, now=now, reason="timestamp_error_1021"
                )
                return _finish(res)
            except RateLimitError as exc:
                _apply_rate_limit(state=state, exc=exc, journal=journal, notifier=notif, now=now)
                res = _record_skip(
                    state=state, ks=ks, cfg=cfg, journal=journal, notifier=notif, now=now, reason="rate_limited"
                )
                return _finish(res)
            except ExchangeError as exc:
                _latch_fault(
                    ks,
                    f"order_state_unknown: {p_cid} ({type(exc).__name__})",
                    journal,
                    notif,
                    now_iso,
                )
                return _finish({"status": "fault", "reason": "order_state_unknown"})
            else:
                if queried.status in TERMINAL_ORDER_STATUSES:
                    try:
                        _book_terminal_order(
                            order=queried,
                            pending=pending,
                            exchange=exchange,
                            ledger=ledger,
                            ks=ks,
                            state=state,
                            journal=journal,
                            notifier=notif,
                            now=now,
                            recovered=True,
                        )
                    except AuthError as exc:
                        _latch_fault(ks, f"auth_error: {exc}", journal, notif, now_iso)
                        return _finish({"status": "fault", "reason": "auth_error"})
                    except ExchangeError as exc:
                        _latch_fault(
                            ks,
                            f"order_state_unknown: my_trades failed for {p_cid} ({type(exc).__name__})",
                            journal,
                            notif,
                            now_iso,
                        )
                        return _finish({"status": "fault", "reason": "order_state_unknown"})
                    _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
                else:
                    # Non-terminal (NEW / PARTIALLY_FILLED): keep pending, block new orders on this coin.
                    rounds_seen = int(pending.get("non_terminal_rounds", 0)) + 1
                    pending["non_terminal_rounds"] = rounds_seen
                    active_pending_cid = p_cid
                    non_terminal_symbol = p_sym
                    if queried.executed_qty > 0:
                        base_a, quote_a = symbol_assets(p_sym)
                        if queried.side.upper() == "BUY":
                            pending_adjustments = {
                                base_a: queried.executed_qty,
                                quote_a: -queried.cummulative_quote_qty,
                            }
                        else:
                            pending_adjustments = {
                                base_a: -queried.executed_qty,
                                quote_a: queried.cummulative_quote_qty,
                            }
                    journal.write(
                        "pending_order_still_open",
                        now_iso,
                        symbol=p_sym,
                        client_order_id=p_cid,
                        status=queried.status,
                        non_terminal_rounds=rounds_seen,
                    )
                    if rounds_seen >= cfg.safety.pending_max_rounds:
                        _latch_fault(
                            ks,
                            f"order_stuck_non_terminal: {p_cid} status={queried.status} rounds={rounds_seen}",
                            journal,
                            notif,
                            now_iso,
                        )
                    _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)

        # Step 4: Reconcile balances & open orders (BEFORE kill-switch step!)
        neg_issues = ledger.has_negative_books()
        if neg_issues:
            _latch_fault(
                ks,
                f"ledger_negative_balance: {', '.join(neg_issues)}",
                journal,
                notif,
                now_iso,
                issues=neg_issues,
            )
            return _finish({"status": "fault", "reason": "ledger_negative_balance"})

        try:
            actual_balances = exchange.balances()
            unexpected_open: list[dict[str, Any]] = []
            for sym in cfg.symbols:
                for oo in exchange.open_orders(sym):
                    if oo.client_order_id != active_pending_cid:
                        unexpected_open.append(
                            {
                                "symbol": oo.symbol,
                                "order_id": oo.order_id,
                                "client_order_id": oo.client_order_id,
                                "side": oo.side,
                                "status": oo.status,
                            }
                        )
        except AuthError as exc:
            _latch_fault(ks, f"auth_error: {exc}", journal, notif, now_iso)
            return _finish({"status": "fault", "reason": "auth_error"})
        except TimestampError:
            res = _record_skip(
                state=state, ks=ks, cfg=cfg, journal=journal, notifier=notif, now=now, reason="timestamp_error_1021"
            )
            return _finish(res)
        except RateLimitError as exc:
            _apply_rate_limit(state=state, exc=exc, journal=journal, notifier=notif, now=now)
            res = _record_skip(
                state=state, ks=ks, cfg=cfg, journal=journal, notifier=notif, now=now, reason="rate_limited"
            )
            return _finish(res)
        except ExchangeError as exc:
            res = _record_skip(
                state=state,
                ks=ks,
                cfg=cfg,
                journal=journal,
                notifier=notif,
                now=now,
                reason=f"exchange_error_reconcile:{type(exc).__name__}",
            )
            return _finish(res)

        mismatches = ledger.reconcile(
            actual_balances, cfg.reconcile, pending_adjustments=pending_adjustments
        )
        if mismatches or unexpected_open:
            parts: list[str] = []
            if mismatches:
                parts.append(f"balance_mismatches={len(mismatches)}")
            if unexpected_open:
                parts.append(f"unexpected_open_orders={len(unexpected_open)}")
            reason = f"reconcile_mismatch: {', '.join(parts)}"
            journal.write(
                "reconcile_mismatch",
                now_iso,
                mismatches=mismatches,
                unexpected_open_orders=unexpected_open,
            )
            _latch_fault(ks, reason, journal, notif, now_iso)
            # Abort BEFORE kill-switch step so bogus books never move peak/day baseline.
            return _finish(
                {
                    "status": "fault",
                    "reason": "reconcile_mismatch",
                    "mismatches": mismatches,
                    "unexpected_open_orders": unexpected_open,
                }
            )

        reconcile_passed = True
        if pending_not_found is not None:
            # Reconcile passed, confirming the unfound order never happened (not a Testnet reset).
            # Drop pending without incrementing attempt_counts so the same deterministic ID can be reused.
            state["pending_order"] = None
            journal.write(
                "pending_order_not_found_cleared",
                now_iso,
                symbol=pending_not_found["symbol"],
                client_order_id=pending_not_found["client_order_id"],
            )
            _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)

        # Step 5: Forward candles freshness/integrity + trading exchange klines & price sanity
        reg = forward.load_registry(cfg.registry_path) if registry is None else registry
        interval = str(reg["market"]["interval"])
        step_td = timeframe.interval_timedelta(interval)
        step_s = int(step_td.total_seconds())
        floored_s = (int(now.timestamp()) // step_s) * step_s
        expected_bar_open = pd.Timestamp(floored_s - step_s, unit="s", tz="UTC")

        candles: dict[str, pd.DataFrame] = {}
        for sym in cfg.symbols:
            try:
                df = forward.load_forward_candles(cfg.forward_dir, sym, interval)
            except (FileNotFoundError, ValueError, OSError) as exc:
                res = _record_skip(
                    state=state,
                    ks=ks,
                    cfg=cfg,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    reason=f"forward_data_invalid:{sym}:{type(exc).__name__}",
                )
                return _finish(res)
            if df.empty or df.index[-1] != expected_bar_open:
                last_str = "empty" if df.empty else df.index[-1].isoformat()
                res = _record_skip(
                    state=state,
                    ks=ks,
                    cfg=cfg,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    reason=f"forward_data_stale:{sym}:last={last_str}!=expected={expected_bar_open.isoformat()}",
                )
                return _finish(res)
            if df.iloc[-1][["open", "high", "low", "close", "volume"]].isna().any():
                res = _record_skip(
                    state=state,
                    ks=ks,
                    cfg=cfg,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    reason=f"forward_data_nan:{sym}",
                )
                return _finish(res)
            if "filled" in df.columns and bool(df["filled"].iloc[-1]):
                res = _record_skip(
                    state=state,
                    ks=ks,
                    cfg=cfg,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    reason=f"forward_data_filled:{sym}:{expected_bar_open.isoformat()}",
                )
                return _finish(res)
            candles[sym] = df

        tickers: dict[str, Decimal] = {}
        trading_closes: dict[str, Decimal] = {}
        bar_open_prices: dict[str, Decimal] = {}
        just_closed_klines: dict[str, Kline] = {}

        for sym in cfg.symbols:
            try:
                ticker = exchange.ticker_price(sym)
                krows = exchange.klines(sym, interval, limit=2)
            except AuthError as exc:
                _latch_fault(ks, f"auth_error: {exc}", journal, notif, now_iso)
                return _finish({"status": "fault", "reason": "auth_error"})
            except TimestampError:
                res = _record_skip(
                    state=state, ks=ks, cfg=cfg, journal=journal, notifier=notif, now=now, reason="timestamp_error_1021"
                )
                return _finish(res)
            except RateLimitError as exc:
                _apply_rate_limit(state=state, exc=exc, journal=journal, notifier=notif, now=now)
                res = _record_skip(
                    state=state, ks=ks, cfg=cfg, journal=journal, notifier=notif, now=now, reason="rate_limited"
                )
                return _finish(res)
            except ExchangeError as exc:
                res = _record_skip(
                    state=state,
                    ks=ks,
                    cfg=cfg,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    reason=f"exchange_market_data_error:{sym}:{type(exc).__name__}",
                )
                return _finish(res)

            closed = [k for k in krows if k.close_time_ms < server_ms]
            if not closed:
                res = _record_skip(
                    state=state,
                    ks=ks,
                    cfg=cfg,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    reason=f"exchange_no_closed_kline:{sym}",
                )
                return _finish(res)
            jc = closed[-1]
            jc_open_ts = pd.Timestamp(jc.open_time_ms, unit="ms", tz="UTC")
            if jc_open_ts != expected_bar_open:
                res = _record_skip(
                    state=state,
                    ks=ks,
                    cfg=cfg,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    reason=f"exchange_kline_stale:{sym}:{jc_open_ts.isoformat()}!={expected_bar_open.isoformat()}",
                )
                return _finish(res)
            if ticker <= 0 or jc.close <= 0:
                res = _record_skip(
                    state=state,
                    ks=ks,
                    cfg=cfg,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    reason=f"invalid_price:{sym}",
                )
                return _finish(res)

            dev = abs(ticker - jc.close) / jc.close
            if dev > cfg.safety.price_dev_max:
                res = _record_skip(
                    state=state,
                    ks=ks,
                    cfg=cfg,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    reason=f"price_deviation:{sym}:{dec_str(dev)}>{dec_str(cfg.safety.price_dev_max)}",
                )
                return _finish(res)

            if cfg.mode == "testnet":
                fwd_close = Decimal(str(candles[sym]["close"].iloc[-1]))
                if fwd_close > 0:
                    real_dev = abs(ticker - fwd_close) / fwd_close
                    journal.write(
                        "testnet_price_deviation",
                        now_iso,
                        symbol=sym,
                        testnet_ticker=ticker,
                        forward_close=fwd_close,
                        deviation=real_dev,
                    )

            open_bars = [k for k in krows if k.open_time_ms > jc.open_time_ms]
            tickers[sym] = ticker
            trading_closes[sym] = jc.close
            bar_open_prices[sym] = open_bars[0].open if open_bars else ticker
            just_closed_klines[sym] = jc

        # Step 6: Kill Switch (equity across strategy books at trading exchange bar close)
        equity_dec = ledger.total_equity(trading_closes)
        bar_ts = expected_bar_open
        bar_iso = bar_ts.isoformat()
        ks_events: list[str] = []
        if state.get("last_stepped_bar_utc") != bar_iso:
            st = ks.step(bar_ts, float(equity_dec))
            state["last_stepped_bar_utc"] = bar_iso
            ks_events = list(st.events)
            journal.write(
                "kill_switch_step",
                now_iso,
                bar_open_utc=bar_iso,
                equity=equity_dec,
                drawdown=round(st.drawdown, 6),
                daily_loss=round(st.daily_loss, 6),
                warn=st.warn,
                stop_new=st.stop_new,
                day_halt=st.day_halt,
                hard_stop=st.hard_stop,
                fault=st.fault,
                events=ks_events,
            )
            for ev in ks_events:
                lvl = "WARN" if ev == "warn" else "ERROR"
                notif.send(
                    f"Kill switch event '{ev}' at {bar_iso}: equity={dec_str(equity_dec)} "
                    f"dd={st.drawdown:.2%} daily_loss={st.daily_loss:.2%}",
                    level=lvl,
                )

        # Step 7: Compute signals for the single configured entry and place MARKET orders sequentially
        targets = compute_entry_targets(reg, cfg.strategy_entry, candles, cfg.symbols)
        journal.write(
            "signals_computed",
            now_iso,
            bar_open_utc=bar_iso,
            strategy_entry=cfg.strategy_entry,
            targets=targets,
        )

        today_utc = now.strftime("%Y-%m-%d")
        if state.get("daily_buy_utc_date") != today_utc:
            state["daily_buy_utc_date"] = today_utc
            state["daily_buy_usdt"] = "0"

        bar_epoch_s = int(bar_ts.timestamp())
        orders_sent: list[dict[str, Any]] = []
        rate_limited_this_round = False
        timestamp_skipped = False
        below_min_map = state.setdefault("last_below_min", {})

        for sym in cfg.symbols:
            if rate_limited_this_round or timestamp_skipped:
                break
            if sym == non_terminal_symbol:
                continue
            if state.get("pending_order") is not None:
                break

            # Fault handling (FINAL DECISIONS):
            # A latched fault forbids EVERY order EXCEPT tier-3 sell-all, and tier-3 sell-all
            # still requires this round's reconciliation to have passed.
            tier3_flatten = bool(ks.hard_stop and reconcile_passed)
            other_flatten = bool(ks.fault is None and ks.must_flatten() and reconcile_passed)
            do_flatten = tier3_flatten or other_flatten
            if ks.fault is not None and not tier3_flatten:
                break

            try:
                filters = exchange.exchange_filters(sym)
            except AuthError as exc:
                _latch_fault(ks, f"auth_error: {exc}", journal, notif, now_iso)
                break
            except RateLimitError as exc:
                _apply_rate_limit(state=state, exc=exc, journal=journal, notifier=notif, now=now)
                rate_limited_this_round = True
                break
            except TimestampError:
                timestamp_skipped = True
                break
            except ExchangeError as exc:
                journal.write(
                    "filters_fetch_error",
                    now_iso,
                    symbol=sym,
                    error=f"{type(exc).__name__}: {exc}",
                )
                continue

            book = ledger.books[sym]
            ticker = tickers[sym]
            bar_open_px = bar_open_prices[sym]
            bar_close_ms = just_closed_klines[sym].close_time_ms

            if do_flatten:
                if book.qty <= 0:
                    continue
                sizing = size_sell(book.qty, ticker, filters)
                if sizing is None:
                    dust_key = f"SELL:{book.qty}"
                    if below_min_map.get(sym) != dust_key:
                        below_min_map[sym] = dust_key
                        journal.write(
                            "order_below_min",
                            now_iso,
                            symbol=sym,
                            side="SELL",
                            purpose="flatten",
                            held_qty=book.qty,
                        )
                    continue
                outcome, ord_res = _send_order(
                    cfg=cfg,
                    exchange=exchange,
                    ledger=ledger,
                    ks=ks,
                    state=state,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    symbol=sym,
                    side="SELL",
                    purpose="flatten",
                    side_code="F",
                    epoch_s=bar_epoch_s,
                    sizing=sizing,
                    bar_open_price=bar_open_px,
                    bar_close_time_ms=bar_close_ms,
                    secrets=secrets,
                )
                orders_sent.append({"symbol": sym, "side": "SELL", "purpose": "flatten", "outcome": outcome})
                if outcome in FAILED_ORDER_OUTCOMES:
                    notif.send(
                        f"Tier-3 flatten sell failed for {sym} (outcome={outcome}); will retry next round",
                        level="ERROR",
                    )
                if outcome == "rate_limited":
                    rate_limited_this_round = True
                elif outcome == "timestamp_skip":
                    timestamp_skipped = True
                continue

            # Normal strategy execution (no fault, no flatten)
            target = targets[sym]
            allow_new = not (ks.stop_new or ks.day_halt or ks.hard_stop or ks.fault)

            if target == 0 and book.qty > 0:
                sizing = size_sell(book.qty, ticker, filters)
                if sizing is None:
                    dust_key = f"SELL:{book.qty}"
                    if below_min_map.get(sym) != dust_key:
                        below_min_map[sym] = dust_key
                        journal.write(
                            "order_below_min",
                            now_iso,
                            symbol=sym,
                            side="SELL",
                            purpose="strategy",
                            held_qty=book.qty,
                        )
                    continue
                outcome, _ = _send_order(
                    cfg=cfg,
                    exchange=exchange,
                    ledger=ledger,
                    ks=ks,
                    state=state,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    symbol=sym,
                    side="SELL",
                    purpose="strategy",
                    side_code="S",
                    epoch_s=bar_epoch_s,
                    sizing=sizing,
                    bar_open_price=bar_open_px,
                    bar_close_time_ms=bar_close_ms,
                    secrets=secrets,
                )
                orders_sent.append({"symbol": sym, "side": "SELL", "purpose": "strategy", "outcome": outcome})
                if outcome in FAILED_ORDER_OUTCOMES:
                    notif.send(
                        f"Strategy SELL failed for {sym} (outcome={outcome}); will retry next round "
                        "if still wanted and no fault is latched",
                        level="ERROR",
                    )
                if outcome == "rate_limited":
                    rate_limited_this_round = True
                elif outcome == "timestamp_skip":
                    timestamp_skipped = True
            elif target == 1 and allow_new and book.usdt > 0:
                # If already holding a position and only sub-minimum USDT dust remains, stay long silently.
                if (
                    book.qty > 0
                    and filters.apply_min_notional_to_market
                    and book.usdt < filters.min_notional
                ):
                    continue
                sizing = buy_sizer(book.usdt, ticker, filters)
                if sizing is None:
                    dust_key = f"BUY:{book.usdt}"
                    if below_min_map.get(sym) != dust_key:
                        below_min_map[sym] = dust_key
                        journal.write(
                            "order_below_min",
                            now_iso,
                            symbol=sym,
                            side="BUY",
                            purpose="strategy",
                            usdt=book.usdt,
                        )
                    continue

                quote_usdt = (
                    sizing.quote_order_qty
                    if sizing.quote_order_qty is not None
                    else sizing.est_notional
                )
                coin_val = book.value_usdt(ticker)
                total_eq = ledger.total_equity(tickers)
                daily_buy = Decimal(str(state.get("daily_buy_usdt", "0")))
                violation = check_buy_hard_limits(
                    quote_usdt=quote_usdt,
                    coin_ledger_value=coin_val,
                    daily_buy_usdt=daily_buy,
                    total_equity=total_eq,
                    limits=cfg.limits,
                )
                if violation is not None:
                    journal.write(
                        "hard_limit_violation",
                        now_iso,
                        symbol=sym,
                        quote_usdt=quote_usdt,
                        coin_ledger_value=coin_val,
                        daily_buy_usdt=daily_buy,
                        total_equity=total_eq,
                        reason=violation,
                    )
                    _latch_fault(ks, f"hard_limit_exceeded: {violation}", journal, notif, now_iso)
                    break

                outcome, _ = _send_order(
                    cfg=cfg,
                    exchange=exchange,
                    ledger=ledger,
                    ks=ks,
                    state=state,
                    journal=journal,
                    notifier=notif,
                    now=now,
                    symbol=sym,
                    side="BUY",
                    purpose="strategy",
                    side_code="B",
                    epoch_s=bar_epoch_s,
                    sizing=sizing,
                    bar_open_price=bar_open_px,
                    bar_close_time_ms=bar_close_ms,
                    secrets=secrets,
                )
                orders_sent.append({"symbol": sym, "side": "BUY", "purpose": "strategy", "outcome": outcome})
                if outcome in ("rejected", "no_fill"):
                    notif.send(
                        f"Strategy BUY failed for {sym} (outcome={outcome}); will retry next round "
                        "if still wanted and no fault is latched",
                        level="WARN",
                    )
                if outcome == "rate_limited":
                    rate_limited_this_round = True
                elif outcome == "timestamp_skip":
                    timestamp_skipped = True

        if timestamp_skipped:
            res = _record_skip(
                state=state,
                ks=ks,
                cfg=cfg,
                journal=journal,
                notifier=notif,
                now=now,
                reason="timestamp_error_1021",
            )
            return _finish(res)

        # Step 8: Complete round
        state["first_skip_utc"] = None
        state["last_completed_utc"] = now_iso
        state["downtime_alerted"] = False
        if not rate_limited_this_round:
            state["backoff_streak"] = 0
            state["backoff_until_utc"] = None

        journal.write(
            "round_completed",
            now_iso,
            bar_open_utc=bar_iso,
            equity=equity_dec,
            orders_sent=orders_sent,
            fault=ks.fault,
            hard_stop=ks.hard_stop,
        )
        return _finish(
            {
                "status": "ok",
                "bar_open_utc": bar_iso,
                "equity": dec_str(equity_dec),
                "targets": targets,
                "orders_sent": orders_sent,
                "kill_switch_events": ks_events,
                "fault": ks.fault,
            }
        )


# ---------------------------------------------------------------------------
# Manual commands (all journaled)
# ---------------------------------------------------------------------------
def cmd_init(
    cfg: BotConfig,
    exchange: Exchange,
    *,
    notifier: Notifier | None = None,
    now_fn: Callable[[], datetime] | None = None,
    live_confirmed: bool = False,
    secrets: Sequence[str] = (),
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Initialize bot state, baselines, and strategy books (refuses if state exists)."""
    verify_live_confirmation(cfg, live_confirmed)
    journal = Journal(cfg.journal_path, secrets=secrets)

    with ProcessLock(cfg.lock_path):
        if cfg.state_path.exists():
            raise FileExistsError(
                f"Bot state already exists at {cfg.state_path}; refusing to overwrite."
            )

        reg = forward.load_registry(cfg.registry_path) if registry is None else registry
        _find_registry_entry(reg, cfg.strategy_entry)
        reg_symbols = set(reg["market"]["symbols"])
        missing_syms = [s for s in cfg.symbols if s not in reg_symbols]
        if missing_syms:
            raise ValueError(f"Configured symbols not in registry: {missing_syms}")

        now = _utc_now(now_fn)
        now_iso = now.isoformat()
        total_budget = cfg.total_budget_usdt

        if isinstance(exchange, DryRunExchange) and not exchange.paper_balances:
            exchange.seed_balances({"USDT": total_budget})

        actual_balances = exchange.balances()
        try:
            ledger = Ledger.initialize(cfg.symbols, cfg.budget_usdt_per_coin, actual_balances)
        except ValueError as exc:
            raise InsufficientBalanceError(str(exc)) from exc

        ks = KillSwitch(cfg.kill_switch, float(total_budget))
        state: dict[str, Any] = {
            "version": 1,
            "mode": cfg.mode,
            "strategy_entry": cfg.strategy_entry,
            "symbols": list(cfg.symbols),
            "budget_usdt_per_coin": dec_str(cfg.budget_usdt_per_coin),
            "running": False,
            "last_completed_utc": None,
            "downtime_alerted": False,
            "last_stepped_bar_utc": None,
            "first_skip_utc": None,
            "backoff_until_utc": None,
            "backoff_streak": 0,
            "daily_buy_utc_date": now.strftime("%Y-%m-%d"),
            "daily_buy_usdt": "0",
            "attempt_counts": {},
            "pending_order": None,
            "last_below_min": {},
            "ledger": ledger.to_dict(),
            "kill_switch": ks.to_dict(),
            "paper_account": (
                exchange.export_paper_state() if isinstance(exchange, DryRunExchange) else None
            ),
        }
        save_state(cfg.state_path, state, secrets=secrets)
        journal.write(
            "manual_init",
            now_iso,
            mode=cfg.mode,
            symbols=list(cfg.symbols),
            total_budget=total_budget,
            baselines=ledger.baselines,
        )
        return {
            "status": "initialized",
            "mode": cfg.mode,
            "total_budget": dec_str(total_budget),
            "baselines": {k: dec_str(v) for k, v in ledger.baselines.items()},
        }


def cmd_status(cfg: BotConfig) -> dict[str, Any]:
    """Return current persisted bot status without modifying state or calling the exchange."""
    if not cfg.state_path.exists():
        return {"initialized": False, "state_path": str(cfg.state_path)}
    state = load_state(cfg.state_path)
    ks = state.get("kill_switch") or {}
    return {
        "initialized": True,
        "mode": state.get("mode"),
        "strategy_entry": state.get("strategy_entry"),
        "running": bool(state.get("running", False)),
        "last_completed_utc": state.get("last_completed_utc"),
        "last_stepped_bar_utc": state.get("last_stepped_bar_utc"),
        "first_skip_utc": state.get("first_skip_utc"),
        "backoff_until_utc": state.get("backoff_until_utc"),
        "pending_order": state.get("pending_order"),
        "daily_buy_utc_date": state.get("daily_buy_utc_date"),
        "daily_buy_usdt": state.get("daily_buy_usdt"),
        "kill_switch": {
            "peak": ks.get("peak"),
            "last_equity": ks.get("last_equity"),
            "warn": ks.get("warn"),
            "stop_new": ks.get("stop_new"),
            "day_halt": ks.get("day_halt"),
            "hard_stop": ks.get("hard_stop"),
            "fault": ks.get("fault"),
        },
        "ledger": state.get("ledger"),
    }


def _compute_current_equity_from_exchange(
    cfg: BotConfig,
    ledger: Ledger,
    exchange: Exchange,
) -> Decimal:
    prices: dict[str, Decimal] = {}
    for sym in cfg.symbols:
        try:
            px = exchange.ticker_price(sym)
        except Exception as exc:
            raise RuntimeError(
                f"Cannot compute current equity: failed to fetch ticker for {sym}"
            ) from exc
        if px <= 0:
            raise ValueError(f"Invalid ticker price for {sym}: {px}")
        prices[sym] = px
    eq = ledger.total_equity(prices)
    if eq <= 0:
        raise ValueError(f"Computed current equity must be positive, got {dec_str(eq)}")
    return eq


def cmd_clear_fault(
    cfg: BotConfig,
    exchange: Exchange,
    *,
    now_fn: Callable[[], datetime] | None = None,
    live_confirmed: bool = False,
    secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Manually clear tier-4 fault only (keeps peak and tier 1b/2/3 latches)."""
    verify_live_confirmation(cfg, live_confirmed)
    journal = Journal(cfg.journal_path, secrets=secrets)
    with ProcessLock(cfg.lock_path):
        now = _utc_now(now_fn)
        now_iso = now.isoformat()
        state = load_state(cfg.state_path)
        ledger = Ledger.from_dict(state["ledger"])
        if isinstance(exchange, DryRunExchange):
            exchange.load_paper_state(state.get("paper_account"))
        ks = _load_killswitch(state, cfg, journal, now_iso)

        equity = _compute_current_equity_from_exchange(cfg, ledger, exchange)
        prev_fault = ks.fault
        cleared = ks.clear_fault(float(equity))
        if cleared:
            state["first_skip_utc"] = None
            state["backoff_until_utc"] = None
            state["backoff_streak"] = 0
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
        journal.write(
            "manual_clear_fault",
            now_iso,
            cleared=cleared,
            previous_fault=prev_fault,
            equity=equity,
        )
        return {"cleared": cleared, "previous_fault": prev_fault, "equity": dec_str(equity)}


def cmd_rearm(
    cfg: BotConfig,
    exchange: Exchange,
    *,
    now_fn: Callable[[], datetime] | None = None,
    live_confirmed: bool = False,
    secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Manually clear every kill-switch latch and restart peak at current equity."""
    verify_live_confirmation(cfg, live_confirmed)
    journal = Journal(cfg.journal_path, secrets=secrets)
    with ProcessLock(cfg.lock_path):
        now = _utc_now(now_fn)
        now_iso = now.isoformat()
        state = load_state(cfg.state_path)
        ledger = Ledger.from_dict(state["ledger"])
        if isinstance(exchange, DryRunExchange):
            exchange.load_paper_state(state.get("paper_account"))
        ks = _load_killswitch(state, cfg, journal, now_iso)

        equity = _compute_current_equity_from_exchange(cfg, ledger, exchange)
        ks.rearm(float(equity))
        state["first_skip_utc"] = None
        state["backoff_until_utc"] = None
        state["backoff_streak"] = 0
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
        journal.write("manual_rearm", now_iso, equity=equity)
        return {"rearmed": True, "equity": dec_str(equity)}


def cmd_reset_books(
    cfg: BotConfig,
    exchange: Exchange,
    *,
    now_fn: Callable[[], datetime] | None = None,
    secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Re-record baselines and reset strategy books after a Testnet reset (forbidden in live)."""
    if cfg.mode == "live":
        raise PermissionError("reset-books is forbidden in live mode")
    journal = Journal(cfg.journal_path, secrets=secrets)
    with ProcessLock(cfg.lock_path):
        now = _utc_now(now_fn)
        now_iso = now.isoformat()
        state = load_state(cfg.state_path)
        ks = _load_killswitch(state, cfg, journal, now_iso)

        if isinstance(exchange, DryRunExchange):
            exchange.seed_balances({"USDT": cfg.total_budget_usdt})

        actual_balances = exchange.balances()
        try:
            ledger = Ledger.initialize(cfg.symbols, cfg.budget_usdt_per_coin, actual_balances)
        except ValueError as exc:
            raise InsufficientBalanceError(str(exc)) from exc

        state["pending_order"] = None
        state["daily_buy_utc_date"] = now.strftime("%Y-%m-%d")
        state["daily_buy_usdt"] = "0"
        state["first_skip_utc"] = None
        # Require explicit manual rearm after reset-books.
        if ks.fault is None:
            ks.report_fault("reset_books_requires_rearm")
        _sync_state_and_save(cfg, state, ledger, ks, exchange, secrets=secrets)
        journal.write(
            "manual_reset_books",
            now_iso,
            mode=cfg.mode,
            baselines=ledger.baselines,
            requires_rearm=True,
        )
        return {
            "status": "books_reset",
            "requires_rearm": True,
            "baselines": {k: dec_str(v) for k, v in ledger.baselines.items()},
        }


def cmd_drill(
    cfg: BotConfig,
    exchange: Exchange,
    *,
    side: str,
    symbol: str,
    usdt_amount: Decimal,
    notifier: Notifier | None = None,
    now_fn: Callable[[], datetime] | None = None,
    secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """Execute a small drill order through the same send procedure into the separate drill bucket."""
    if cfg.mode == "live":
        raise PermissionError("drill is forbidden in live mode")
    side_u = side.upper()
    if side_u not in ("BUY", "SELL"):
        raise ValueError(f"drill side must be 'buy' or 'sell', got {side!r}")
    sym_u = symbol.upper()
    if sym_u not in cfg.symbols:
        raise ValueError(f"drill symbol {sym_u!r} not in configured symbols {cfg.symbols}")
    if not usdt_amount.is_finite() or usdt_amount <= 0:
        raise ValueError(f"drill usdt amount must be positive, got {usdt_amount!r}")

    notif = NullNotifier() if notifier is None else notifier
    journal = Journal(cfg.journal_path, secrets=secrets)

    with ProcessLock(cfg.lock_path):
        now = _utc_now(now_fn)
        now_iso = now.isoformat()
        state = load_state(cfg.state_path)
        if state.get("pending_order") is not None:
            raise RuntimeError("Cannot run drill while another pending_order exists")
        ledger = Ledger.from_dict(state["ledger"])
        if isinstance(exchange, DryRunExchange):
            exchange.load_paper_state(state.get("paper_account"))
        ks = _load_killswitch(state, cfg, journal, now_iso)
        if ks.fault is not None or ks.hard_stop or (side_u == "BUY" and (ks.stop_new or ks.day_halt)):
            raise RuntimeError("Cannot run drill: kill switch is blocking orders")

        filters = exchange.exchange_filters(sym_u)
        ticker = exchange.ticker_price(sym_u)
        if side_u == "BUY":
            sizing = size_buy(usdt_amount, ticker, filters)
        else:
            base = filters.base_asset
            target_qty = usdt_amount / ticker
            drill_held = ledger.drill.get(base, Decimal("0"))
            if drill_held <= 0:
                raise ValueError(f"no drill-bought {base} to sell")
            sizing = size_sell(min(target_qty, drill_held), ticker, filters)
        if sizing is None:
            raise ValueError(f"Drill order for {sym_u} is below exchange minimum filters")

        if side_u == "BUY":
            # Strategy cash is off limits: a drill may only spend USDT beyond the books.
            usdt_bal = exchange.balances().get("USDT")
            reserved = sum((b.usdt for b in ledger.books.values()), Decimal("0"))
            spare = (usdt_bal.free if usdt_bal is not None else Decimal("0")) - reserved
            if spare < usdt_amount:
                if not isinstance(exchange, DryRunExchange):
                    raise ValueError(f"Not enough spare USDT for drill: {dec_str(spare)} < {usdt_amount}")
                # The paper wallet starts with exactly the strategy budget, so add paper cash for the drill.
                top_up = usdt_amount - spare
                exchange.paper_balances["USDT"] += top_up
                ledger.baselines["USDT"] += top_up

        outcome, ord_res = _send_order(
            cfg=cfg,
            exchange=exchange,
            ledger=ledger,
            ks=ks,
            state=state,
            journal=journal,
            notifier=notif,
            now=now,
            symbol=sym_u,
            side=side_u,
            purpose="drill",
            side_code=side_u[0],
            epoch_s=int(now.timestamp()),
            sizing=sizing,
            bar_open_price=ticker,
            bar_close_time_ms=None,
            secrets=secrets,
        )
        journal.write(
            "manual_drill",
            now_iso,
            symbol=sym_u,
            side=side_u,
            usdt_amount=usdt_amount,
            outcome=outcome,
        )
        return {
            "status": outcome,
            "symbol": sym_u,
            "side": side_u,
            "client_order_id": ord_res.client_order_id if ord_res is not None else None,
            "executed_qty": dec_str(ord_res.executed_qty) if ord_res is not None else "0",
            "drill": {k: dec_str(v) for k, v in ledger.drill.items()},
        }
