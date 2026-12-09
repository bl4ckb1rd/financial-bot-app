"""Unit tests for grid trading algorithm, risk guard, and state tracking."""

from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from financial_bot.domain.models import (
    GridLevel,
    Order,
    OrderSide,
    OrderStatus,
    OrderType,
    SentimentResult,
)
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.storage import StorageService
from financial_bot.services.strategy import GridStrategyService


@pytest.mark.asyncio
async def test_strategy_start_and_setup_grid(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify grid deployment around market price."""
    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1000,
    }
    grid_strategy.exchange._client = mock_client

    await grid_strategy.start()
    assert grid_strategy.is_running is True
    assert len(grid_strategy.grid_levels) == 5
    assert len(grid_strategy.active_orders) > 0

    state = await grid_strategy.get_state()
    assert state.is_running is True
    assert state.open_orders_count == len(grid_strategy.active_orders)
    assert state.total_equity_usd > Decimal("0.0")

    # Start when already running should be a no-op
    await grid_strategy.start()
    assert grid_strategy.is_running is True


@pytest.mark.asyncio
async def test_strategy_risk_guard_suppresses_buys(
    grid_strategy: GridStrategyService,
    bearish_high_risk_sentiment: SentimentResult,
) -> None:
    """Verify that BEARISH sentiment with HIGH risk suppresses buy orders."""
    with patch.object(
        grid_strategy.sentiment_service,
        "get_latest_sentiment",
        AsyncMock(return_value=bearish_high_risk_sentiment),
    ):
        mock_client = AsyncMock()
        mock_client.fetch_ticker.return_value = {
            "symbol": "LTC/USDT",
            "last": 70.0,
            "bid": 69.9,
            "ask": 70.1,
            "timestamp": 1000,
        }
        grid_strategy.exchange._client = mock_client

        await grid_strategy.start()
        buy_orders = [
            o
            for o in grid_strategy.active_orders.values()
            if o.side == OrderSide.BUY
        ]
        assert len(buy_orders) == 0


@pytest.mark.asyncio
async def test_strategy_dynamic_bounds_recenter(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify grid bounds dynamically adapt when price is out of range."""
    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 100.0,
        "bid": 99.9,
        "ask": 100.1,
        "timestamp": 1000,
    }
    grid_strategy.exchange._client = mock_client

    await grid_strategy.start()
    assert grid_strategy.grid_levels[0].buy_price >= Decimal("80.00")


@pytest.mark.asyncio
async def test_emergency_stop(grid_strategy: GridStrategyService) -> None:
    """Verify emergency stop cancels all open orders and halts engine."""
    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1000,
    }
    grid_strategy.exchange._client = mock_client

    await grid_strategy.start()
    assert len(grid_strategy.active_orders) > 0

    await grid_strategy.stop()
    assert grid_strategy.is_running is False
    assert len(grid_strategy.active_orders) == 0
    open_orders = await grid_strategy.exchange.fetch_open_orders()
    assert len(open_orders) == 0


@pytest.mark.asyncio
async def test_emergency_stop_cancel_order_exception(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify emergency stop continues gracefully if an order cancel fails."""
    grid_strategy.is_running = True
    fake_order = Order(
        id="order-to-fail",
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("60.00"),
        amount=Decimal("0.1"),
        status=OrderStatus.OPEN,
    )
    grid_strategy.active_orders[fake_order.id] = fake_order

    with patch.object(
        grid_strategy.exchange,
        "cancel_order",
        side_effect=RuntimeError("Cancel network error"),
    ):
        await grid_strategy.stop()
        assert grid_strategy.is_running is False
        assert len(grid_strategy.active_orders) == 0


@pytest.mark.asyncio
async def test_order_fill_and_rebalancing(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify order fill triggers pair replacement and PnL calculation."""
    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1000,
    }
    grid_strategy.exchange._client = mock_client

    await grid_strategy.start()

    # Find an active buy order
    buy_orders = [
        o
        for o in grid_strategy.active_orders.values()
        if o.side == OrderSide.BUY
    ]
    if buy_orders:
        target_buy = buy_orders[0]
        # Drop price to fill buy order
        mock_client.fetch_ticker.return_value["last"] = float(
            target_buy.price - Decimal("1.0")
        )
        await grid_strategy.tick()

        sell_orders = [
            o
            for o in grid_strategy.active_orders.values()
            if o.side == OrderSide.SELL
        ]
        assert len(sell_orders) > 0

    # Rise price to fill sell order
    sell_orders = [
        o
        for o in grid_strategy.active_orders.values()
        if o.side == OrderSide.SELL
    ]
    if sell_orders:
        target_sell = sell_orders[0]
        mock_client.fetch_ticker.return_value["last"] = float(
            target_sell.price + Decimal("5.0")
        )
        await grid_strategy.tick()
        assert len(grid_strategy.trade_history) > 0
        assert grid_strategy.realized_pnl > Decimal("0.0")


@pytest.mark.asyncio
async def test_order_fill_sell_with_bearish_high_risk(
    grid_strategy: GridStrategyService,
    bearish_high_risk_sentiment: SentimentResult,
) -> None:
    """Verify sell fill under bearish/high risk halts new buys."""
    fake_sell = Order(
        id="test-sell-bearish",
        symbol="LTC/USDT",
        side=OrderSide.SELL,
        order_type=OrderType.LIMIT,
        price=Decimal("75.00"),
        amount=Decimal("0.1"),
        status=OrderStatus.OPEN,
    )
    grid_strategy.active_orders[fake_sell.id] = fake_sell

    with patch.object(
        grid_strategy.sentiment_service,
        "get_latest_sentiment",
        AsyncMock(return_value=bearish_high_risk_sentiment),
    ):
        await grid_strategy._handle_order_fill(fake_sell)
        assert len(grid_strategy.trade_history) > 0
        # No replacement buy order should have been dispatched
        assert len(grid_strategy.active_orders) == 0


@pytest.mark.asyncio
async def test_tick_when_not_running(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify tick does nothing when bot is stopped."""
    grid_strategy.is_running = False
    await grid_strategy.tick()
    assert grid_strategy._last_ticker is None


@pytest.mark.asyncio
async def test_live_mode_reconciliation(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify live mode open order reconciliation on tick."""
    grid_strategy.settings.DRY_RUN = False
    grid_strategy.is_running = True

    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1000,
    }
    mock_client.fetch_open_orders.return_value = []
    mock_client.create_order.return_value = {
        "id": "mock-live-new",
        "symbol": "LTC/USDT",
        "side": "sell",
        "type": "limit",
        "price": 72.0,
        "amount": 0.1,
        "status": "open",
        "filled": 0.0,
        "remaining": 0.1,
        "cost": 0.0,
    }
    grid_strategy.exchange._client = mock_client
    grid_strategy.exchange._dry_run = False

    fake_order = Order(
        id="live-order-1",
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("68.00"),
        amount=Decimal("0.1"),
        status=OrderStatus.OPEN,
    )
    grid_strategy.active_orders[fake_order.id] = fake_order

    # Tick detects order is no longer in open_orders -> treats as filled
    await grid_strategy.tick()
    assert "live-order-1" not in grid_strategy.active_orders


@pytest.mark.asyncio
async def test_dispatch_order_invalid_sizing(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify _dispatch_order returns None when sizing validation fails."""
    order = await grid_strategy._dispatch_order(
        side=OrderSide.BUY,
        price=Decimal("70.00"),
        amount=Decimal("0.001"),  # 0.07 USDT < 5.00 USDT
    )
    assert order is None


@pytest.mark.asyncio
async def test_strategy_reboot_recovery(
    grid_strategy: GridStrategyService,
    tmp_path: Path,
) -> None:
    """Verify state, grid levels, and orders are restored after restart."""
    db_file = tmp_path / "recov.db"
    audit_file = tmp_path / "recov_audit.jsonl"
    storage_settings = grid_strategy.settings.model_copy(
        update={"DB_PATH": str(db_file), "AUDIT_LOG_PATH": str(audit_file)}
    )
    storage = StorageService(settings=storage_settings)

    # Pre-populate storage with active grid and order
    order = Order(
        id="persisted-order-1",
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("65.00"),
        amount=Decimal("0.200"),
        status=OrderStatus.OPEN,
    )
    storage.save_order(order)
    levels = [
        GridLevel(
            index=0,
            buy_price=Decimal("65.00"),
            sell_price=Decimal("70.00"),
            qty=Decimal("0.200"),
            active_order_id="persisted-order-1",
        )
    ]
    storage.save_grid_levels(levels)

    # Initialize new strategy instance pointing to the same storage
    recovered_strategy = GridStrategyService(
        settings=storage_settings,
        exchange=grid_strategy.exchange,
        sentiment_service=grid_strategy.sentiment_service,
        storage=storage,
    )

    assert len(recovered_strategy.grid_levels) == 1
    assert "persisted-order-1" in recovered_strategy.active_orders

    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 68.0,
        "bid": 67.9,
        "ask": 68.1,
        "timestamp": 2000,
    }
    recovered_strategy.exchange._client = mock_client

    # Start should resume rather than regenerating fresh grid
    await recovered_strategy.start()
    assert len(recovered_strategy.grid_levels) == 1
    assert "persisted-order-1" in recovered_strategy.active_orders


@pytest.mark.asyncio
async def test_strategy_reboot_recovery_with_offline_fill(
    grid_strategy: GridStrategyService,
    tmp_path: Path,
) -> None:
    """Verify order filled while bot was offline triggers rebalancing."""
    db_file = tmp_path / "offline_fill.db"
    audit_file = tmp_path / "offline_audit.jsonl"
    storage_settings = grid_strategy.settings.model_copy(
        update={
            "DB_PATH": str(db_file),
            "AUDIT_LOG_PATH": str(audit_file),
            "DRY_RUN": False,
        }
    )
    storage = StorageService(settings=storage_settings)

    order = Order(
        id="offline-buy-1",
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("65.00"),
        amount=Decimal("0.200"),
        status=OrderStatus.OPEN,
    )
    storage.save_order(order)
    levels = [
        GridLevel(
            index=0,
            buy_price=Decimal("65.00"),
            sell_price=Decimal("70.00"),
            qty=Decimal("0.200"),
            active_order_id="offline-buy-1",
        )
    ]
    storage.save_grid_levels(levels)

    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 68.0,
        "bid": 67.9,
        "ask": 68.1,
        "timestamp": 2000,
    }
    # Exchange open orders is empty -> order was filled while offline
    mock_client.fetch_open_orders.return_value = []
    mock_client.create_order.return_value = {
        "id": "replacement-sell-1",
        "symbol": "LTC/USDT",
        "side": "sell",
        "type": "limit",
        "price": 70.0,
        "amount": 0.2,
        "status": "open",
        "filled": 0.0,
        "remaining": 0.2,
        "cost": 0.0,
    }

    recovered = GridStrategyService(
        settings=storage_settings,
        exchange=grid_strategy.exchange,
        sentiment_service=grid_strategy.sentiment_service,
        storage=storage,
    )
    recovered.exchange._client = mock_client
    recovered.exchange._dry_run = False

    await recovered.start()
    # Offline buy should have been processed and paired sell dispatched
    assert "offline-buy-1" not in recovered.active_orders
    assert "replacement-sell-1" in recovered.active_orders


@pytest.mark.asyncio
async def test_multi_symbol_btc_grid_initialization(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify BTC/USDT grid initialization with satoshi step sizes."""
    btc_strategy = GridStrategyService(
        settings=grid_strategy.settings,
        exchange=grid_strategy.exchange,
        sentiment_service=grid_strategy.sentiment_service,
        storage=grid_strategy.storage,
        symbol="BTC/USDT",
        capital=Decimal("50.00"),
    )
    assert btc_strategy.step_size == Decimal("0.00001")
    assert btc_strategy.tick_size == Decimal("0.01")
    assert btc_strategy.min_notional == Decimal("5.00")

    # High BTC price ~$65,000 should cleanly initialize grids without error
    await btc_strategy.setup_grid(Decimal("65000.00"))
    assert len(btc_strategy.grid_levels) >= 2
    for lvl in btc_strategy.grid_levels:
        assert lvl.symbol == "BTC/USDT"
        assert lvl.qty * lvl.buy_price >= Decimal("5.00")


@pytest.mark.asyncio
async def test_strategy_self_healing_idle_orders(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify that an active strategy with 0 orders self-heals in tick()."""
    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1000,
    }
    grid_strategy.exchange._client = mock_client
    grid_strategy.is_running = True
    grid_strategy.capital = Decimal("100.00")
    grid_strategy.active_orders.clear()

    # tick should detect 0 active orders and trigger setup_grid
    await grid_strategy.tick()
    assert len(grid_strategy.active_orders) > 0


@pytest.mark.asyncio
async def test_strategy_dynamic_re_centering_on_drift(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify strategy re-centers grid when price drifts far outside bounds."""
    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1000,
    }
    grid_strategy.exchange._client = mock_client
    await grid_strategy.start()
    assert len(grid_strategy.active_orders) > 0

    # Simulate price drifting 25% lower than current grid lower bound
    mock_client.fetch_ticker.return_value["last"] = 45.0
    await grid_strategy.tick()

    # Strategy should have re-centered grid around 45.0
    assert len(grid_strategy.grid_levels) > 0
    new_low = min(lvl.buy_price for lvl in grid_strategy.grid_levels)
    assert new_low < Decimal("46.00")


@pytest.mark.asyncio
async def test_reboot_restores_paper_orders_into_exchange(
    grid_strategy: GridStrategyService,
    tmp_path: Path,
) -> None:
    """Verify restored active orders populate exchange._paper_orders."""
    db_file = tmp_path / "test_reboot.db"
    audit_file = tmp_path / "test_reboot.jsonl"
    storage_settings = grid_strategy.settings.model_copy(
        update={
            "DB_PATH": str(db_file),
            "AUDIT_LOG_PATH": str(audit_file),
        }
    )
    storage = StorageService(settings=storage_settings)
    # Seed storage with an active open order and grid levels
    fake_order = Order(
        id="restored-paper-1",
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("65.00"),
        amount=Decimal("0.50"),
        status=OrderStatus.OPEN,
    )
    storage.save_order(fake_order)
    storage.save_grid_levels(
        [
            GridLevel(
                index=0,
                buy_price=Decimal("65.00"),
                sell_price=Decimal("68.00"),
                qty=Decimal("0.50"),
                active_order_id="restored-paper-1",
            )
        ],
        symbol="LTC/USDT",
    )

    # Initialize fresh strategy simulating process reboot
    new_strat = GridStrategyService(
        settings=grid_strategy.settings,
        exchange=grid_strategy.exchange,
        sentiment_service=grid_strategy.sentiment_service,
        storage=storage,
        symbol="LTC/USDT",
    )
    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 66.0,
        "bid": 65.9,
        "ask": 66.1,
        "timestamp": 1000,
    }
    new_strat.exchange._client = mock_client

    # Before start, paper orders is empty
    new_strat.exchange._paper_orders.clear()
    assert "restored-paper-1" not in new_strat.exchange._paper_orders

    # Start should sync restored orders into paper exchange
    await new_strat.start()
    assert "restored-paper-1" in new_strat.exchange._paper_orders
    open_orders = await new_strat.exchange.fetch_open_orders("LTC/USDT")
    assert len(open_orders) == 1
    assert open_orders[0].id == "restored-paper-1"


@pytest.mark.asyncio
async def test_live_adopts_existing_open_orders_and_tracks_fill(
    grid_strategy: GridStrategyService,
    tmp_path: Path,
) -> None:
    """Verify live strategy adopts open orders and records sell fill."""
    live_settings = grid_strategy.settings.model_copy(
        update={
            "DRY_RUN": False,
            "DB_PATH": str(tmp_path / "live_adopt.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "live_audit.jsonl"),
        }
    )
    storage = StorageService(settings=live_settings)
    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "ETH/USDT",
        "last": 1440.0,
        "bid": 1439.0,
        "ask": 1441.0,
        "timestamp": 1000,
    }
    mock_client.fetch_open_orders.return_value = [
        {
            "id": "live-sell-1",
            "symbol": "ETH/USDT",
            "side": "sell",
            "type": "limit",
            "price": 1450.0,
            "amount": 0.01,
            "status": "open",
            "filled": 0.0,
            "remaining": 0.01,
            "cost": 0.0,
        }
    ]
    exchange = ExchangeService(settings=live_settings, client=mock_client)
    strat = GridStrategyService(
        settings=live_settings,
        exchange=exchange,
        sentiment_service=grid_strategy.sentiment_service,
        storage=storage,
        symbol="ETH/USDT",
        capital=Decimal("50.00"),
    )

    await strat.start()
    assert "live-sell-1" in strat.active_orders
    mock_client.create_order.assert_not_awaited()

    # Now simulate the adopted sell order filling on the exchange
    mock_client.fetch_open_orders.return_value = []
    mock_client.fetch_order.return_value = {
        "id": "live-sell-1",
        "symbol": "ETH/USDT",
        "side": "sell",
        "type": "limit",
        "price": 1450.0,
        "average": 1450.0,
        "amount": 0.01,
        "status": "closed",
        "filled": 0.01,
        "remaining": 0.0,
        "cost": 14.5,
        "fee": {"cost": 0.0145, "currency": "USDT"},
    }
    mock_client.create_order.return_value = {
        "id": "rebalance-buy-1",
        "symbol": "ETH/USDT",
        "side": "buy",
        "type": "limit",
        "price": 1428.57,
        "amount": 0.01,
        "status": "open",
        "filled": 0.0,
        "remaining": 0.01,
        "cost": 0.0,
    }

    await strat.tick()
    assert strat.realized_pnl > Decimal("0")
    trades = storage.load_trade_history(symbol="ETH/USDT")
    assert len(trades) == 1
    assert trades[0]["sell_price"] == "1450.0"


@pytest.mark.asyncio
async def test_live_canceled_order_does_not_record_fill(
    grid_strategy: GridStrategyService,
    tmp_path: Path,
) -> None:
    """Verify canceled order in live mode is removed without fake PnL."""
    live_settings = grid_strategy.settings.model_copy(
        update={
            "DRY_RUN": False,
            "DB_PATH": str(tmp_path / "live_cancel.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "live_cancel.jsonl"),
        }
    )
    storage = StorageService(settings=live_settings)
    mock_client = AsyncMock()
    mock_client.fetch_ticker.return_value = {
        "symbol": "ETH/USDT",
        "last": 1440.0,
        "bid": 1439.0,
        "ask": 1441.0,
        "timestamp": 1000,
    }
    mock_client.fetch_open_orders.return_value = []
    mock_client.fetch_order.return_value = {
        "id": "live-sell-canceled",
        "symbol": "ETH/USDT",
        "side": "sell",
        "type": "limit",
        "price": 1450.0,
        "amount": 0.01,
        "status": "canceled",
        "filled": 0.0,
        "remaining": 0.01,
        "cost": 0.0,
    }
    exchange = ExchangeService(settings=live_settings, client=mock_client)
    strat = GridStrategyService(
        settings=live_settings,
        exchange=exchange,
        sentiment_service=grid_strategy.sentiment_service,
        storage=storage,
        symbol="ETH/USDT",
        capital=Decimal("50.00"),
    )
    strat.is_running = True
    strat.active_orders["live-sell-canceled"] = Order(
        id="live-sell-canceled",
        symbol="ETH/USDT",
        side=OrderSide.SELL,
        order_type=OrderType.LIMIT,
        price=Decimal("1450.0"),
        amount=Decimal("0.01"),
        status=OrderStatus.OPEN,
    )
    # Prevent setup_grid from running after removal by setting capital=0
    strat.capital = Decimal("0")

    await strat.tick()
    assert "live-sell-canceled" not in strat.active_orders
    assert strat.realized_pnl == Decimal("0.0")
    assert storage.load_trade_history() == []
