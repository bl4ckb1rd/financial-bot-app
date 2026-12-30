"""Unit tests for grid trading algorithm, risk guard, and state tracking."""

from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from financial_bot.config import Settings
from financial_bot.domain.models import (
    BotState,
    GridLevel,
    Order,
    OrderSide,
    OrderStatus,
    OrderType,
    RiskLevel,
    SentimentClassification,
    SentimentResult,
)
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.sentiment import SentimentService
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

    # Simulate price drifting 35% higher than current grid upper bound
    mock_client.fetch_ticker.return_value["last"] = 95.0
    await grid_strategy.tick()

    # Strategy should have re-centered grid around 95.0
    assert len(grid_strategy.grid_levels) > 0
    new_high = max(lvl.sell_price for lvl in grid_strategy.grid_levels)
    assert new_high > Decimal("94.00")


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


@pytest.mark.asyncio
async def test_balanced_grid_init_seeds_base_and_places_sells(
    test_settings: Settings,
    sentiment_service: SentimentService,
    tmp_path: Path,
) -> None:
    """Verify balanced grid startup buys deficit base to place SELL orders."""
    cfg = test_settings.model_copy(
        update={
            "ENABLE_BALANCED_GRID_INIT": True,
            "DB_PATH": str(tmp_path / "bal.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "bal.jsonl"),
        }
    )
    storage = StorageService(settings=cfg)
    exchange = ExchangeService(settings=cfg)
    exchange.reset_paper_wallet(Decimal("100.00"))
    strat = GridStrategyService(
        settings=cfg,
        exchange=exchange,
        sentiment_service=sentiment_service,
        storage=storage,
        symbol="LTC/USDT",
        capital=Decimal("100.00"),
    )
    with patch.object(
        exchange,
        "fetch_market_stats",
        AsyncMock(return_value={"volatility_24h_pct": Decimal("4.00")}),
    ):
        await strat.setup_grid(Decimal("70.00"))
    buys = [o for o in strat.active_orders.values() if o.side == OrderSide.BUY]
    sells = [
        o for o in strat.active_orders.values() if o.side == OrderSide.SELL
    ]
    assert len(buys) > 0
    assert len(sells) > 0


@pytest.mark.asyncio
async def test_balanced_grid_init_disabled_skips_seed_buy(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify disabling ENABLE_BALANCED_GRID_INIT skips market buy."""
    grid_strategy.settings.ENABLE_BALANCED_GRID_INIT = False
    grid_strategy.exchange.reset_paper_wallet(Decimal("100.00"))
    with patch.object(
        grid_strategy.exchange,
        "fetch_market_stats",
        AsyncMock(return_value={"volatility_24h_pct": Decimal("0.00")}),
    ):
        await grid_strategy.setup_grid(Decimal("70.00"))
    sells = [
        o
        for o in grid_strategy.active_orders.values()
        if o.side == OrderSide.SELL
    ]
    assert len(sells) == 0


@pytest.mark.asyncio
async def test_balanced_grid_init_insufficient_quote_and_error(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify balanced seed buy skips cleanly on low quote or API error."""
    grid_strategy.exchange.reset_paper_wallet(Decimal("30.00"))
    grid_strategy.capital = Decimal("100.00")
    with patch.object(
        grid_strategy.exchange,
        "fetch_market_stats",
        AsyncMock(side_effect=RuntimeError("no stats")),
    ):
        await grid_strategy.setup_grid(Decimal("70.00"))
    sells = [
        o
        for o in grid_strategy.active_orders.values()
        if o.side == OrderSide.SELL
    ]
    assert len(sells) == 0

    grid_strategy.active_orders.clear()
    grid_strategy.exchange.reset_paper_wallet(Decimal("100.00"))
    orig_create = grid_strategy.exchange.create_order

    async def fail_market_only(
        symbol: str,
        side: OrderSide,
        order_type: OrderType,
        amount: Decimal,
        price: Decimal,
    ) -> Order:
        if order_type == OrderType.MARKET:
            raise RuntimeError("exchange rejected market")
        return await orig_create(symbol, side, order_type, amount, price)

    with (
        patch.object(
            grid_strategy.exchange,
            "fetch_market_stats",
            AsyncMock(return_value={"volatility_24h_pct": Decimal("0.00")}),
        ),
        patch.object(
            grid_strategy.exchange,
            "create_order",
            side_effect=fail_market_only,
        ),
    ):
        await grid_strategy.setup_grid(Decimal("70.00"))
    buys = [
        o
        for o in grid_strategy.active_orders.values()
        if o.side == OrderSide.BUY
    ]
    sells = [
        o
        for o in grid_strategy.active_orders.values()
        if o.side == OrderSide.SELL
    ]
    assert len(buys) > 0
    assert len(sells) == 0


@pytest.mark.asyncio
async def test_volatility_adaptive_spread_and_grid_reduction(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify adaptive spread clamps bounds and shrinks grids on tight vol."""
    grid_strategy.exchange.reset_paper_wallet(Decimal("200.00"))
    grid_strategy.capital = Decimal("200.00")
    grid_strategy.grid_num_levels = 12
    with patch.object(
        grid_strategy.exchange,
        "fetch_market_stats",
        AsyncMock(return_value={"volatility_24h_pct": Decimal("0.50")}),
    ):
        await grid_strategy.setup_grid(Decimal("100.00"))
    low = min(lvl.buy_price for lvl in grid_strategy.grid_levels)
    high = max(lvl.sell_price for lvl in grid_strategy.grid_levels)
    # Tight 0.50% vol clamps spread to 2.0% -> [98, 102]
    assert low == Decimal("98.00")
    assert high == Decimal("102.00")
    assert len(grid_strategy.grid_levels) <= 10


@pytest.mark.asyncio
async def test_recenter_tight_drift_threshold(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify dynamic re-centering triggers at 3% drift outside bounds."""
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
    high_b = max(lvl.sell_price for lvl in grid_strategy.grid_levels)

    # Drift 4% above upper bound (> 3% threshold, well under old 10%)
    drift_price = high_b * Decimal("1.04")
    mock_client.fetch_ticker.return_value["last"] = float(drift_price)
    await grid_strategy.tick()
    new_high = max(lvl.sell_price for lvl in grid_strategy.grid_levels)
    assert new_high > high_b


@pytest.mark.asyncio
async def test_recenter_below_preserves_open_sells(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify downward drift does not cancel open SELL orders at a loss."""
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
    low_b = min(lvl.buy_price for lvl in grid_strategy.grid_levels)
    sell_ids_before = {
        oid
        for oid, o in grid_strategy.active_orders.items()
        if o.side == OrderSide.SELL
    }
    assert len(sell_ids_before) > 0

    # Price drops 5% below lower bound (> 3% drift threshold)
    mock_client.fetch_ticker.return_value["last"] = float(
        low_b * Decimal("0.95")
    )
    await grid_strategy.tick()
    sell_ids_after = {
        oid
        for oid, o in grid_strategy.active_orders.items()
        if o.side == OrderSide.SELL
    }
    # Original SELL orders must remain intact (never re-centered lower)
    assert sell_ids_before.issubset(sell_ids_after)


@pytest.mark.asyncio
async def test_confidence_aware_graduated_risk_guard(
    grid_strategy: GridStrategyService,
) -> None:
    """Verify low-confidence BEARISH/HIGH scales buys instead of freezing."""
    low_conf = SentimentResult(
        sentiment=SentimentClassification.BEARISH,
        risk_level=RiskLevel.HIGH,
        score=Decimal("-0.80"),
        reasoning="Uncertain bearish call",
        confidence=Decimal("0.49"),
    )
    high_conf_mild = SentimentResult(
        sentiment=SentimentClassification.BEARISH,
        risk_level=RiskLevel.HIGH,
        score=Decimal("-0.30"),
        reasoning="Mild bearish score",
        confidence=Decimal("0.90"),
    )
    high_conf_halt = SentimentResult(
        sentiment=SentimentClassification.BEARISH,
        risk_level=RiskLevel.HIGH,
        score=Decimal("-0.50"),
        reasoning="Strong bearish conviction",
        confidence=Decimal("0.75"),
    )
    bearish_med = SentimentResult(
        sentiment=SentimentClassification.BEARISH,
        risk_level=RiskLevel.MEDIUM,
        score=Decimal("-0.60"),
        reasoning="Moderate bearish risk",
        confidence=Decimal("0.95"),
    )
    bearish_low = SentimentResult(
        sentiment=SentimentClassification.BEARISH,
        risk_level=RiskLevel.LOW,
        score=Decimal("-0.20"),
        reasoning="Low risk bearish",
        confidence=Decimal("0.90"),
    )

    assert grid_strategy._get_buy_size_multiplier(low_conf) == Decimal("0.50")
    assert grid_strategy._get_buy_size_multiplier(high_conf_mild) == Decimal(
        "0.50"
    )
    assert grid_strategy._get_buy_size_multiplier(high_conf_halt) == Decimal(
        "0.0"
    )
    assert grid_strategy._get_buy_size_multiplier(bearish_med) == Decimal(
        "0.50"
    )
    assert grid_strategy._get_buy_size_multiplier(bearish_low) == Decimal(
        "1.0"
    )

    # Scaling falls back to full qty if half drops below min_notional
    assert grid_strategy._scale_buy_amount(
        Decimal("70.00"), Decimal("0.100"), Decimal("0.50")
    ) == Decimal("0.100")
    # Scaling returns full scaled qty when above min_notional
    assert grid_strategy._scale_buy_amount(
        Decimal("70.00"), Decimal("0.400"), Decimal("0.50")
    ) == Decimal("0.200")
    # Scaling returns None when even full qty is below min_notional
    assert (
        grid_strategy._scale_buy_amount(
            Decimal("70.00"), Decimal("0.010"), Decimal("0.50")
        )
        is None
    )

    # Low-confidence BEARISH/HIGH still places buy orders at half size
    grid_strategy.capital = Decimal("100.00")
    with patch.object(
        grid_strategy.sentiment_service,
        "get_latest_sentiment",
        AsyncMock(return_value=low_conf),
    ):
        await grid_strategy.setup_grid(Decimal("70.00"))
    buys = [
        o
        for o in grid_strategy.active_orders.values()
        if o.side == OrderSide.BUY
    ]
    assert len(buys) > 0


@pytest.mark.asyncio
async def test_cancel_open_buy_orders_and_wind_down(
    grid_strategy: GridStrategyService,
    tmp_path: Path,
) -> None:
    """Verify cancel_open_buy_orders preserves SELLs and wind_down blocks."""
    storage_settings = grid_strategy.settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "wd.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "wd.jsonl"),
        }
    )
    storage = StorageService(settings=storage_settings)
    grid_strategy.storage = storage

    buy_ord = await grid_strategy.exchange.create_order(
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        amount=Decimal("0.200"),
        price=Decimal("65.00"),
    )
    sell_ord = Order(
        id="sell-keep-1",
        symbol="LTC/USDT",
        side=OrderSide.SELL,
        order_type=OrderType.LIMIT,
        price=Decimal("75.00"),
        amount=Decimal("0.200"),
        status=OrderStatus.OPEN,
    )
    grid_strategy.active_orders = {buy_ord.id: buy_ord, sell_ord.id: sell_ord}
    storage.save_order(buy_ord)
    storage.save_order(sell_ord)
    grid_strategy.grid_levels = [
        GridLevel(
            index=0,
            symbol="LTC/USDT",
            buy_price=Decimal("65.00"),
            sell_price=Decimal("75.00"),
            qty=Decimal("0.200"),
            active_order_id=buy_ord.id,
        )
    ]

    canceled = await grid_strategy.cancel_open_buy_orders()
    assert canceled == 1
    assert buy_ord.id not in grid_strategy.active_orders
    assert sell_ord.id in grid_strategy.active_orders
    assert grid_strategy.grid_levels[0].active_order_id is None

    # Wind-down prevents replacement buy on sell fill
    grid_strategy.wind_down = True
    await grid_strategy._handle_order_fill(sell_ord)
    assert len(grid_strategy.active_orders) == 0

    # Cancel error during cancel_open_buy_orders is handled gracefully
    failing_buy = Order(
        id="fail-cancel-buy",
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("64.00"),
        amount=Decimal("0.200"),
        status=OrderStatus.OPEN,
    )
    grid_strategy.active_orders = {failing_buy.id: failing_buy}
    grid_strategy.grid_levels[0].active_order_id = "unrelated-id"
    with patch.object(
        grid_strategy.exchange,
        "cancel_order",
        AsyncMock(side_effect=RuntimeError("cancel failed")),
    ):
        assert await grid_strategy.cancel_open_buy_orders() == 1
    assert "fail-cancel-buy" not in grid_strategy.active_orders

    # Seed buy skips when deficit notional < min_notional
    grid_strategy.grid_levels = [
        GridLevel(
            index=0,
            symbol="LTC/USDT",
            buy_price=Decimal("71.00"),
            sell_price=Decimal("75.00"),
            qty=Decimal("0.010"),
        )
    ]
    grid_strategy.exchange.reset_paper_wallet(Decimal("100.00"))
    bals = await grid_strategy.exchange.fetch_balances()
    out_bals = await grid_strategy._seed_base_inventory_for_grid(
        base="LTC",
        quote="USDT",
        current_price=Decimal("70.00"),
        buy_multiplier=Decimal("1.0"),
        balances=bals,
    )
    assert out_bals["USDT"].free == Decimal("100.00")

    # _place_initial_grid_orders skips buy when scaled qty < min_notional
    grid_strategy.wind_down = False
    grid_strategy.grid_levels = [
        GridLevel(
            index=0,
            symbol="LTC/USDT",
            buy_price=Decimal("65.00"),
            sell_price=Decimal("70.00"),
            qty=Decimal("0.010"),
        )
    ]
    await grid_strategy._place_initial_grid_orders(
        Decimal("70.00"),
        SentimentResult(
            sentiment=SentimentClassification.BEARISH,
            risk_level=RiskLevel.MEDIUM,
            score=Decimal("-0.40"),
            reasoning="mod bearish",
        ),
    )
    assert len(grid_strategy.active_orders) == 0


@pytest.mark.asyncio
async def test_restore_from_storage_uses_per_symbol_trade_history(
    grid_strategy: GridStrategyService,
    tmp_path: Path,
) -> None:
    """Verify strategy restores realized_pnl from its own symbol trades."""
    cfg = grid_strategy.settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "sym_pnl.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "sym_pnl.jsonl"),
        }
    )
    storage = StorageService(settings=cfg)
    storage.save_state(
        BotState(
            is_running=True,
            dry_run=True,
            symbol="PORTFOLIO",
            total_equity_usd=Decimal("100.00"),
            realized_pnl=Decimal("99.99"),
            open_orders_count=0,
            last_heartbeat="2026-10-01T00:00:00Z",
        )
    )
    storage.record_trade(
        {
            "timestamp": "2026-10-01T01:00:00Z",
            "symbol": "LTC/USDT",
            "buy_price": "65.00",
            "sell_price": "70.00",
            "amount": "1.0",
            "pnl": "4.50",
            "fee": "0.10",
        }
    )
    storage.record_trade(
        {
            "timestamp": "2026-10-01T02:00:00Z",
            "symbol": "BTC/USDT",
            "buy_price": "60000.00",
            "sell_price": "61000.00",
            "amount": "0.001",
            "pnl": "10.00",
            "fee": "0.10",
        }
    )

    restored = GridStrategyService(
        settings=cfg,
        exchange=grid_strategy.exchange,
        sentiment_service=grid_strategy.sentiment_service,
        storage=storage,
        symbol="LTC/USDT",
    )
    assert restored.realized_pnl == Decimal("4.50")

    # Exercise pause(), get_state() persistence, and _adopt dry-run/empty
    restored.is_running = True
    await restored.pause()
    assert restored.is_running is False
    state = await restored.get_state()
    assert state.realized_pnl == Decimal("4.50")
    assert await restored._adopt_live_open_orders() is False

    live_cfg = cfg.model_copy(update={"DRY_RUN": False})
    mock_client = AsyncMock()
    mock_client.fetch_open_orders.return_value = []
    live_ex = ExchangeService(settings=live_cfg, client=mock_client)
    live_strat = GridStrategyService(
        settings=live_cfg,
        exchange=live_ex,
        sentiment_service=grid_strategy.sentiment_service,
        storage=storage,
        symbol="LTC/USDT",
        capital=Decimal("10.00"),
    )
    assert await live_strat._adopt_live_open_orders() is False

    # Low capital clamps effective_grids to 2; canceled order clears grid level
    live_strat.is_running = True
    live_strat.grid_levels = [
        GridLevel(
            index=0,
            symbol="LTC/USDT",
            buy_price=Decimal("65.00"),
            sell_price=Decimal("70.00"),
            qty=Decimal("0.200"),
            active_order_id="gone-1",
        )
    ]
    live_strat.active_orders = {
        "gone-1": Order(
            id="gone-1",
            symbol="LTC/USDT",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            price=Decimal("65.00"),
            amount=Decimal("0.200"),
            status=OrderStatus.OPEN,
        )
    }
    mock_client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1000,
    }
    mock_client.fetch_order.return_value = {
        "id": "gone-1",
        "symbol": "LTC/USDT",
        "side": "buy",
        "type": "limit",
        "price": 65.0,
        "amount": 0.2,
        "status": "canceled",
        "filled": 0.0,
        "remaining": 0.2,
        "cost": 0.0,
    }
    mock_client.fetch_balances = AsyncMock()
    mock_client.fetch_balance.return_value = {
        "USDT": {"free": 0.0, "used": 0.0, "total": 0.0},
        "LTC": {"free": 0.0, "used": 0.0, "total": 0.0},
    }
    with patch.object(
        live_strat.sentiment_service,
        "get_latest_sentiment",
        AsyncMock(
            return_value=SentimentResult(
                sentiment=SentimentClassification.BEARISH,
                risk_level=RiskLevel.HIGH,
                score=Decimal("-0.90"),
                reasoning="halt",
                confidence=Decimal("1.00"),
            )
        ),
    ):
        await live_strat.tick()
    assert live_strat.grid_levels[0].active_order_id is None

    # Live tick adopts exchange open orders when local active_orders is empty
    mock_client.fetch_open_orders.return_value = [
        {
            "id": "adopted-tick-1",
            "symbol": "LTC/USDT",
            "side": "sell",
            "type": "limit",
            "price": 72.0,
            "amount": 0.1,
            "status": "open",
        }
    ]
    await live_strat.tick()
    assert "adopted-tick-1" in live_strat.active_orders
