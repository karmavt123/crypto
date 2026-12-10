"""Exchange protocol, Binance Spot REST client, and DryRunExchange paper wrapper."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_DOWN
import hashlib
import hmac
import re
import time
from typing import Any, Protocol
from urllib.parse import urlencode

import requests

from crypto_bt.bot.store import dec_str

CLIENT_ORDER_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,36}$")

TERMINAL_ORDER_STATUSES = frozenset(
    {"FILLED", "EXPIRED", "CANCELED", "REJECTED", "EXPIRED_IN_MATCH"}
)
NON_TERMINAL_ORDER_STATUSES = frozenset({"NEW", "PARTIALLY_FILLED", "PENDING_CANCEL"})


# ---------------------------------------------------------------------------
# Typed exchange exceptions
# ---------------------------------------------------------------------------
class ExchangeError(RuntimeError):
    """Base error for all exchange operations."""


class ReadOnlyExchangeError(ExchangeError):
    """Raised when a signed or write operation is attempted on a read-only client."""


class OrderNotFoundError(ExchangeError):
    """Binance -2013: order does not exist."""


class AuthError(ExchangeError):
    """Binance -2014, -2015, -1022, or HTTP 401."""


class TimestampError(ExchangeError):
    """Binance -1021: timestamp outside recvWindow or ahead of server time."""


class RateLimitError(ExchangeError):
    """HTTP 429 (rate limit) or HTTP 418 (IP auto-ban)."""

    def __init__(
        self,
        status_code: int,
        retry_after_s: int | None = None,
        message: str | None = None,
    ) -> None:
        self.status_code = int(status_code)
        self.retry_after_s = retry_after_s
        super().__init__(
            message or f"Rate limited by exchange (HTTP {self.status_code}, retry_after={retry_after_s})"
        )


class OrderRejectedError(ExchangeError):
    """Order explicitly rejected by exchange (e.g. -2010, -1013)."""

    def __init__(self, msg: str, *, code: int | None = None) -> None:
        self.code = code
        self.msg = msg
        super().__init__(f"Order rejected (code={code}): {msg}")


class NetworkTimeoutError(ExchangeError):
    """Request timed out; order outcome may be unknown."""


class NetworkError(ExchangeError):
    """Network or 5xx error."""


# ---------------------------------------------------------------------------
# Exchange data models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AssetBalance:
    free: Decimal
    locked: Decimal

    @property
    def total(self) -> Decimal:
        return self.free + self.locked


@dataclass(frozen=True)
class Kline:
    open_time_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    close_time_ms: int


@dataclass(frozen=True)
class Fill:
    price: Decimal
    qty: Decimal
    commission: Decimal
    commission_asset: str
    trade_id: int | None = None


@dataclass(frozen=True)
class OrderResult:
    symbol: str
    order_id: int
    client_order_id: str
    side: str
    status: str
    executed_qty: Decimal
    cummulative_quote_qty: Decimal
    orig_qty: Decimal
    transact_time_ms: int | None = None
    fills: list[Fill] = field(default_factory=list)


@dataclass(frozen=True)
class OpenOrder:
    symbol: str
    order_id: int
    client_order_id: str
    side: str
    status: str
    orig_qty: Decimal
    executed_qty: Decimal


@dataclass(frozen=True)
class SymbolFilters:
    symbol: str
    base_asset: str
    quote_asset: str
    quote_asset_precision: int
    quote_order_qty_market_allowed: bool
    lot_min_qty: Decimal
    lot_max_qty: Decimal
    lot_step_size: Decimal
    market_min_qty: Decimal | None = None
    market_max_qty: Decimal | None = None
    market_step_size: Decimal | None = None
    min_notional: Decimal = Decimal("0")
    apply_min_notional_to_market: bool = True
    max_notional: Decimal | None = None
    apply_max_notional_to_market: bool = False

    def effective_market_step(self) -> Decimal:
        """Use MARKET_LOT_SIZE stepSize when positive; fall back to LOT_SIZE stepSize."""
        if self.market_step_size is not None and self.market_step_size > 0:
            return self.market_step_size
        return self.lot_step_size

    def effective_min_qty(self) -> Decimal:
        if self.market_min_qty is not None and self.market_min_qty > self.lot_min_qty:
            return self.market_min_qty
        return self.lot_min_qty

    def effective_max_qty(self) -> Decimal | None:
        caps = [
            v
            for v in (self.lot_max_qty, self.market_max_qty)
            if v is not None and v > 0
        ]
        return min(caps) if caps else None


def parse_symbol_filters(sym_info: dict[str, Any]) -> SymbolFilters:
    """Parse a Binance exchangeInfo symbol object into SymbolFilters."""
    symbol = str(sym_info["symbol"])
    base_asset = str(sym_info["baseAsset"])
    quote_asset = str(sym_info["quoteAsset"])
    quote_prec = int(
        sym_info.get("quoteAssetPrecision", sym_info.get("quotePrecision", 8))
    )
    quote_market_allowed = bool(sym_info.get("quoteOrderQtyMarketAllowed", True))

    filters_by_type: dict[str, dict[str, Any]] = {}
    for flt in sym_info.get("filters", []):
        ft = flt.get("filterType")
        if ft:
            filters_by_type[str(ft)] = flt

    lot = filters_by_type.get("LOT_SIZE")
    if lot is None:
        raise ExchangeError(f"Missing LOT_SIZE filter for {symbol}")
    lot_min = Decimal(str(lot["minQty"]))
    lot_max = Decimal(str(lot["maxQty"]))
    lot_step = Decimal(str(lot["stepSize"]))

    mlot = filters_by_type.get("MARKET_LOT_SIZE")
    market_min = Decimal(str(mlot["minQty"])) if mlot is not None else None
    market_max = Decimal(str(mlot["maxQty"])) if mlot is not None else None
    market_step = Decimal(str(mlot["stepSize"])) if mlot is not None else None

    # Prefer NOTIONAL over legacy MIN_NOTIONAL.
    notional = filters_by_type.get("NOTIONAL")
    if notional is not None:
        min_notional = Decimal(str(notional.get("minNotional", "0")))
        apply_min = bool(notional.get("applyMinToMarket", True))
        raw_max_n = notional.get("maxNotional")
        max_notional = Decimal(str(raw_max_n)) if raw_max_n is not None else None
        apply_max = bool(notional.get("applyMaxToMarket", False))
    else:
        min_not_flt = filters_by_type.get("MIN_NOTIONAL")
        if min_not_flt is not None:
            min_notional = Decimal(str(min_not_flt.get("minNotional", "0")))
            apply_min = bool(min_not_flt.get("applyToMarket", True))
        else:
            min_notional = Decimal("0")
            apply_min = False
        max_notional = None
        apply_max = False

    return SymbolFilters(
        symbol=symbol,
        base_asset=base_asset,
        quote_asset=quote_asset,
        quote_asset_precision=quote_prec,
        quote_order_qty_market_allowed=quote_market_allowed,
        lot_min_qty=lot_min,
        lot_max_qty=lot_max,
        lot_step_size=lot_step,
        market_min_qty=market_min,
        market_max_qty=market_max,
        market_step_size=market_step,
        min_notional=min_notional,
        apply_min_notional_to_market=apply_min,
        max_notional=max_notional,
        apply_max_notional_to_market=apply_max,
    )


# ---------------------------------------------------------------------------
# Exchange protocol
# ---------------------------------------------------------------------------
class Exchange(Protocol):
    def server_time_ms(self) -> int: ...

    def exchange_filters(self, symbol: str) -> SymbolFilters: ...

    def ticker_price(self, symbol: str) -> Decimal: ...

    def klines(self, symbol: str, interval: str, limit: int = 2) -> list[Kline]: ...

    def balances(self) -> dict[str, AssetBalance]: ...

    def open_orders(self, symbol: str) -> list[OpenOrder]: ...

    def place_market_order(
        self,
        symbol: str,
        side: str,
        client_order_id: str,
        quantity: Decimal | None = None,
        quote_qty: Decimal | None = None,
    ) -> OrderResult: ...

    def get_order(self, symbol: str, orig_client_order_id: str) -> OrderResult: ...

    def my_trades(self, symbol: str, order_id: int) -> list[Fill]: ...


# ---------------------------------------------------------------------------
# Binance Spot REST client
# ---------------------------------------------------------------------------
def _parse_retry_after(header_val: str | None) -> int | None:
    if not header_val:
        return None
    try:
        secs = int(header_val.strip())
        return secs if secs > 0 else None
    except ValueError:
        return None


def _parse_order_result(data: dict[str, Any]) -> OrderResult:
    fills: list[Fill] = []
    for f in data.get("fills") or []:
        fills.append(
            Fill(
                price=Decimal(str(f["price"])),
                qty=Decimal(str(f["qty"])),
                commission=Decimal(str(f["commission"])),
                commission_asset=str(f["commissionAsset"]),
                trade_id=int(f["tradeId"]) if "tradeId" in f and f["tradeId"] is not None else None,
            )
        )
    ts_raw = data.get("transactTime", data.get("updateTime", data.get("time")))
    ts_ms = int(ts_raw) if ts_raw is not None else None
    return OrderResult(
        symbol=str(data["symbol"]),
        order_id=int(data["orderId"]),
        client_order_id=str(data["clientOrderId"]),
        side=str(data["side"]),
        status=str(data["status"]),
        executed_qty=Decimal(str(data.get("executedQty", "0"))),
        cummulative_quote_qty=Decimal(str(data.get("cummulativeQuoteQty", "0"))),
        orig_qty=Decimal(str(data.get("origQty", "0"))),
        transact_time_ms=ts_ms,
        fills=fills,
    )


class BinanceSpot:
    """Binance Spot REST API client (public + HMAC-SHA256 signed endpoints)."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        api_secret: str = "",
        *,
        read_only: bool = False,
        timeout_s: float = 10.0,
        recv_window_ms: int = 5000,
        now_ms_fn: Callable[[], int] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._api_secret = api_secret
        self.read_only = bool(read_only)
        self._timeout_s = float(timeout_s)
        self._recv_window_ms = int(recv_window_ms)
        self._now_ms_fn = now_ms_fn if now_ms_fn is not None else (lambda: int(time.time() * 1000))
        self._session = session if session is not None else requests.Session()
        self._filter_cache: dict[str, SymbolFilters] = {}

    def __repr__(self) -> str:
        return f"BinanceSpot(base_url={self.base_url!r}, read_only={self.read_only!r})"

    def _require_writable(self, op: str) -> None:
        if self.read_only:
            raise ReadOnlyExchangeError(
                f"BinanceSpot is read-only; signed/write call {op!r} is forbidden"
            )

    def _request(
        self,
        method: str,
        path: str,
        params: list[tuple[str, str]] | None = None,
        *,
        signed: bool = False,
    ) -> Any:
        if signed:
            self._require_writable(f"{method} {path}")
            if not self._api_key or not self._api_secret:
                raise AuthError("Missing Binance API key or secret for signed request")

        ordered = list(params or [])
        headers: dict[str, str] = {}
        if signed:
            ordered.append(("recvWindow", str(self._recv_window_ms)))
            ordered.append(("timestamp", str(self._now_ms_fn())))
            qs = urlencode(ordered)
            sig = hmac.new(
                self._api_secret.encode("utf-8"),
                qs.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            payload_qs = f"{qs}&signature={sig}"
            headers["X-MBX-APIKEY"] = self._api_key
        else:
            payload_qs = urlencode(ordered)

        try:
            if method == "GET":
                url = f"{self.base_url}{path}" + (f"?{payload_qs}" if payload_qs else "")
                resp = self._session.request("GET", url, headers=headers, timeout=self._timeout_s)
            elif method == "POST":
                url = f"{self.base_url}{path}"
                headers["Content-Type"] = "application/x-www-form-urlencoded"
                resp = self._session.request(
                    "POST", url, data=payload_qs, headers=headers, timeout=self._timeout_s
                )
            else:
                raise ValueError(f"Unsupported HTTP method: {method}")
        except requests.Timeout as exc:
            raise NetworkTimeoutError(f"Timeout calling {method} {path}") from exc
        except requests.RequestException as exc:
            raise NetworkError(f"Network error calling {method} {path}: {type(exc).__name__}") from exc

        if resp.status_code in (429, 418):
            retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
            raise RateLimitError(resp.status_code, retry_after_s=retry_after)

        body: Any = None
        try:
            body = resp.json()
        except ValueError:
            body = None

        code: int | None = None
        msg = ""
        if isinstance(body, dict) and "code" in body:
            try:
                code = int(body["code"])
            except (TypeError, ValueError):
                code = None
            msg = str(body.get("msg", ""))

        if resp.status_code == 401 or code in (-2014, -2015, -1022):
            raise AuthError(f"Binance auth error (http={resp.status_code}, code={code}): {msg}")
        if code == -2013:
            raise OrderNotFoundError(f"Order not found (code=-2013): {msg}")
        if code == -1021:
            raise TimestampError(f"Binance timestamp error (code=-1021): {msg}")
        if code in (-2010, -1013):
            raise OrderRejectedError(msg or f"HTTP {resp.status_code}", code=code)
        if resp.status_code >= 500:
            raise NetworkError(f"Binance server error HTTP {resp.status_code} on {method} {path}")
        if resp.status_code >= 400:
            if method == "POST" and path == "/api/v3/order":
                raise OrderRejectedError(msg or f"HTTP {resp.status_code}", code=code)
            raise ExchangeError(f"Binance HTTP {resp.status_code} (code={code}) on {method} {path}: {msg}")

        if body is None:
            raise ExchangeError(f"Invalid JSON response on {method} {path}")
        return body

    # ----------------------------------------------------------------- public
    def server_time_ms(self) -> int:
        data = self._request("GET", "/api/v3/time", signed=False)
        return int(data["serverTime"])

    def exchange_filters(self, symbol: str) -> SymbolFilters:
        if symbol in self._filter_cache:
            return self._filter_cache[symbol]
        data = self._request("GET", "/api/v3/exchangeInfo", [("symbol", symbol)], signed=False)
        symbols = data.get("symbols") or []
        for s in symbols:
            if s.get("symbol") == symbol:
                parsed = parse_symbol_filters(s)
                self._filter_cache[symbol] = parsed
                return parsed
        raise ExchangeError(f"Symbol {symbol!r} not found in exchangeInfo")

    def ticker_price(self, symbol: str) -> Decimal:
        data = self._request("GET", "/api/v3/ticker/price", [("symbol", symbol)], signed=False)
        return Decimal(str(data["price"]))

    def klines(self, symbol: str, interval: str, limit: int = 2) -> list[Kline]:
        rows = self._request(
            "GET",
            "/api/v3/klines",
            [("symbol", symbol), ("interval", interval), ("limit", str(int(limit)))],
            signed=False,
        )
        out: list[Kline] = []
        for row in rows:
            out.append(
                Kline(
                    open_time_ms=int(row[0]),
                    open=Decimal(str(row[1])),
                    high=Decimal(str(row[2])),
                    low=Decimal(str(row[3])),
                    close=Decimal(str(row[4])),
                    volume=Decimal(str(row[5])),
                    close_time_ms=int(row[6]),
                )
            )
        return out

    # ----------------------------------------------------------------- signed
    def balances(self) -> dict[str, AssetBalance]:
        self._require_writable("balances")
        data = self._request("GET", "/api/v3/account", signed=True)
        out: dict[str, AssetBalance] = {}
        for item in data.get("balances") or []:
            asset = str(item["asset"])
            out[asset] = AssetBalance(
                free=Decimal(str(item["free"])),
                locked=Decimal(str(item["locked"])),
            )
        return out

    def open_orders(self, symbol: str) -> list[OpenOrder]:
        self._require_writable("open_orders")
        rows = self._request("GET", "/api/v3/openOrders", [("symbol", symbol)], signed=True)
        out: list[OpenOrder] = []
        for row in rows:
            out.append(
                OpenOrder(
                    symbol=str(row["symbol"]),
                    order_id=int(row["orderId"]),
                    client_order_id=str(row["clientOrderId"]),
                    side=str(row["side"]),
                    status=str(row["status"]),
                    orig_qty=Decimal(str(row["origQty"])),
                    executed_qty=Decimal(str(row["executedQty"])),
                )
            )
        return out

    def place_market_order(
        self,
        symbol: str,
        side: str,
        client_order_id: str,
        quantity: Decimal | None = None,
        quote_qty: Decimal | None = None,
    ) -> OrderResult:
        self._require_writable("place_market_order")
        if (quantity is None) == (quote_qty is None):
            raise ValueError("Specify exactly one of quantity or quote_qty")
        if not CLIENT_ORDER_ID_RE.match(client_order_id):
            raise ValueError(f"Invalid Binance clientOrderId: {client_order_id!r}")
        side_u = side.upper()
        if side_u not in ("BUY", "SELL"):
            raise ValueError(f"Invalid order side: {side!r}")

        params: list[tuple[str, str]] = [
            ("symbol", symbol),
            ("side", side_u),
            ("type", "MARKET"),
            ("newClientOrderId", client_order_id),
            ("newOrderRespType", "FULL"),
        ]
        if quantity is not None:
            if quantity <= 0:
                raise ValueError("quantity must be positive")
            params.append(("quantity", dec_str(quantity)))
        else:
            assert quote_qty is not None
            if quote_qty <= 0:
                raise ValueError("quote_qty must be positive")
            params.append(("quoteOrderQty", dec_str(quote_qty)))

        data = self._request("POST", "/api/v3/order", params, signed=True)
        return _parse_order_result(data)

    def get_order(self, symbol: str, orig_client_order_id: str) -> OrderResult:
        self._require_writable("get_order")
        data = self._request(
            "GET",
            "/api/v3/order",
            [("symbol", symbol), ("origClientOrderId", orig_client_order_id)],
            signed=True,
        )
        return _parse_order_result(data)

    def my_trades(self, symbol: str, order_id: int) -> list[Fill]:
        self._require_writable("my_trades")
        rows = self._request(
            "GET",
            "/api/v3/myTrades",
            [("symbol", symbol), ("orderId", str(int(order_id))), ("limit", "1000")],
            signed=True,
        )
        out: list[Fill] = []
        for row in rows:
            out.append(
                Fill(
                    price=Decimal(str(row["price"])),
                    qty=Decimal(str(row["qty"])),
                    commission=Decimal(str(row["commission"])),
                    commission_asset=str(row["commissionAsset"]),
                    trade_id=int(row["id"]) if "id" in row and row["id"] is not None else None,
                )
            )
        return out


# ---------------------------------------------------------------------------
# DryRunExchange: read-only public client + local persisted paper account
# ---------------------------------------------------------------------------
def _floor_step(value: Decimal, step: Decimal) -> Decimal:
    if value <= 0:
        return Decimal("0")
    if step <= 0:
        return value
    return (value // step) * step


def _floor_prec(value: Decimal, precision: int) -> Decimal:
    if value <= 0:
        return Decimal("0")
    quantum = Decimal(1).scaleb(-precision)
    return value.quantize(quantum, rounding=ROUND_DOWN)


class DryRunExchange:
    """Wraps a read-only Exchange (public data only) with a local paper broker."""

    def __init__(
        self,
        public_client: Exchange,
        *,
        slippage: Decimal = Decimal("0.0005"),
        fee_rate: Decimal = Decimal("0.001"),
        paper_state: dict[str, Any] | None = None,
    ) -> None:
        self.public_client = public_client
        self.slippage = slippage
        self.fee_rate = fee_rate
        self.paper_balances: dict[str, Decimal] = {}
        self._next_order_id: int = 1
        self._orders_by_cid: dict[str, list[dict[str, Any]]] = {}
        self._trades_by_oid: dict[int, list[dict[str, Any]]] = {}
        if paper_state is not None:
            self.load_paper_state(paper_state)

    def seed_balances(self, balances: dict[str, Decimal]) -> None:
        self.paper_balances = {k: Decimal(str(v)) for k, v in balances.items()}
        self._orders_by_cid = {}
        self._trades_by_oid = {}

    def load_paper_state(self, data: dict[str, Any] | None) -> None:
        if not data:
            return
        self.paper_balances = {
            str(k): Decimal(str(v)) for k, v in (data.get("balances") or {}).items()
        }
        self._next_order_id = int(data.get("next_order_id", 1))
        self._orders_by_cid = {
            str(k): list(v) for k, v in (data.get("orders_by_cid") or {}).items()
        }
        self._trades_by_oid = {
            int(k): list(v) for k, v in (data.get("trades_by_oid") or {}).items()
        }

    def export_paper_state(self) -> dict[str, Any]:
        return {
            "balances": {k: dec_str(v) for k, v in sorted(self.paper_balances.items())},
            "next_order_id": self._next_order_id,
            "orders_by_cid": self._orders_by_cid,
            "trades_by_oid": {str(k): v for k, v in self._trades_by_oid.items()},
        }

    # ---------------------------------------------- public calls -> delegate
    def server_time_ms(self) -> int:
        return self.public_client.server_time_ms()

    def exchange_filters(self, symbol: str) -> SymbolFilters:
        return self.public_client.exchange_filters(symbol)

    def ticker_price(self, symbol: str) -> Decimal:
        return self.public_client.ticker_price(symbol)

    def klines(self, symbol: str, interval: str, limit: int = 2) -> list[Kline]:
        return self.public_client.klines(symbol, interval, limit=limit)

    # ---------------------------------------------- account / order -> local
    def balances(self) -> dict[str, AssetBalance]:
        return {
            asset: AssetBalance(free=amt, locked=Decimal("0"))
            for asset, amt in self.paper_balances.items()
        }

    def open_orders(self, symbol: str) -> list[OpenOrder]:
        return []

    def place_market_order(
        self,
        symbol: str,
        side: str,
        client_order_id: str,
        quantity: Decimal | None = None,
        quote_qty: Decimal | None = None,
    ) -> OrderResult:
        if (quantity is None) == (quote_qty is None):
            raise ValueError("Specify exactly one of quantity or quote_qty")
        if not CLIENT_ORDER_ID_RE.match(client_order_id):
            raise ValueError(f"Invalid clientOrderId: {client_order_id!r}")
        side_u = side.upper()
        if side_u not in ("BUY", "SELL"):
            raise ValueError(f"Invalid order side: {side!r}")

        flt = self.exchange_filters(symbol)
        ticker = self.ticker_price(symbol)
        if ticker <= 0:
            raise OrderRejectedError("Invalid ticker price")

        step = flt.effective_market_step()
        min_qty = flt.effective_min_qty()
        max_qty = flt.effective_max_qty()

        if side_u == "BUY":
            fill_price = ticker * (Decimal("1") + self.slippage)
            if quote_qty is not None:
                if not flt.quote_order_qty_market_allowed:
                    raise OrderRejectedError("quoteOrderQty not allowed for MARKET", code=-1013)
                q_quote = _floor_prec(quote_qty, flt.quote_asset_precision)
                avail_q = self.paper_balances.get(flt.quote_asset, Decimal("0"))
                if avail_q < q_quote:
                    raise OrderRejectedError("Insufficient quote balance", code=-2010)
                executed_qty = _floor_step(q_quote / fill_price, step)
                orig_qty = executed_qty
            else:
                assert quantity is not None
                executed_qty = _floor_step(quantity, step)
                orig_qty = executed_qty
            cumm_quote = executed_qty * fill_price
            if executed_qty <= 0 or executed_qty < min_qty:
                raise OrderRejectedError("Quantity below minQty", code=-1013)
            if max_qty is not None and executed_qty > max_qty:
                raise OrderRejectedError("Quantity above maxQty", code=-1013)
            if flt.apply_min_notional_to_market and cumm_quote < flt.min_notional:
                raise OrderRejectedError("Notional below minNotional", code=-1013)
            if (
                flt.apply_max_notional_to_market
                and flt.max_notional is not None
                and flt.max_notional > 0
                and cumm_quote > flt.max_notional
            ):
                raise OrderRejectedError("Notional above maxNotional", code=-1013)

            avail_q = self.paper_balances.get(flt.quote_asset, Decimal("0"))
            if avail_q < cumm_quote:
                raise OrderRejectedError("Insufficient quote balance", code=-2010)

            commission = executed_qty * self.fee_rate
            commission_asset = flt.base_asset
            self.paper_balances[flt.quote_asset] = avail_q - cumm_quote
            self.paper_balances[flt.base_asset] = (
                self.paper_balances.get(flt.base_asset, Decimal("0"))
                + executed_qty
                - commission
            )
        else:
            if quantity is None:
                raise OrderRejectedError("SELL requires quantity", code=-1013)
            fill_price = ticker * (Decimal("1") - self.slippage)
            executed_qty = _floor_step(quantity, step)
            orig_qty = executed_qty
            if executed_qty <= 0 or executed_qty < min_qty:
                raise OrderRejectedError("Quantity below minQty", code=-1013)
            if max_qty is not None and executed_qty > max_qty:
                raise OrderRejectedError("Quantity above maxQty", code=-1013)
            cumm_quote = executed_qty * fill_price
            if flt.apply_min_notional_to_market and cumm_quote < flt.min_notional:
                raise OrderRejectedError("Notional below minNotional", code=-1013)
            if (
                flt.apply_max_notional_to_market
                and flt.max_notional is not None
                and flt.max_notional > 0
                and cumm_quote > flt.max_notional
            ):
                raise OrderRejectedError("Notional above maxNotional", code=-1013)

            avail_b = self.paper_balances.get(flt.base_asset, Decimal("0"))
            if avail_b < executed_qty:
                raise OrderRejectedError("Insufficient base balance", code=-2010)

            commission = cumm_quote * self.fee_rate
            commission_asset = flt.quote_asset
            self.paper_balances[flt.base_asset] = avail_b - executed_qty
            self.paper_balances[flt.quote_asset] = (
                self.paper_balances.get(flt.quote_asset, Decimal("0"))
                + cumm_quote
                - commission
            )

        oid = self._next_order_id
        self._next_order_id += 1
        now_ms = self.server_time_ms()
        fill = Fill(
            price=fill_price,
            qty=executed_qty,
            commission=commission,
            commission_asset=commission_asset,
            trade_id=oid * 10,
        )
        order_rec = {
            "symbol": symbol,
            "order_id": oid,
            "client_order_id": client_order_id,
            "side": side_u,
            "status": "FILLED",
            "executed_qty": dec_str(executed_qty),
            "cummulative_quote_qty": dec_str(cumm_quote),
            "orig_qty": dec_str(orig_qty),
            "transact_time_ms": now_ms,
        }
        trade_rec = {
            "price": dec_str(fill.price),
            "qty": dec_str(fill.qty),
            "commission": dec_str(fill.commission),
            "commission_asset": fill.commission_asset,
            "trade_id": fill.trade_id,
        }
        self._orders_by_cid.setdefault(client_order_id, []).append(order_rec)
        self._trades_by_oid[oid] = [trade_rec]

        return OrderResult(
            symbol=symbol,
            order_id=oid,
            client_order_id=client_order_id,
            side=side_u,
            status="FILLED",
            executed_qty=executed_qty,
            cummulative_quote_qty=cumm_quote,
            orig_qty=orig_qty,
            transact_time_ms=now_ms,
            fills=[fill],
        )

    def get_order(self, symbol: str, orig_client_order_id: str) -> OrderResult:
        recs = [
            r
            for r in self._orders_by_cid.get(orig_client_order_id, [])
            if r["symbol"] == symbol
        ]
        if not recs:
            raise OrderNotFoundError(f"Paper order not found: {orig_client_order_id}")
        rec = recs[-1]
        # Mirror Binance GET /api/v3/order: fills are fetched via my_trades.
        return OrderResult(
            symbol=str(rec["symbol"]),
            order_id=int(rec["order_id"]),
            client_order_id=str(rec["client_order_id"]),
            side=str(rec["side"]),
            status=str(rec["status"]),
            executed_qty=Decimal(str(rec["executed_qty"])),
            cummulative_quote_qty=Decimal(str(rec["cummulative_quote_qty"])),
            orig_qty=Decimal(str(rec["orig_qty"])),
            transact_time_ms=rec.get("transact_time_ms"),
            fills=[],
        )

    def my_trades(self, symbol: str, order_id: int) -> list[Fill]:
        recs = self._trades_by_oid.get(int(order_id), [])
        return [
            Fill(
                price=Decimal(str(r["price"])),
                qty=Decimal(str(r["qty"])),
                commission=Decimal(str(r["commission"])),
                commission_asset=str(r["commission_asset"]),
                trade_id=r.get("trade_id"),
            )
            for r in recs
        ]
