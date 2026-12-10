"""Per-coin Decimal ledger, order sizing under exchange filters, hard limits, and reconciliation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from typing import Any

from crypto_bt.bot.config import LimitsConfig, ReconcileConfig
from crypto_bt.bot.exchange import AssetBalance, Fill, SymbolFilters
from crypto_bt.bot.store import dec_str


def symbol_assets(symbol: str, quote_asset: str = "USDT") -> tuple[str, str]:
    """Split a spot symbol like 'BTCUSDT' into (base_asset, quote_asset)."""
    sym = symbol.upper()
    if sym.endswith(quote_asset) and len(sym) > len(quote_asset):
        return sym[: -len(quote_asset)], quote_asset
    raise ValueError(f"Cannot infer base/quote assets for symbol {symbol!r}")


def floor_to_step(value: Decimal, step: Decimal) -> Decimal:
    """Round value down to an integer multiple of step."""
    if value <= 0:
        return Decimal("0")
    if step <= 0:
        return value
    return (value // step) * step


def floor_to_precision(value: Decimal, precision: int) -> Decimal:
    """Round value down to `precision` decimal places."""
    if value <= 0:
        return Decimal("0")
    quantum = Decimal(1).scaleb(-precision)
    return value.quantize(quantum, rounding=ROUND_DOWN)


@dataclass(frozen=True)
class OrderSizing:
    quantity: Decimal | None
    quote_order_qty: Decimal | None
    est_notional: Decimal


def size_buy(
    budget_usdt: Decimal,
    ref_price: Decimal,
    filters: SymbolFilters,
) -> OrderSizing | None:
    """Compute a valid MARKET BUY sizing, or None if below exchange minimum."""
    if budget_usdt <= 0 or ref_price <= 0:
        return None
    step = filters.effective_market_step()
    min_qty = filters.effective_min_qty()
    max_qty = filters.effective_max_qty()

    if filters.quote_order_qty_market_allowed:
        quote_qty = floor_to_precision(budget_usdt, filters.quote_asset_precision)
        if (
            filters.apply_max_notional_to_market
            and filters.max_notional is not None
            and filters.max_notional > 0
            and quote_qty > filters.max_notional
        ):
            quote_qty = floor_to_precision(
                filters.max_notional, filters.quote_asset_precision
            )
        if max_qty is not None:
            max_quote_from_qty = floor_to_precision(
                max_qty * ref_price, filters.quote_asset_precision
            )
            if quote_qty > max_quote_from_qty:
                quote_qty = max_quote_from_qty
        if quote_qty <= 0:
            return None
        if filters.apply_min_notional_to_market and quote_qty < filters.min_notional:
            return None
        est_base = floor_to_step(quote_qty / ref_price, step)
        if est_base <= 0 or est_base < min_qty:
            return None
        return OrderSizing(quantity=None, quote_order_qty=quote_qty, est_notional=quote_qty)

    # Fallback when quoteOrderQtyMarketAllowed is False: buy by base quantity.
    qty = floor_to_step(budget_usdt / ref_price, step)
    if max_qty is not None and qty > max_qty:
        qty = floor_to_step(max_qty, step)
    if (
        filters.apply_max_notional_to_market
        and filters.max_notional is not None
        and filters.max_notional > 0
        and qty * ref_price > filters.max_notional
    ):
        qty = floor_to_step(filters.max_notional / ref_price, step)
    if qty <= 0 or qty < min_qty:
        return None
    notional = qty * ref_price
    if filters.apply_min_notional_to_market and notional < filters.min_notional:
        return None
    return OrderSizing(quantity=qty, quote_order_qty=None, est_notional=notional)


def size_sell(
    held_qty: Decimal,
    ref_price: Decimal,
    filters: SymbolFilters,
) -> OrderSizing | None:
    """Compute a valid MARKET SELL sizing from net held qty, or None if below exchange minimum."""
    if held_qty <= 0 or ref_price <= 0:
        return None
    step = filters.effective_market_step()
    min_qty = filters.effective_min_qty()
    max_qty = filters.effective_max_qty()

    qty = floor_to_step(held_qty, step)
    if max_qty is not None and qty > max_qty:
        qty = floor_to_step(max_qty, step)
    if (
        filters.apply_max_notional_to_market
        and filters.max_notional is not None
        and filters.max_notional > 0
        and qty * ref_price > filters.max_notional
    ):
        qty = floor_to_step(filters.max_notional / ref_price, step)
    if qty <= 0 or qty < min_qty:
        return None
    notional = qty * ref_price
    if filters.apply_min_notional_to_market and notional < filters.min_notional:
        return None
    return OrderSizing(quantity=qty, quote_order_qty=None, est_notional=notional)


def check_buy_hard_limits(
    *,
    quote_usdt: Decimal,
    coin_ledger_value: Decimal,
    daily_buy_usdt: Decimal,
    total_equity: Decimal,
    limits: LimitsConfig,
) -> str | None:
    """Validate strategy-independent hard limits for BUY orders only (SPEC 22.3 item 4).

    Returns a violation reason string, or None when within limits.
    """
    max_order = limits.buy_max_ledger_mult * coin_ledger_value
    if quote_usdt > max_order:
        return (
            f"buy quote {dec_str(quote_usdt)} exceeds {dec_str(limits.buy_max_ledger_mult)}x "
            f"coin ledger value {dec_str(coin_ledger_value)} (cap {dec_str(max_order)})"
        )
    max_daily = limits.daily_buy_cap_mult * total_equity
    projected_daily = daily_buy_usdt + quote_usdt
    if projected_daily > max_daily:
        return (
            f"daily buy total {dec_str(projected_daily)} exceeds "
            f"{dec_str(limits.daily_buy_cap_mult)}x total equity {dec_str(total_equity)} "
            f"(cap {dec_str(max_daily)})"
        )
    return None


@dataclass
class CoinBook:
    usdt: Decimal
    qty: Decimal

    def value_usdt(self, price: Decimal) -> Decimal:
        return self.usdt + self.qty * price


@dataclass(frozen=True)
class FillAccountingResult:
    applied: bool
    delta_base: Decimal
    delta_quote: Decimal
    commissions: dict[str, Decimal]
    foreign_fees: dict[str, Decimal]


class Ledger:
    """Independent per-coin strategy books, initial baselines, and separate drill bucket."""

    def __init__(
        self,
        books: dict[str, CoinBook],
        baselines: dict[str, Decimal],
        drill: dict[str, Decimal] | None = None,
    ) -> None:
        self.books: dict[str, CoinBook] = dict(books)
        self.baselines: dict[str, Decimal] = dict(baselines)
        self.drill: dict[str, Decimal] = dict(drill or {})

    @classmethod
    def initialize(
        cls,
        symbols: Sequence[str],
        budget_usdt_per_coin: Decimal,
        actual_balances: Mapping[str, AssetBalance],
    ) -> "Ledger":
        """Create initial books and record per-asset baselines (SPEC 22.3 item 13)."""
        total_budget = budget_usdt_per_coin * Decimal(len(symbols))
        usdt_bal = actual_balances.get("USDT", AssetBalance(Decimal("0"), Decimal("0")))
        if usdt_bal.free < total_budget:
            raise ValueError(
                f"Insufficient free USDT to initialize: free={dec_str(usdt_bal.free)} "
                f"< required={dec_str(total_budget)}"
            )

        # Baseline USDT excludes the budget allocated into the strategy books so that
        # expected["USDT"] = baseline["USDT"] + sum(books.usdt) + drill["USDT"] == total USDT.
        baselines: dict[str, Decimal] = {"USDT": usdt_bal.total - total_budget}
        books: dict[str, CoinBook] = {}
        for sym in symbols:
            base, quote = symbol_assets(sym)
            if quote != "USDT":
                raise ValueError(f"Only USDT-quoted symbols are supported, got {sym!r}")
            books[sym] = CoinBook(usdt=budget_usdt_per_coin, qty=Decimal("0"))
            base_bal = actual_balances.get(base, AssetBalance(Decimal("0"), Decimal("0")))
            baselines[base] = base_bal.total

        return cls(books=books, baselines=baselines, drill={})

    def has_negative_books(self) -> list[str]:
        issues: list[str] = []
        for sym, book in sorted(self.books.items()):
            if book.usdt < 0:
                issues.append(f"{sym}.usdt={dec_str(book.usdt)}")
            if book.qty < 0:
                issues.append(f"{sym}.qty={dec_str(book.qty)}")
        return issues

    def total_equity(self, prices: Mapping[str, Decimal]) -> Decimal:
        """Total portfolio equity across strategy books only (excludes baselines and drill)."""
        total = Decimal("0")
        for sym, book in self.books.items():
            total += book.value_usdt(prices[sym])
        return total

    def apply_fill(
        self,
        *,
        symbol: str,
        base_asset: str,
        quote_asset: str,
        side: str,
        executed_qty: Decimal,
        cummulative_quote_qty: Decimal,
        fills: Sequence[Fill],
        bucket: str = "book",
    ) -> FillAccountingResult:
        """Apply executed fills and commissions to either a coin's strategy book or the drill bucket.

        Zero-amount commissions are ignored regardless of commissionAsset.
        Commissions charged in base or quote are applied to that asset regardless of order side.
        Commissions > 0 in any third asset are reported in `foreign_fees` (not booked) so the
        caller can latch a fault (SPEC 22.3 item 14).
        """
        if executed_qty <= 0:
            return FillAccountingResult(
                applied=False,
                delta_base=Decimal("0"),
                delta_quote=Decimal("0"),
                commissions={},
                foreign_fees={},
            )

        comm_by_asset: dict[str, Decimal] = {}
        for f in fills:
            if f.commission > 0:
                comm_by_asset[f.commission_asset] = (
                    comm_by_asset.get(f.commission_asset, Decimal("0")) + f.commission
                )

        side_u = side.upper()
        if side_u == "BUY":
            delta_base = executed_qty
            delta_quote = -cummulative_quote_qty
        elif side_u == "SELL":
            delta_base = -executed_qty
            delta_quote = cummulative_quote_qty
        else:
            raise ValueError(f"Unknown order side: {side!r}")

        delta_base -= comm_by_asset.get(base_asset, Decimal("0"))
        delta_quote -= comm_by_asset.get(quote_asset, Decimal("0"))

        foreign_fees = {
            asset: amt
            for asset, amt in comm_by_asset.items()
            if asset not in (base_asset, quote_asset) and amt > 0
        }

        if bucket == "book":
            book = self.books[symbol]
            book.qty += delta_base
            book.usdt += delta_quote
        elif bucket == "drill":
            self.drill[base_asset] = self.drill.get(base_asset, Decimal("0")) + delta_base
            self.drill[quote_asset] = self.drill.get(quote_asset, Decimal("0")) + delta_quote
        else:
            raise ValueError(f"Unknown ledger bucket: {bucket!r}")

        return FillAccountingResult(
            applied=True,
            delta_base=delta_base,
            delta_quote=delta_quote,
            commissions=comm_by_asset,
            foreign_fees=foreign_fees,
        )

    def expected_balances(self) -> dict[str, Decimal]:
        """Expected exchange total balance per asset: baseline + sum(books) + drill."""
        assets: set[str] = set(self.baselines.keys()) | set(self.drill.keys()) | {"USDT"}
        for sym in self.books:
            base, quote = symbol_assets(sym)
            assets.add(base)
            assets.add(quote)

        expected: dict[str, Decimal] = {}
        for asset in sorted(assets):
            val = self.baselines.get(asset, Decimal("0")) + self.drill.get(asset, Decimal("0"))
            if asset == "USDT":
                for book in self.books.values():
                    val += book.usdt
            else:
                for sym, book in self.books.items():
                    base, _ = symbol_assets(sym)
                    if base == asset:
                        val += book.qty
            expected[asset] = val
        return expected

    def reconcile(
        self,
        actual_balances: Mapping[str, AssetBalance],
        reconcile_cfg: ReconcileConfig,
        *,
        pending_adjustments: Mapping[str, Decimal] | None = None,
    ) -> list[dict[str, str]]:
        """Compare actual exchange balances (free + locked) against expected balances.

        Returns a list of mismatch dicts (empty list means reconciliation passed).
        """
        expected = self.expected_balances()
        if pending_adjustments:
            for asset, adj in pending_adjustments.items():
                expected[asset] = expected.get(asset, Decimal("0")) + adj

        mismatches: list[dict[str, str]] = []
        for asset, exp_val in sorted(expected.items()):
            act_bal = actual_balances.get(asset, AssetBalance(Decimal("0"), Decimal("0")))
            act_val = act_bal.total
            diff = abs(act_val - exp_val)
            tol = reconcile_cfg.tolerance_for(asset)
            if diff > tol:
                mismatches.append(
                    {
                        "asset": asset,
                        "expected": dec_str(exp_val),
                        "actual": dec_str(act_val),
                        "diff": dec_str(diff),
                        "tolerance": dec_str(tol),
                    }
                )
        return mismatches

    def to_dict(self) -> dict[str, Any]:
        return {
            "baselines": {k: dec_str(v) for k, v in sorted(self.baselines.items())},
            "books": {
                sym: {"usdt": dec_str(b.usdt), "qty": dec_str(b.qty)}
                for sym, b in sorted(self.books.items())
            },
            "drill": {k: dec_str(v) for k, v in sorted(self.drill.items())},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Ledger":
        baselines = {
            str(k): Decimal(str(v)) for k, v in (data.get("baselines") or {}).items()
        }
        books = {
            str(sym): CoinBook(
                usdt=Decimal(str(b["usdt"])),
                qty=Decimal(str(b["qty"])),
            )
            for sym, b in (data.get("books") or {}).items()
        }
        drill = {
            str(k): Decimal(str(v)) for k, v in (data.get("drill") or {}).items()
        }
        return cls(books=books, baselines=baselines, drill=drill)
