"""Unit tests for CCXT exchange service, safety rules, and paper trading."""

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import ccxt.async_support as ccxt
import pytest

from financial_bot.config import Settings
from financial_bot.domain.models import OrderSide, OrderStatus, OrderType
from financial_bot.services.exchange import (
    ExchangeService,
    ExchangeServiceError,
    SecurityViolationError,
)


@pytest.mark.asyncio
async def test_security_violation_on_withdrawal(
    paper_exchange: ExchangeService,
) -> None:
    """Verify that any attempt to execute withdrawals is strictly blocked."""
    with pytest.raises(SecurityViolationError, match="strictly forbidden"):
        await paper_exchange.withdraw(amount=1.0, address="test_address")


@pytest.mark.asyncio
async def test_fetch_ticker_live_success(
    test_settings: Settings, mock_ccxt_client: AsyncMock
) -> None:
    """Verify ticker retrieval from CCXT client."""
    service = ExchangeService(settings=test_settings, client=mock_ccxt_client)
    ticker = await service.fetch_ticker("LTC/USDT")
    assert ticker.symbol == "LTC/USDT"
    assert ticker.last == Decimal("70.0")
    assert ticker.bid == Decimal("69.95")
    assert ticker.ask == Decimal("70.05")
    mock_ccxt_client.fetch_ticker.assert_awaited_once_with("LTC/USDT")


@pytest.mark.asyncio
async def test_fetch_ticker_rate_limit_retry(
    test_settings: Settings, mock_ccxt_client: AsyncMock
) -> None:
    """Verify handling and retrying of HTTP 429 rate limit exceeded."""
    mock_ccxt_client.fetch_ticker.side_effect = [
        ccxt.RateLimitExceeded("Rate limited"),
        {
            "symbol": "LTC/USDT",
            "last": 71.5,
            "bid": 71.4,
            "ask": 71.6,
            "timestamp": 1700000000100,
        },
    ]
    service = ExchangeService(settings=test_settings, client=mock_ccxt_client)
    ticker = await service.fetch_ticker("LTC/USDT")
    assert ticker.last == Decimal("71.5")
    assert mock_ccxt_client.fetch_ticker.await_count == 2


@pytest.mark.asyncio
async def test_fetch_ticker_network_drop_cached_fallback(
    test_settings: Settings, mock_ccxt_client: AsyncMock
) -> None:
    """Verify network drop falls back to cached ticker in dry-run mode."""
    service = ExchangeService(settings=test_settings, client=mock_ccxt_client)
    # First successful call caches ticker
    await service.fetch_ticker("LTC/USDT")

    # Subsequent failures
    mock_ccxt_client.fetch_ticker.side_effect = ccxt.NetworkError("Drop")
    ticker = await service.fetch_ticker("LTC/USDT")
    assert ticker.last == Decimal("70.0")


@pytest.mark.asyncio
async def test_fetch_ticker_live_error_raises(
    test_settings: Settings, mock_ccxt_client: AsyncMock
) -> None:
    """Verify error raised on live failure when no cache is available."""
    test_settings.DRY_RUN = False
    mock_ccxt_client.fetch_ticker.side_effect = ccxt.RequestTimeout("Timeout")
    service = ExchangeService(settings=test_settings, client=mock_ccxt_client)
    with pytest.raises(ExchangeServiceError, match="Failed to fetch ticker"):
        await service.fetch_ticker("LTC/USDT")


@pytest.mark.asyncio
async def test_paper_trading_balances_and_order_flow(
    paper_exchange: ExchangeService,
) -> None:
    """Test full cycle of paper trading order creation, matching, and PnL."""
    balances = await paper_exchange.fetch_balances()
    assert balances["USDT"].free == Decimal("50.00")
    assert balances["USDT"].used == Decimal("0.0")

    mock_ticker_client = AsyncMock()
    mock_ticker_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1000,
    }
    paper_exchange._client = mock_ticker_client
    await paper_exchange.fetch_ticker()

    balances_after = await paper_exchange.fetch_balances()
    assert balances_after["LTC"].free > Decimal("0.0")

    buy_order = await paper_exchange.create_order(
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        amount=Decimal("0.1"),
        price=Decimal("68.00"),
    )
    assert buy_order.id.startswith("paper-")
    assert buy_order.status == OrderStatus.OPEN
    open_orders = await paper_exchange.fetch_open_orders()
    assert len(open_orders) == 1

    filled = paper_exchange.match_paper_orders(Decimal("67.50"))
    assert len(filled) == 1
    assert filled[0].status == OrderStatus.CLOSED

    sell_order = await paper_exchange.create_order(
        symbol="LTC/USDT",
        side=OrderSide.SELL,
        order_type=OrderType.LIMIT,
        amount=Decimal("0.1"),
        price=Decimal("72.00"),
    )
    assert sell_order.status == OrderStatus.OPEN

    filled_sell = paper_exchange.match_paper_orders(Decimal("73.00"))
    assert len(filled_sell) == 1
    assert filled_sell[0].status == OrderStatus.CLOSED


@pytest.mark.asyncio
async def test_paper_trading_insufficient_balance(
    paper_exchange: ExchangeService,
) -> None:
    """Verify rejection when paper trading balance is insufficient."""
    with pytest.raises(
        ExchangeServiceError, match="Insufficient USDT balance"
    ):
        await paper_exchange.create_order(
            symbol="LTC/USDT",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            amount=Decimal("100.0"),
            price=Decimal("70.00"),
        )

    with pytest.raises(ExchangeServiceError, match="Insufficient LTC balance"):
        await paper_exchange.create_order(
            symbol="LTC/USDT",
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT,
            amount=Decimal("100.0"),
            price=Decimal("70.00"),
        )


@pytest.mark.asyncio
async def test_paper_trading_cancel_order(
    paper_exchange: ExchangeService,
) -> None:
    """Verify canceling paper orders refunds the reserved balance."""
    order = await paper_exchange.create_order(
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        amount=Decimal("0.2"),
        price=Decimal("65.00"),
    )
    canceled = await paper_exchange.cancel_order(order.id, "LTC/USDT")
    assert canceled.status == OrderStatus.CANCELED

    # Canceling an already canceled order returns it directly
    already_canceled = await paper_exchange.cancel_order(order.id, "LTC/USDT")
    assert already_canceled.status == OrderStatus.CANCELED

    with pytest.raises(
        ExchangeServiceError, match="Order non-existent not found"
    ):
        await paper_exchange.cancel_order("non-existent", "LTC/USDT")


@pytest.mark.asyncio
async def test_paper_trading_cancel_sell_order(
    paper_exchange: ExchangeService,
) -> None:
    """Verify canceling paper SELL order refunds reserved base asset."""
    # First allocate LTC
    mock_ticker_client = AsyncMock()
    mock_ticker_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1000,
    }
    paper_exchange._client = mock_ticker_client
    await paper_exchange.fetch_ticker()

    sell_order = await paper_exchange.create_order(
        symbol="LTC/USDT",
        side=OrderSide.SELL,
        order_type=OrderType.LIMIT,
        amount=Decimal("0.1"),
        price=Decimal("75.00"),
    )
    canceled = await paper_exchange.cancel_order(sell_order.id, "LTC/USDT")
    assert canceled.status == OrderStatus.CANCELED


@pytest.mark.asyncio
async def test_live_trading_operations(
    test_settings: Settings, mock_ccxt_client: AsyncMock
) -> None:
    """Verify live order operations through CCXT client."""
    test_settings.DRY_RUN = False
    service = ExchangeService(settings=test_settings, client=mock_ccxt_client)

    balances = await service.fetch_balances()
    assert balances["USDT"].free == Decimal("50.0")
    assert balances["LTC"].free == Decimal("0.714")

    order = await service.create_order(
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        amount=Decimal("0.1"),
        price=Decimal("68.0"),
    )
    assert order.id == "mock-order-1"
    assert order.status == OrderStatus.OPEN

    canceled = await service.cancel_order("mock-order-1", "LTC/USDT")
    assert canceled.status == OrderStatus.CANCELED

    mock_ccxt_client.fetch_open_orders.return_value = [
        {
            "id": "mock-open-1",
            "symbol": "LTC/USDT",
            "side": "buy",
            "type": "limit",
            "price": 68.0,
            "amount": 0.1,
            "status": "open",
            "filled": 0.0,
            "remaining": 0.1,
            "cost": 6.8,
        }
    ]
    open_orders = await service.fetch_open_orders("LTC/USDT")
    assert len(open_orders) == 1
    assert open_orders[0].id == "mock-open-1"

    await service.close()
    mock_ccxt_client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_live_trading_error_handling(
    test_settings: Settings, mock_ccxt_client: AsyncMock
) -> None:
    """Verify exception wrapping in live mode."""
    test_settings.DRY_RUN = False
    service = ExchangeService(settings=test_settings, client=mock_ccxt_client)

    mock_ccxt_client.fetch_balance.side_effect = Exception(
        "Balance fetch error"
    )
    with pytest.raises(ExchangeServiceError, match="Failed to fetch balances"):
        await service.fetch_balances()

    mock_ccxt_client.create_order.side_effect = Exception("Order create error")
    with pytest.raises(ExchangeServiceError, match="Failed to create order"):
        await service.create_order(
            "LTC/USDT",
            OrderSide.BUY,
            OrderType.LIMIT,
            Decimal("0.1"),
            Decimal("68.0"),
        )

    mock_ccxt_client.cancel_order.side_effect = Exception("Cancel error")
    with pytest.raises(ExchangeServiceError, match="Failed to cancel order"):
        await service.cancel_order("123", "LTC/USDT")

    mock_ccxt_client.fetch_open_orders.side_effect = Exception(
        "Open orders error"
    )
    with pytest.raises(
        ExchangeServiceError, match="Failed to fetch open orders"
    ):
        await service.fetch_open_orders("LTC/USDT")


def test_exchange_get_client_instantiation(test_settings: Settings) -> None:
    """Verify lazy CCXT client instantiation and sandbox configuration."""
    service = ExchangeService(settings=test_settings)
    with patch("ccxt.async_support.bybit") as mock_bybit:
        instance = AsyncMock()
        instance.set_sandbox_mode = MagicMock()
        mock_bybit.return_value = instance
        client = service._get_client()
        assert client == instance
        instance.set_sandbox_mode.assert_called_once_with(True)


def test_match_paper_orders_when_not_dry_run(
    test_settings: Settings,
) -> None:
    """Verify match_paper_orders returns empty list if not dry-run."""
    test_settings.DRY_RUN = False
    service = ExchangeService(settings=test_settings)
    assert service.match_paper_orders(Decimal("70.00")) == []


def test_get_symbol_rules_and_fallbacks(test_settings: Settings) -> None:
    """Verify precision resolution for known, CCXT, and unknown symbols."""
    service = ExchangeService(settings=test_settings)

    btc_rules = service.get_symbol_rules("BTC/USDT")
    assert btc_rules["step_size"] == Decimal("0.00001")
    assert btc_rules["tick_size"] == Decimal("0.01")
    assert btc_rules["min_notional"] == Decimal("5.00")

    eth_rules = service.get_symbol_rules("ETH/USDT")
    assert eth_rules["step_size"] == Decimal("0.0001")

    unknown_rules = service.get_symbol_rules("UNKNOWN/USDT")
    assert unknown_rules["step_size"] == test_settings.STEP_SIZE

    mock_client = MagicMock()
    mock_client.markets = {
        "DOGE/USDT": {
            "precision": {"amount": 0.1, "price": 0.0001},
            "limits": {"cost": {"min": 6.0}},
        },
        "INT_PREC/USDT": {
            "precision": {"amount": 4, "price": 2},
            "limits": {"cost": {}},
        },
    }
    client_service = ExchangeService(
        settings=test_settings, client=mock_client
    )
    doge_rules = client_service.get_symbol_rules("DOGE/USDT")
    assert doge_rules["step_size"] == Decimal("0.1")
    assert doge_rules["tick_size"] == Decimal("0.0001")
    assert doge_rules["min_notional"] == Decimal("6.0")

    int_rules = client_service.get_symbol_rules("INT_PREC/USDT")
    assert int_rules["step_size"] == Decimal("0.0001")
    assert int_rules["tick_size"] == Decimal("0.01")


@pytest.mark.asyncio
async def test_fetch_open_orders_multi_symbol(
    test_settings: Settings, mock_ccxt_client: AsyncMock
) -> None:
    """Verify fetching open orders with and without symbol filters."""
    test_settings.DRY_RUN = True
    paper_svc = ExchangeService(settings=test_settings)
    await paper_svc.create_order(
        "LTC/USDT",
        OrderSide.BUY,
        OrderType.LIMIT,
        Decimal("0.1"),
        Decimal("65.0"),
    )
    await paper_svc.create_order(
        "BTC/USDT",
        OrderSide.BUY,
        OrderType.LIMIT,
        Decimal("0.0005"),
        Decimal("60000.0"),
    )

    all_orders = await paper_svc.fetch_open_orders()
    assert len(all_orders) == 2

    ltc_orders = await paper_svc.fetch_open_orders("LTC/USDT")
    assert len(ltc_orders) == 1
    assert ltc_orders[0].symbol == "LTC/USDT"

    test_settings.DRY_RUN = False
    mock_ccxt_client.fetch_open_orders.return_value = [
        {
            "id": "live-1",
            "symbol": "BTC/USDT",
            "side": "buy",
            "type": "limit",
            "price": 60000.0,
            "amount": 0.001,
            "status": "open",
        }
    ]
    live_svc = ExchangeService(settings=test_settings, client=mock_ccxt_client)
    live_orders = await live_svc.fetch_open_orders()
    assert len(live_orders) == 1
    assert live_orders[0].symbol == "BTC/USDT"

    filtered_live = await live_svc.fetch_open_orders("BTC/USDT")
    assert len(filtered_live) == 1
    mock_ccxt_client.fetch_open_orders.assert_awaited_with("BTC/USDT")


@pytest.mark.asyncio
async def test_live_multi_asset_balances(test_settings: Settings) -> None:
    """Test fetching all non-zero balances from live CCXT client."""
    test_settings.DRY_RUN = False
    mock_client = AsyncMock()
    mock_client.fetch_balance.return_value = {
        "total": {"USDT": 100.0, "LTC": 0.5, "DOGE": 500.0, "EMPTY": 0.0},
        "free": {"USDT": 80.0, "LTC": 0.3, "DOGE": 400.0, "EMPTY": 0.0},
        "used": {"USDT": 20.0, "LTC": 0.2, "DOGE": 100.0, "EMPTY": 0.0},
    }
    svc = ExchangeService(settings=test_settings, client=mock_client)
    bals = await svc.fetch_balances()
    assert "USDT" in bals
    assert "LTC" in bals
    assert "DOGE" in bals
    assert "EMPTY" not in bals
    assert bals["DOGE"].free == Decimal("400.0")
    assert bals["DOGE"].total == Decimal("500.0")


@pytest.mark.asyncio
async def test_discover_tradeable_balance_assets(
    test_settings: Settings,
) -> None:
    """Test discovering tradeable pairs for wallet assets."""
    test_settings.DRY_RUN = False
    mock_client = AsyncMock()
    mock_client.fetch_balance.return_value = {
        "total": {"USDT": 100.0, "BTC": 0.01, "SOL": 2.0, "UNKNOWN": 5.0},
        "free": {"USDT": 100.0, "BTC": 0.01, "SOL": 2.0, "UNKNOWN": 5.0},
        "used": {"USDT": 0.0, "BTC": 0.0, "SOL": 0.0, "UNKNOWN": 0.0},
    }
    mock_client.markets = {
        "BTC/USDT": {"symbol": "BTC/USDT"},
        "SOL/USDT": {"symbol": "SOL/USDT"},
    }
    svc = ExchangeService(settings=test_settings, client=mock_client)
    discovered = await svc.discover_tradeable_balance_assets("USDT")
    assert "BTC/USDT" in discovered
    assert "SOL/USDT" in discovered
    assert "UNKNOWN/USDT" not in discovered
    assert "USDT/USDT" not in discovered

    # When markets attribute is not present/None, fallback accepts the pair
    mock_client.markets = None
    discovered_fallback = await svc.discover_tradeable_balance_assets("USDT")
    assert "UNKNOWN/USDT" in discovered_fallback


@pytest.mark.asyncio
async def test_fetch_market_stats_unlisted_symbol_returns_zero_fallback(
    test_settings: Settings,
) -> None:
    """Regression test: verify unlisted/delisted coins return 0.0 price.

    Ensures delisted tokens (e.g. BCX/USDT) do not return an arbitrary
    placeholder price like 100.00, which causes massive phantom overvaluation.
    """
    mock_client = AsyncMock()
    mock_client.fetch_ticker.side_effect = Exception(
        "binance does not have market symbol BCX/USDT"
    )
    svc = ExchangeService(settings=test_settings, client=mock_client)
    stats = await svc.fetch_market_stats("BCX/USDT")
    assert stats["last_price"] == Decimal("0.0")
    assert stats["volume_24h_usd"] == Decimal("0.00")
    assert stats["price_change_24h_pct"] == Decimal("0.00")
    assert stats["volatility_24h_pct"] == Decimal("0.00")


@pytest.mark.asyncio
async def test_fetch_balances_bybit_10005_fallback(
    test_settings: Settings,
) -> None:
    """Verify Bybit 10005 PermissionDenied falls back to coins balance."""
    test_settings.EXCHANGE = "bybit"
    test_settings.DRY_RUN = False
    mock_client = AsyncMock()
    mock_client.fetch_balance.side_effect = Exception(
        'bybit {"retCode":10005,"retMsg":"Permission denied"}'
    )
    mock_client.privateGetV5AssetTransferQueryAccountCoinsBalance = AsyncMock(
        return_value={
            "result": {
                "balance": [
                    {
                        "coin": "USDT",
                        "transferBalance": "100",
                        "walletBalance": "100",
                    },
                    {
                        "coin": "BTC",
                        "transferBalance": "0.1",
                        "walletBalance": "0.2",
                    },
                ]
            }
        }
    )
    svc = ExchangeService(settings=test_settings, client=mock_client)
    balances = await svc.fetch_balances()
    assert balances["USDT"].free == Decimal("100")
    assert balances["USDT"].total == Decimal("100")
    assert balances["USDT"].used == Decimal("0")
    assert balances["BTC"].free == Decimal("0.1")
    assert balances["BTC"].total == Decimal("0.2")
    assert balances["BTC"].used == Decimal("0.1")


@pytest.mark.asyncio
async def test_fetch_daily_closes_sorting_and_error_fallback(
    test_settings: Settings,
) -> None:
    """Verify fetch_daily_closes sorts chronologically and handles errors."""
    mock_client = AsyncMock()
    mock_client.fetch_ohlcv.return_value = [
        [1700086400000, 100.0, 105.0, 99.0, 104.5, 500.0],
        [1700000000000, 98.0, 101.0, 97.0, 100.0, 450.0],
        [1700172800000, 104.5, 106.0, 102.0, 0.0, 10.0],
    ]
    svc = ExchangeService(settings=test_settings, client=mock_client)
    closes = await svc.fetch_daily_closes("BTC/USDT", limit=5)
    assert closes == [Decimal("100.0"), Decimal("104.5")]

    # Non-list payload returns []
    mock_client.fetch_ohlcv.return_value = None
    assert await svc.fetch_daily_closes("BTC/USDT") == []

    # Exception returns [] cleanly
    mock_client.fetch_ohlcv.side_effect = RuntimeError("exchange down")
    assert await svc.fetch_daily_closes("BTC/USDT") == []


@pytest.mark.asyncio
async def test_bybit_none_fields_parsing(
    test_settings: Settings, mock_ccxt_client: AsyncMock
) -> None:
    """Verify Bybit V5 None fields do not crash order parsing."""
    test_settings.DRY_RUN = False
    service = ExchangeService(settings=test_settings, client=mock_ccxt_client)

    mock_ccxt_client.create_order.return_value = {
        "id": "bybit-1",
        "symbol": "LTC/USDT",
        "status": None,
        "filled": None,
        "remaining": None,
        "cost": None,
    }
    created = await service.create_order(
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        amount=Decimal("0.5"),
        price=Decimal("70.00"),
    )
    assert created.id == "bybit-1"
    assert created.status == OrderStatus.OPEN
    assert created.filled == Decimal("0.0")
    assert created.remaining == Decimal("0.5")
    assert created.cost == Decimal("0.0")

    mock_ccxt_client.create_order.return_value = {
        "id": "bybit-2",
        "status": "rejected",
        "filled": "",
        "remaining": 0,
        "cost": None,
    }
    rejected = await service.create_order(
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        amount=Decimal("0.2"),
        price=Decimal("70.00"),
    )
    assert rejected.status == OrderStatus.CANCELED
    assert rejected.filled == Decimal("0.0")
    assert rejected.remaining == Decimal("0")

    mock_ccxt_client.create_order.return_value = {
        "id": "bybit-3",
        "status": "unknown_state",
        "filled": None,
        "remaining": None,
        "cost": None,
    }
    unknown = await service.create_order(
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        amount=Decimal("0.1"),
        price=Decimal("70.00"),
    )
    assert unknown.status == OrderStatus.OPEN

    mock_ccxt_client.cancel_order.return_value = {
        "id": None,
        "side": None,
        "type": None,
        "price": None,
        "amount": None,
        "filled": None,
        "remaining": None,
        "cost": None,
    }
    canceled = await service.cancel_order("bybit-1", "LTC/USDT")
    assert canceled.id == "bybit-1"
    assert canceled.side == OrderSide.BUY
    assert canceled.order_type == OrderType.LIMIT
    assert canceled.price == Decimal("0.0")
    assert canceled.amount == Decimal("0.0")
    assert canceled.status == OrderStatus.CANCELED

    mock_ccxt_client.fetch_open_orders.return_value = [
        {
            "id": "bybit-open-1",
            "symbol": None,
            "side": None,
            "type": None,
            "price": None,
            "amount": None,
            "status": None,
            "filled": None,
            "remaining": None,
            "cost": None,
        }
    ]
    open_orders = await service.fetch_open_orders("LTC/USDT")
    assert len(open_orders) == 1
    assert open_orders[0].status == OrderStatus.OPEN
    assert open_orders[0].side == OrderSide.BUY
    assert open_orders[0].order_type == OrderType.LIMIT
    assert open_orders[0].price == Decimal("0.0")
    assert open_orders[0].remaining == Decimal("0.0")

    mock_ccxt_client.fetch_order.return_value = {
        "id": "bybit-open-1",
        "symbol": None,
        "side": None,
        "type": None,
        "price": None,
        "average": None,
        "amount": None,
        "status": "expired",
        "filled": None,
        "remaining": None,
        "cost": None,
        "fee": {"cost": None},
    }
    fetched = await service.fetch_order("bybit-open-1", "LTC/USDT")
    assert fetched is not None
    assert fetched.status == OrderStatus.CANCELED
    assert fetched.fee == Decimal("0.0")
    assert fetched.price == Decimal("0.0")


@pytest.mark.asyncio
async def test_paper_market_order_immediate_fill(
    paper_exchange: ExchangeService,
) -> None:
    """Verify paper OrderType.MARKET fills immediately with fee deducted."""
    order = await paper_exchange.create_order(
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        amount=Decimal("0.500"),
        price=Decimal("70.00"),
    )
    assert order.status == OrderStatus.CLOSED
    assert order.filled == Decimal("0.500")
    assert order.remaining == Decimal("0.0")
    assert order.cost == Decimal("35.00")
    assert order.fee == Decimal("0.000")

    balances = await paper_exchange.fetch_balances()
    assert balances["USDT"].free == Decimal("15.00")
    assert balances["USDT"].used == Decimal("0.0")
    assert balances["LTC"].free == Decimal("0.500")
    assert balances["LTC"].total == Decimal("0.500")

    # Market sell immediately converts base back to quote minus fee
    sell_order = await paper_exchange.create_order(
        symbol="LTC/USDT",
        side=OrderSide.SELL,
        order_type=OrderType.MARKET,
        amount=Decimal("0.500"),
        price=Decimal("80.00"),
    )
    assert sell_order.status == OrderStatus.CLOSED
    assert sell_order.cost == Decimal("40.00")
    assert sell_order.fee == Decimal("0.04")
    balances_after = await paper_exchange.fetch_balances()
    assert balances_after["LTC"].free == Decimal("0.000")
    assert balances_after["USDT"].free == Decimal("54.96")
    assert balances_after["USDT"].used == Decimal("0.0")

    fetched = await paper_exchange.fetch_order(order.id, "LTC/USDT")
    assert fetched is not None
    assert fetched.status == OrderStatus.CLOSED


def test_exchange_get_client_credentials_proxy_and_unsupported(
    test_settings: Settings,
) -> None:
    """Verify unsupported exchange error, credentials, and SOCKS5 proxy."""
    bad_settings = test_settings.model_copy(
        update={"EXCHANGE": "nonexistent_exchange_xyz"}
    )
    bad_svc = ExchangeService(settings=bad_settings)
    with pytest.raises(ExchangeServiceError, match="Unsupported exchange"):
        bad_svc._get_client()

    cred_settings = test_settings.model_copy(
        update={
            "DRY_RUN": False,
            "SANDBOX_MODE": False,
            "API_KEY": "k",
            "API_SECRET": "s",
            "SOCKS5_PROXY": "socks5://127.0.0.1:1080",
        }
    )
    cred_svc = ExchangeService(settings=cred_settings)
    with patch("ccxt.async_support.bybit") as mock_bybit:
        mock_bybit.return_value = MagicMock()
        cred_svc._get_client()
        called_cfg = mock_bybit.call_args.args[0]
        assert called_cfg["apiKey"] == "k"
        assert called_cfg["secret"] == "s"
        assert called_cfg["socksProxy"] == "socks5://127.0.0.1:1080"


@pytest.mark.asyncio
async def test_fetch_balances_dry_run_fallback_on_error(
    test_settings: Settings, mock_ccxt_client: AsyncMock
) -> None:
    """Verify force_real failure in dry-run falls back to paper balances."""
    mock_ccxt_client.fetch_balance.side_effect = RuntimeError("auth error")
    svc = ExchangeService(settings=test_settings, client=mock_ccxt_client)
    bals = await svc.fetch_balances(force_real=True)
    assert "USDT" in bals
    assert bals["USDT"].free == Decimal("50.00")
