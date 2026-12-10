"""Tests for BinanceSpot client, read-only guard, error mapping, filters, sizing, and FakeExchange."""

from __future__ import annotations

from decimal import Decimal
import hashlib
import hmac
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from crypto_bt.bot.exchange import (
    AuthError,
    BinanceSpot,
    OrderNotFoundError,
    OrderRejectedError,
    RateLimitError,
    ReadOnlyExchangeError,
    TimestampError,
    parse_symbol_filters,
)
from crypto_bt.bot.fake_exchange import FakeExchange
from crypto_bt.bot.ledger import size_buy, size_sell


def _mock_response(status_code: int, json_body: object, headers: dict | None = None) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.json.return_value = json_body
    resp.text = str(json_body)
    return resp


def test_binance_read_only_client_raises_on_every_write_or_signed_call() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(200, {"serverTime": 1700000000000})
    client = BinanceSpot("https://api.binance.com", read_only=True, session=session)

    # Public endpoint works
    assert client.server_time_ms() == 1700000000000

    # Every signed/write method must raise ReadOnlyExchangeError without touching session
    session.request.reset_mock()
    with pytest.raises(ReadOnlyExchangeError):
        client.balances()
    with pytest.raises(ReadOnlyExchangeError):
        client.open_orders("BTCUSDT")
    with pytest.raises(ReadOnlyExchangeError):
        client.place_market_order("BTCUSDT", "BUY", "v5-don-BTC-B-1700000000-0", quote_qty=Decimal("100"))
    with pytest.raises(ReadOnlyExchangeError):
        client.get_order("BTCUSDT", "v5-don-BTC-B-1700000000-0")
    with pytest.raises(ReadOnlyExchangeError):
        client.my_trades("BTCUSDT", 123)
    assert session.request.call_count == 0


def test_binance_signing_decimal_formatting_and_full_order_post() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(
        200,
        {
            "symbol": "BTCUSDT",
            "orderId": 42,
            "clientOrderId": "v5-don-BTC-B-1700000000-0",
            "side": "BUY",
            "status": "FILLED",
            "origQty": "0.0000001",
            "executedQty": "0.0000001",
            "cummulativeQuoteQty": "0.005",
            "transactTime": 1700000000123,
            "fills": [
                {
                    "price": "50000",
                    "qty": "0.0000001",
                    "commission": "0.0000000001",
                    "commissionAsset": "BTC",
                    "tradeId": 99,
                }
            ],
        },
    )
    api_key = "test_key_abc"
    api_secret = "test_secret_xyz"
    client = BinanceSpot(
        "https://testnet.binance.vision",
        api_key=api_key,
        api_secret=api_secret,
        now_ms_fn=lambda: 1700000000000,
        session=session,
    )

    res = client.place_market_order(
        "BTCUSDT",
        "BUY",
        "v5-don-BTC-B-1700000000-0",
        quantity=Decimal("1E-7"),
    )
    assert res.order_id == 42
    assert res.executed_qty == Decimal("0.0000001")
    assert len(res.fills) == 1

    # Verify exact HMAC-SHA256 signature and plain non-scientific quantity string
    call_args = session.request.call_args
    assert call_args.args[0] == "POST"
    body = call_args.kwargs["data"]
    assert "1E-7" not in body and "1e-7" not in body
    assert "quantity=0.0000001" in body
    assert "newOrderRespType=FULL" in body
    assert call_args.kwargs["headers"]["X-MBX-APIKEY"] == api_key

    unsigned_part, sig_part = body.rsplit("&signature=", 1)
    expected_sig = hmac.new(
        api_secret.encode("utf-8"), unsigned_part.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    assert sig_part == expected_sig


@pytest.mark.parametrize(
    ("http_status", "payload", "headers", "exc_type"),
    [
        (400, {"code": -2013, "msg": "Order does not exist."}, {}, OrderNotFoundError),
        (401, {"code": -2014, "msg": "API-key format invalid."}, {}, AuthError),
        (401, {"code": -2015, "msg": "Invalid API-key, IP, or permissions."}, {}, AuthError),
        (400, {"code": -1022, "msg": "Signature not valid."}, {}, AuthError),
        (401, {}, {}, AuthError),
        (400, {"code": -1021, "msg": "Timestamp outside recvWindow."}, {}, TimestampError),
        (429, {"code": -1003, "msg": "Too many requests."}, {"Retry-After": "120"}, RateLimitError),
        (418, {"code": -1003, "msg": "IP banned."}, {"Retry-After": "300"}, RateLimitError),
        (400, {"code": -2010, "msg": "Account has insufficient balance."}, {}, OrderRejectedError),
    ],
)
def test_binance_error_code_mapping(
    http_status: int, payload: dict, headers: dict, exc_type: type[Exception]
) -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(http_status, payload, headers)
    client = BinanceSpot(
        "https://testnet.binance.vision",
        api_key="MY_TEST_API_KEY_123",
        api_secret="MY_TEST_API_SECRET_999",
        now_ms_fn=lambda: 1700000000000,
        session=session,
    )
    with pytest.raises(exc_type) as exc_info:
        client.get_order("BTCUSDT", "v5-don-BTC-B-1700000000-0")
    if exc_type is RateLimitError:
        err = exc_info.value
        assert isinstance(err, RateLimitError)
        assert err.status_code == http_status
        assert err.retry_after_s == int(headers["Retry-After"])
    # Ensure key and secret never leak in exception message
    assert "MY_TEST_API_KEY_123" not in str(exc_info.value)
    assert "MY_TEST_API_SECRET_999" not in str(exc_info.value)


def test_filters_notional_preferred_over_min_notional_and_fallback() -> None:
    # Both present -> NOTIONAL wins (minNotional=15, maxNotional=500, applyMaxToMarket=True)
    sym_both = {
        "symbol": "BTCUSDT",
        "baseAsset": "BTC",
        "quoteAsset": "USDT",
        "quoteAssetPrecision": 2,
        "quoteOrderQtyMarketAllowed": True,
        "filters": [
            {"filterType": "LOT_SIZE", "minQty": "0.0001", "maxQty": "100", "stepSize": "0.0001"},
            {
                "filterType": "MIN_NOTIONAL",
                "minNotional": "5.0",
                "applyToMarket": True,
            },
            {
                "filterType": "NOTIONAL",
                "minNotional": "15.0",
                "applyMinToMarket": True,
                "maxNotional": "500.0",
                "applyMaxToMarket": True,
            },
        ],
    }
    flt = parse_symbol_filters(sym_both)
    assert flt.min_notional == Decimal("15.0")
    assert flt.max_notional == Decimal("500.0")
    # 12 USDT is below NOTIONAL 15 (even though > MIN_NOTIONAL 5) -> skipped
    assert size_buy(Decimal("12"), Decimal("1000"), flt) is None
    # 600 USDT capped to maxNotional 500 and floored to quoteAssetPrecision=2
    sized = size_buy(Decimal("600.999"), Decimal("1000"), flt)
    assert sized is not None
    assert sized.quote_order_qty == Decimal("500.00")

    # Only legacy MIN_NOTIONAL present -> fallback works
    sym_legacy = {
        "symbol": "ETHUSDT",
        "baseAsset": "ETH",
        "quoteAsset": "USDT",
        "quoteAssetPrecision": 4,
        "quoteOrderQtyMarketAllowed": True,
        "filters": [
            {"filterType": "LOT_SIZE", "minQty": "0.001", "maxQty": "100", "stepSize": "0.001"},
            {"filterType": "MIN_NOTIONAL", "minNotional": "10.0", "applyToMarket": True},
        ],
    }
    flt_leg = parse_symbol_filters(sym_legacy)
    assert flt_leg.min_notional == Decimal("10.0")
    assert size_buy(Decimal("9.99"), Decimal("2000"), flt_leg) is None
    sized_leg = size_buy(Decimal("25.12349"), Decimal("2000"), flt_leg)
    assert sized_leg is not None
    assert sized_leg.quote_order_qty == Decimal("25.1234")


def test_market_lot_size_step_zero_uses_lot_size_and_enforces_both_bounds() -> None:
    sym_info = {
        "symbol": "BTCUSDT",
        "baseAsset": "BTC",
        "quoteAsset": "USDT",
        "quoteAssetPrecision": 8,
        "quoteOrderQtyMarketAllowed": False,  # Also verify fallback to buy by quantity
        "filters": [
            {"filterType": "LOT_SIZE", "minQty": "0.001", "maxQty": "50", "stepSize": "0.001"},
            {"filterType": "MARKET_LOT_SIZE", "minQty": "0.005", "maxQty": "2", "stepSize": "0.00000000"},
            {"filterType": "NOTIONAL", "minNotional": "10", "applyMinToMarket": True},
        ],
    }
    flt = parse_symbol_filters(sym_info)
    assert flt.effective_market_step() == Decimal("0.001")
    assert flt.effective_min_qty() == Decimal("0.005")
    assert flt.effective_max_qty() == Decimal("2")

    # Below MARKET_LOT_SIZE minQty (0.005) -> None
    assert size_sell(Decimal("0.0049"), Decimal("10000"), flt) is None
    # Above MARKET_LOT_SIZE maxQty (2) -> capped to 2
    s_max = size_sell(Decimal("3.5"), Decimal("10000"), flt)
    assert s_max is not None and s_max.quantity == Decimal("2")
    # Floored to LOT_SIZE step 0.001
    s_mid = size_sell(Decimal("0.1239"), Decimal("10000"), flt)
    assert s_mid is not None and s_mid.quantity == Decimal("0.123")

    # quoteOrderQtyMarketAllowed == False -> buys by base quantity floored to step
    b_qty = size_buy(Decimal("1234.56"), Decimal("10000"), flt)
    assert b_qty is not None
    assert b_qty.quote_order_qty is None
    assert b_qty.quantity == Decimal("0.123")


def test_fake_exchange_accepts_reused_client_order_id_after_filled() -> None:
    ex = FakeExchange(
        prices={"BTCUSDT": Decimal("50000")},
        balances={"USDT": Decimal("5000"), "BTC": Decimal("0")},
    )
    cid = "v5-don-BTC-B-1700000000-0"
    r1 = ex.place_market_order("BTCUSDT", "BUY", cid, quote_qty=Decimal("1000"))
    assert r1.status == "FILLED"
    # Blindly reusing the same clientOrderId after FILLED MUST create a second order!
    r2 = ex.place_market_order("BTCUSDT", "BUY", cid, quote_qty=Decimal("1000"))
    assert r2.status == "FILLED"
    assert r2.order_id != r1.order_id
    assert len(ex.order_history) == 2
    assert len(ex.orders_by_cid[cid]) == 2


def test_binance_get_order_uses_orig_client_order_id_param() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(
        200,
        {
            "symbol": "BTCUSDT",
            "orderId": 77,
            "clientOrderId": "v5-don-BTC-B-1700000000-0",
            "side": "BUY",
            "status": "FILLED",
            "origQty": "0.02",
            "executedQty": "0.02",
            "cummulativeQuoteQty": "1000",
            "updateTime": 1700000005000,
        },
    )
    client = BinanceSpot(
        "https://testnet.binance.vision",
        api_key="k",
        api_secret="s",
        now_ms_fn=lambda: 1700000000000,
        session=session,
    )
    res = client.get_order("BTCUSDT", "v5-don-BTC-B-1700000000-0")
    assert res.order_id == 77
    assert res.fills == []
    url = session.request.call_args.args[1]
    qs = parse_qs(urlparse(url).query)
    assert qs["symbol"] == ["BTCUSDT"]
    assert qs["origClientOrderId"] == ["v5-don-BTC-B-1700000000-0"]
