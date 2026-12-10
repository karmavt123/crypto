"""Deterministic in-memory FakeExchange implementing Exchange for offline tests (SPEC 22.5)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from crypto_bt.bot.exchange import (
    AssetBalance,
    AuthError,
    CLIENT_ORDER_ID_RE,
    Fill,
    Kline,
    NetworkError,
    NetworkTimeoutError,
    OpenOrder,
    OrderNotFoundError,
    OrderRejectedError,
    OrderResult,
    RateLimitError,
    ReadOnlyExchangeError,
    SymbolFilters,
    TimestampError,
    _floor_prec,
    _floor_step,
)
from crypto_bt.bot.ledger import symbol_assets


def default_filters_for(symbol: str) -> SymbolFilters:
    base, quote = symbol_assets(symbol)
    steps = {
        "BTC": Decimal("0.00001"),
        "ETH": Decimal("0.0001"),
        "BNB": Decimal("0.001"),
        "SOL": Decimal("0.01"),
        "XRP": Decimal("1"),
    }
    step = steps.get(base, Decimal("0.001"))
    return SymbolFilters(
        symbol=symbol,
        base_asset=base,
        quote_asset=quote,
        quote_asset_precision=8,
        quote_order_qty_market_allowed=True,
        lot_min_qty=step,
        lot_max_qty=Decimal("1000000"),
        lot_step_size=step,
        market_min_qty=step,
        market_max_qty=Decimal("100000"),
        market_step_size=Decimal("0"),  # Mirrors real Binance MARKET_LOT_SIZE stepSize "0"
        min_notional=Decimal("10"),
        apply_min_notional_to_market=True,
        max_notional=Decimal("9000000"),
        apply_max_notional_to_market=True,
    )


@dataclass
class ScriptedOrderFault:
    kind: str
    ratio: Decimal = Decimal("0.5")
    status: str = "NEW"
    status_code: int = 429
    retry_after_s: int | None = None
    error_code: int | None = None
    message: str = "scripted fault"


class FakeExchange:
    """In-memory Exchange test double with Binance-accurate clientOrderId reuse semantics.

    IMPORTANT: Like real Binance Spot, once an order with a given clientOrderId reaches a
    terminal state (e.g. FILLED), submitting the same clientOrderId again is ACCEPTED and
    creates a second order. Blind resends therefore produce duplicates that tests catch.
    """

    def __init__(
        self,
        *,
        prices: Mapping[str, Decimal] | None = None,
        balances: Mapping[str, Decimal | AssetBalance] | None = None,
        filters: Mapping[str, SymbolFilters] | None = None,
        clock_fn: Callable[[], datetime] | None = None,
        server_time_offset_ms: int = 0,
        slippage: Decimal = Decimal("0"),
        fee_rate: Decimal = Decimal("0.001"),
        fee_mode: str = "received",
        read_only: bool = False,
    ) -> None:
        self.prices: dict[str, Decimal] = {
            k: Decimal(str(v)) for k, v in (prices or {}).items()
        }
        self._balances: dict[str, AssetBalance] = {}
        for k, v in (balances or {}).items():
            if isinstance(v, AssetBalance):
                self._balances[k] = v
            else:
                self._balances[k] = AssetBalance(free=Decimal(str(v)), locked=Decimal("0"))
        self.filters: dict[str, SymbolFilters] = dict(filters or {})
        self.klines_map: dict[str, list[Kline]] = {}
        self._clock_fn = clock_fn
        self._fixed_server_time_ms: int | None = None
        self.server_time_offset_ms: int = int(server_time_offset_ms)
        self.slippage = slippage
        self.fee_rate = fee_rate
        # "received" | "base" | "quote" | any third asset name such as "BNB"
        self.fee_mode = fee_mode
        self.read_only = read_only

        self.network_down: bool = False
        self._method_faults: dict[str, list[Exception]] = {}
        self._order_faults: list[ScriptedOrderFault] = []

        self._next_order_id: int = 1
        self.order_history: list[OrderResult] = []
        self.orders_by_cid: dict[str, list[OrderResult]] = {}
        self.trades_by_oid: dict[int, list[Fill]] = {}
        self._open_orders: dict[str, OpenOrder] = {}
        self._open_order_results: dict[str, OrderResult] = {}
        self.write_calls: list[tuple[str, tuple[Any, ...]]] = []

    # ------------------------------------------------------- test helpers
    def set_server_time_ms(self, ts_ms: int | None) -> None:
        self._fixed_server_time_ms = ts_ms

    def set_balance(
        self, asset: str, free: Decimal, locked: Decimal = Decimal("0")
    ) -> None:
        self._balances[asset] = AssetBalance(free=Decimal(str(free)), locked=Decimal(str(locked)))

    def apply_balance_drift(self, asset: str, delta: Decimal) -> None:
        cur = self._balances.get(asset, AssetBalance(Decimal("0"), Decimal("0")))
        self._balances[asset] = AssetBalance(free=cur.free + Decimal(str(delta)), locked=cur.locked)

    def queue_fault(self, method: str, exc: Exception) -> None:
        self._method_faults.setdefault(method, []).append(exc)

    def queue_order_fault(
        self,
        kind: str,
        *,
        ratio: Decimal = Decimal("0.5"),
        status: str = "NEW",
        status_code: int = 429,
        retry_after_s: int | None = None,
        error_code: int | None = None,
        message: str = "scripted fault",
    ) -> None:
        self._order_faults.append(
            ScriptedOrderFault(
                kind=kind,
                ratio=ratio,
                status=status,
                status_code=status_code,
                retry_after_s=retry_after_s,
                error_code=error_code,
                message=message,
            )
        )

    def add_open_order(
        self,
        symbol: str,
        client_order_id: str,
        side: str = "BUY",
        orig_qty: Decimal = Decimal("0.01"),
        executed_qty: Decimal = Decimal("0"),
        status: str = "NEW",
    ) -> OpenOrder:
        oid = self._next_order_id
        self._next_order_id += 1
        oo = OpenOrder(
            symbol=symbol,
            order_id=oid,
            client_order_id=client_order_id,
            side=side,
            status=status,
            orig_qty=orig_qty,
            executed_qty=executed_qty,
        )
        self._open_orders[client_order_id] = oo
        self._open_order_results[client_order_id] = OrderResult(
            symbol=symbol,
            order_id=oid,
            client_order_id=client_order_id,
            side=side,
            status=status,
            executed_qty=executed_qty,
            cummulative_quote_qty=Decimal("0"),
            orig_qty=orig_qty,
            transact_time_ms=self.server_time_ms(),
            fills=[],
        )
        return oo

    def complete_open_order(self, client_order_id: str, *, status: str = "CANCELED") -> None:
        """Transition a resting open order to a terminal state."""
        oo = self._open_orders.pop(client_order_id, None)
        res = self._open_order_results.pop(client_order_id, None)
        if oo is None or res is None:
            return
        done = OrderResult(
            symbol=res.symbol,
            order_id=res.order_id,
            client_order_id=res.client_order_id,
            side=res.side,
            status=status,
            executed_qty=res.executed_qty,
            cummulative_quote_qty=res.cummulative_quote_qty,
            orig_qty=res.orig_qty,
            transact_time_ms=self.server_time_ms(),
            fills=[],
        )
        self.orders_by_cid.setdefault(client_order_id, []).append(done)

    def testnet_reset(self, new_balances: Mapping[str, Decimal | AssetBalance]) -> None:
        """Simulate a Binance Testnet reset: wipe all orders/trades and replace balances."""
        self.order_history.clear()
        self.orders_by_cid.clear()
        self.trades_by_oid.clear()
        self._open_orders.clear()
        self._open_order_results.clear()
        self._balances = {}
        for k, v in new_balances.items():
            if isinstance(v, AssetBalance):
                self._balances[k] = v
            else:
                self._balances[k] = AssetBalance(free=Decimal(str(v)), locked=Decimal("0"))

    def set_klines_for_bar(
        self,
        symbol: str,
        bar_open_utc: datetime,
        close: Decimal,
        *,
        open_next: Decimal | None = None,
    ) -> None:
        """Populate [just_closed_kline, current_open_kline] for a 1h bar."""
        if bar_open_utc.tzinfo is None:
            bar_open_utc = bar_open_utc.replace(tzinfo=timezone.utc)
        open_ms = int(bar_open_utc.timestamp() * 1000)
        close_ms = open_ms + 3_600_000 - 1
        c = Decimal(str(close))
        next_o = c if open_next is None else Decimal(str(open_next))
        next_open_ms = open_ms + 3_600_000
        next_close_ms = next_open_ms + 3_600_000 - 1
        self.klines_map[symbol] = [
            Kline(
                open_time_ms=open_ms,
                open=c,
                high=c,
                low=c,
                close=c,
                volume=Decimal("100"),
                close_time_ms=close_ms,
            ),
            Kline(
                open_time_ms=next_open_ms,
                open=next_o,
                high=next_o,
                low=next_o,
                close=next_o,
                volume=Decimal("10"),
                close_time_ms=next_close_ms,
            ),
        ]

    def set_all_klines_for_bar(
        self,
        bar_open_utc: datetime,
        prices: Mapping[str, Decimal] | None = None,
    ) -> None:
        src = self.prices if prices is None else prices
        for sym, px in src.items():
            self.prices[sym] = Decimal(str(px))
            self.set_klines_for_bar(sym, bar_open_utc, Decimal(str(px)))

    # ------------------------------------------------------- internal guards
    def _check_fault(self, method: str) -> None:
        if self.network_down:
            raise NetworkError(f"FakeExchange network down during {method}")
        q = self._method_faults.get(method)
        if q:
            raise q.pop(0)

    def _check_writable(self, method: str, *args: Any) -> None:
        if self.read_only:
            raise ReadOnlyExchangeError(f"FakeExchange is read-only; {method} forbidden")
        self.write_calls.append((method, args))

    # ------------------------------------------------------- Exchange methods
    def server_time_ms(self) -> int:
        self._check_fault("server_time_ms")
        if self._fixed_server_time_ms is not None:
            return self._fixed_server_time_ms
        if self._clock_fn is not None:
            dt = self._clock_fn()
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp() * 1000) + self.server_time_offset_ms
        return int(datetime.now(timezone.utc).timestamp() * 1000) + self.server_time_offset_ms

    def exchange_filters(self, symbol: str) -> SymbolFilters:
        self._check_fault("exchange_filters")
        if symbol not in self.filters:
            self.filters[symbol] = default_filters_for(symbol)
        return self.filters[symbol]

    def ticker_price(self, symbol: str) -> Decimal:
        self._check_fault("ticker_price")
        if symbol not in self.prices:
            raise NetworkError(f"No ticker price configured for {symbol}")
        return self.prices[symbol]

    def klines(self, symbol: str, interval: str, limit: int = 2) -> list[Kline]:
        self._check_fault("klines")
        rows = self.klines_map.get(symbol, [])
        return list(rows[-limit:])

    def balances(self) -> dict[str, AssetBalance]:
        self._check_writable("balances")
        self._check_fault("balances")
        return dict(self._balances)

    def open_orders(self, symbol: str) -> list[OpenOrder]:
        self._check_writable("open_orders", symbol)
        self._check_fault("open_orders")
        return [o for o in self._open_orders.values() if o.symbol == symbol]

    def place_market_order(
        self,
        symbol: str,
        side: str,
        client_order_id: str,
        quantity: Decimal | None = None,
        quote_qty: Decimal | None = None,
    ) -> OrderResult:
        self._check_writable("place_market_order", symbol, side, client_order_id, quantity, quote_qty)
        self._check_fault("place_market_order")

        if (quantity is None) == (quote_qty is None):
            raise ValueError("Specify exactly one of quantity or quote_qty")
        if not CLIENT_ORDER_ID_RE.match(client_order_id):
            raise ValueError(f"Invalid clientOrderId: {client_order_id!r}")
        side_u = side.upper()
        if side_u not in ("BUY", "SELL"):
            raise ValueError(f"Invalid side: {side!r}")

        # Reject duplicate only if an OPEN order currently has this clientOrderId.
        # Terminal (e.g. FILLED) clientOrderIds are accepted again, matching Binance.
        if client_order_id in self._open_orders:
            raise OrderRejectedError("Duplicate open clientOrderId", code=-2010)

        fault = self._order_faults.pop(0) if self._order_faults else None
        if fault is not None:
            if fault.kind == "reject":
                raise OrderRejectedError(fault.message, code=fault.error_code or -2010)
            if fault.kind == "timeout_before_fill":
                raise NetworkTimeoutError(fault.message)
            if fault.kind == "rate_limit":
                raise RateLimitError(fault.status_code, retry_after_s=fault.retry_after_s)
            if fault.kind == "auth_error":
                raise AuthError(fault.message)
            if fault.kind == "timestamp_error":
                raise TimestampError(fault.message)
            if fault.kind == "network_error":
                raise NetworkError(fault.message)

        flt = self.exchange_filters(symbol)
        ticker = self.prices[symbol]
        step = flt.effective_market_step()
        min_qty = flt.effective_min_qty()
        max_qty = flt.effective_max_qty()

        if fault is not None and fault.kind == "non_terminal":
            oid = self._next_order_id
            self._next_order_id += 1
            orig = quantity if quantity is not None else _floor_step(quote_qty / ticker, step)  # type: ignore[operator]
            oo = OpenOrder(
                symbol=symbol,
                order_id=oid,
                client_order_id=client_order_id,
                side=side_u,
                status=fault.status,
                orig_qty=orig,
                executed_qty=Decimal("0"),
            )
            res = OrderResult(
                symbol=symbol,
                order_id=oid,
                client_order_id=client_order_id,
                side=side_u,
                status=fault.status,
                executed_qty=Decimal("0"),
                cummulative_quote_qty=Decimal("0"),
                orig_qty=orig,
                transact_time_ms=self.server_time_ms(),
                fills=[],
            )
            self._open_orders[client_order_id] = oo
            self._open_order_results[client_order_id] = res
            self.order_history.append(res)
            self.orders_by_cid.setdefault(client_order_id, []).append(res)
            return res

        fill_ratio = fault.ratio if (fault is not None and fault.kind == "partial_fill") else Decimal("1")
        final_status = "EXPIRED" if (fault is not None and fault.kind == "partial_fill") else "FILLED"

        if side_u == "BUY":
            fill_price = ticker * (Decimal("1") + self.slippage)
            if quote_qty is not None:
                if not flt.quote_order_qty_market_allowed:
                    raise OrderRejectedError("quoteOrderQty not allowed", code=-1013)
                q_quote = _floor_prec(quote_qty, flt.quote_asset_precision)
                full_qty = _floor_step(q_quote / fill_price, step)
            else:
                assert quantity is not None
                full_qty = _floor_step(quantity, step)
            orig_qty = full_qty
            executed_qty = _floor_step(full_qty * fill_ratio, step)
            cumm_quote = executed_qty * fill_price
            if full_qty <= 0 or full_qty < min_qty:
                raise OrderRejectedError("Quantity below minQty", code=-1013)
            if max_qty is not None and full_qty > max_qty:
                raise OrderRejectedError("Quantity above maxQty", code=-1013)
            if flt.apply_min_notional_to_market and full_qty * fill_price < flt.min_notional:
                raise OrderRejectedError("Notional below minNotional", code=-1013)
        else:
            if quantity is None:
                raise OrderRejectedError("SELL requires quantity", code=-1013)
            fill_price = ticker * (Decimal("1") - self.slippage)
            full_qty = _floor_step(quantity, step)
            orig_qty = full_qty
            executed_qty = _floor_step(full_qty * fill_ratio, step)
            cumm_quote = executed_qty * fill_price
            if full_qty <= 0 or full_qty < min_qty:
                raise OrderRejectedError("Quantity below minQty", code=-1013)
            if max_qty is not None and full_qty > max_qty:
                raise OrderRejectedError("Quantity above maxQty", code=-1013)
            if flt.apply_min_notional_to_market and full_qty * fill_price < flt.min_notional:
                raise OrderRejectedError("Notional below minNotional", code=-1013)

        # Determine commission asset & amount.
        if self.fee_mode == "received":
            comm_asset = flt.base_asset if side_u == "BUY" else flt.quote_asset
            comm_amt = (
                executed_qty * self.fee_rate
                if comm_asset == flt.base_asset
                else cumm_quote * self.fee_rate
            )
        elif self.fee_mode == "base":
            comm_asset = flt.base_asset
            comm_amt = executed_qty * self.fee_rate
        elif self.fee_mode == "quote":
            comm_asset = flt.quote_asset
            comm_amt = cumm_quote * self.fee_rate
        else:
            comm_asset = self.fee_mode
            # Charge foreign asset fee proportional to quote notional (0 if fee_rate == 0).
            comm_amt = (cumm_quote * self.fee_rate) / Decimal("500")

        # Update balances.
        q_bal = self._balances.get(flt.quote_asset, AssetBalance(Decimal("0"), Decimal("0")))
        b_bal = self._balances.get(flt.base_asset, AssetBalance(Decimal("0"), Decimal("0")))
        if side_u == "BUY":
            quote_needed = cumm_quote + (comm_amt if comm_asset == flt.quote_asset else Decimal("0"))
            if q_bal.free < quote_needed:
                raise OrderRejectedError("Insufficient quote balance", code=-2010)
            self._balances[flt.quote_asset] = AssetBalance(q_bal.free - quote_needed, q_bal.locked)
            base_gain = executed_qty - (comm_amt if comm_asset == flt.base_asset else Decimal("0"))
            self._balances[flt.base_asset] = AssetBalance(b_bal.free + base_gain, b_bal.locked)
        else:
            base_needed = executed_qty + (comm_amt if comm_asset == flt.base_asset else Decimal("0"))
            if b_bal.free < base_needed:
                raise OrderRejectedError("Insufficient base balance", code=-2010)
            self._balances[flt.base_asset] = AssetBalance(b_bal.free - base_needed, b_bal.locked)
            quote_gain = cumm_quote - (comm_amt if comm_asset == flt.quote_asset else Decimal("0"))
            self._balances[flt.quote_asset] = AssetBalance(q_bal.free + quote_gain, q_bal.locked)

        if comm_asset not in (flt.base_asset, flt.quote_asset) and comm_amt > 0:
            f_bal = self._balances.get(comm_asset, AssetBalance(Decimal("0"), Decimal("0")))
            self._balances[comm_asset] = AssetBalance(f_bal.free - comm_amt, f_bal.locked)

        oid = self._next_order_id
        self._next_order_id += 1
        now_ms = self.server_time_ms()
        fill = Fill(
            price=fill_price,
            qty=executed_qty,
            commission=comm_amt,
            commission_asset=comm_asset,
            trade_id=oid * 10,
        )
        res = OrderResult(
            symbol=symbol,
            order_id=oid,
            client_order_id=client_order_id,
            side=side_u,
            status=final_status,
            executed_qty=executed_qty,
            cummulative_quote_qty=cumm_quote,
            orig_qty=orig_qty,
            transact_time_ms=now_ms,
            fills=[fill],
        )
        self.order_history.append(res)
        self.orders_by_cid.setdefault(client_order_id, []).append(res)
        self.trades_by_oid[oid] = [fill]

        if fault is not None and fault.kind == "timeout_after_fill":
            raise NetworkTimeoutError(fault.message)

        return res

    def get_order(self, symbol: str, orig_client_order_id: str) -> OrderResult:
        self._check_writable("get_order", symbol, orig_client_order_id)
        self._check_fault("get_order")
        if orig_client_order_id in self._open_order_results:
            res = self._open_order_results[orig_client_order_id]
            if res.symbol == symbol:
                return res
        matches = [
            r for r in self.orders_by_cid.get(orig_client_order_id, []) if r.symbol == symbol
        ]
        if not matches:
            raise OrderNotFoundError(f"Order not found: {orig_client_order_id}")
        rec = matches[-1]
        # Mirror Binance GET /api/v3/order: fills are NOT included; caller must use my_trades.
        return OrderResult(
            symbol=rec.symbol,
            order_id=rec.order_id,
            client_order_id=rec.client_order_id,
            side=rec.side,
            status=rec.status,
            executed_qty=rec.executed_qty,
            cummulative_quote_qty=rec.cummulative_quote_qty,
            orig_qty=rec.orig_qty,
            transact_time_ms=rec.transact_time_ms,
            fills=[],
        )

    def my_trades(self, symbol: str, order_id: int) -> list[Fill]:
        self._check_writable("my_trades", symbol, order_id)
        self._check_fault("my_trades")
        return list(self.trades_by_oid.get(int(order_id), []))
