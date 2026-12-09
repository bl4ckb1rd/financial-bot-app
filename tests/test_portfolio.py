"""Unit tests for PortfolioManagerService multi-asset orchestrator."""

from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from financial_bot.config import Settings
from financial_bot.domain.dynamic_config import DynamicConfig
from financial_bot.domain.models import (
    AllocationMode,
    AssetAllocation,
    Balance,
    CoinEvaluation,
    CoinRankingResult,
    EquitySnapshot,
    Order,
    OrderSide,
    OrderStatus,
    OrderType,
    SentimentClassification,
)
from financial_bot.services.evaluator import AssetEvaluatorService
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.portfolio import PortfolioManagerService
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService


@pytest.fixture
def mock_exchange() -> ExchangeService:
    exchange = MagicMock(spec=ExchangeService)
    exchange.fetch_balances = AsyncMock(
        return_value={
            "USDT": Balance(
                currency="USDT",
                free=Decimal("100.00"),
                used=Decimal("0.00"),
                total=Decimal("100.00"),
            ),
            "LTC": Balance(
                currency="LTC",
                free=Decimal("0.00"),
                used=Decimal("0.00"),
                total=Decimal("0.00"),
            ),
        }
    )
    exchange.fetch_market_stats = AsyncMock(
        return_value={
            "last_price": Decimal("65.00"),
            "volume_24h_usd": Decimal("100000.00"),
            "price_change_24h_pct": Decimal("2.00"),
            "volatility_24h_pct": Decimal("3.00"),
        }
    )
    exchange.fetch_ticker = AsyncMock(
        return_value=MagicMock(
            symbol="LTC/USDT",
            last=Decimal("65.00"),
            bid=Decimal("64.95"),
            ask=Decimal("65.05"),
            timestamp=1000,
        )
    )
    exchange.fetch_open_orders = AsyncMock(return_value=[])
    exchange.match_paper_orders = MagicMock(return_value=[])
    exchange.cancel_order = AsyncMock()
    return exchange


@pytest.fixture
def mock_evaluator() -> AssetEvaluatorService:
    evaluator = MagicMock(spec=AssetEvaluatorService)

    async def _mock_evaluate(
        symbols: list[str] | None = None,
        total_equity: Decimal = Decimal("100.00"),
        mode: AllocationMode = AllocationMode.HYBRID,
        manual_allocations: list[AssetAllocation] | None = None,
        **kwargs: Any,
    ) -> CoinRankingResult:
        allocs: list[AssetAllocation] = []
        if manual_allocations:
            for ma in manual_allocations:
                allocs.append(
                    AssetAllocation(
                        symbol=ma.symbol,
                        allocated_usd=ma.manual_amount or Decimal("50.00"),
                        manual_amount=ma.manual_amount,
                        manual_percentage=ma.manual_percentage,
                        is_manual=True,
                        is_active=True,
                    )
                )
        if not allocs:
            allocs = [
                AssetAllocation(
                    symbol="LTC/USDT",
                    allocated_usd=Decimal("50.00"),
                    manual_amount=None,
                    is_manual=False,
                    is_active=True,
                )
            ]
        return CoinRankingResult(
            timestamp="2026-09-28T10:00:00Z",
            mode=mode,
            rankings=[
                CoinEvaluation(
                    symbol="LTC/USDT",
                    score=Decimal("0.50"),
                    sentiment=SentimentClassification.BULLISH,
                    volatility_24h_pct=Decimal("3.00"),
                    volume_24h_usd=Decimal("200000.00"),
                    price_change_24h_pct=Decimal("2.50"),
                    last_price=Decimal("65.00"),
                    recommended_allocation_pct=Decimal("50.00"),
                    reasoning="Strong momentum",
                )
            ],
            active_allocations=allocs,
        )

    evaluator.evaluate_assets = AsyncMock(side_effect=_mock_evaluate)
    return evaluator


@pytest.mark.asyncio
async def test_portfolio_start_and_stop(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_evaluator: AssetEvaluatorService,
    sentiment_service: SentimentService,
    tmp_path: Path,
) -> None:
    """Verify portfolio start deploys strategies and stop halts them."""
    db_file = tmp_path / "portfolio.db"
    storage_settings = test_settings.model_copy(
        update={
            "DB_PATH": str(db_file),
            "AUDIT_LOG_PATH": str(tmp_path / "a.log"),
        }
    )
    storage = StorageService(settings=storage_settings)

    portfolio = PortfolioManagerService(
        settings=storage_settings,
        exchange=mock_exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )

    await portfolio.start()
    assert portfolio.is_running is True
    assert "LTC/USDT" in portfolio.active_strategies

    state = await portfolio.get_state()
    assert state.is_running is True
    assert "LTC/USDT" in state.active_symbols

    await portfolio.stop()
    assert portfolio.is_running is False
    assert len(portfolio.active_strategies) == 0


@pytest.mark.asyncio
async def test_portfolio_tick_and_periodic_reevaluation(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_evaluator: AssetEvaluatorService,
    sentiment_service: SentimentService,
) -> None:
    """Verify portfolio tick runs strategy ticks and triggers re-eval."""
    cfg = test_settings.model_copy(
        update={"COIN_EVALUATION_INTERVAL_MINUTES": 0}
    )
    portfolio = PortfolioManagerService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=None,
    )
    await portfolio.start()

    # Tick should run and trigger rebalance because interval is 0
    await portfolio.tick()
    cast(AsyncMock, mock_evaluator.evaluate_assets).assert_called()


@pytest.mark.asyncio
async def test_portfolio_manual_allocation_flow(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_evaluator: AssetEvaluatorService,
    sentiment_service: SentimentService,
    tmp_path: Path,
) -> None:
    """Verify user manual allocation override and mode change."""
    db_file = tmp_path / "manual_port.db"
    storage_settings = test_settings.model_copy(
        update={
            "DB_PATH": str(db_file),
            "AUDIT_LOG_PATH": str(tmp_path / "a.log"),
        }
    )
    storage = StorageService(settings=storage_settings)

    portfolio = PortfolioManagerService(
        settings=storage_settings,
        exchange=mock_exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )

    portfolio.set_mode(AllocationMode.MANUAL)
    assert portfolio.mode == AllocationMode.MANUAL

    await portfolio.set_manual_allocation(
        symbol="BTC/USDT", amount_usd=Decimal("50.00")
    )
    alloc = next(a for a in portfolio.allocations if a.symbol == "BTC/USDT")
    assert alloc.manual_amount == Decimal("50.00")
    assert alloc.is_manual is True

    # Update existing
    await portfolio.set_manual_allocation(
        symbol="BTC/USDT", amount_usd=Decimal("75.00")
    )
    alloc2 = next(a for a in portfolio.allocations if a.symbol == "BTC/USDT")
    assert alloc2.manual_amount == Decimal("75.00")


@pytest.mark.asyncio
async def test_portfolio_analytics_summary(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_evaluator: AssetEvaluatorService,
    sentiment_service: SentimentService,
    tmp_path: Path,
) -> None:
    """Verify portfolio analytics summary generation with charts data."""
    db_file = tmp_path / "analytics_port.db"
    cfg = test_settings.model_copy(
        update={
            "DB_PATH": str(db_file),
            "AUDIT_LOG_PATH": str(tmp_path / "a.log"),
        }
    )
    storage = StorageService(settings=cfg)

    portfolio = PortfolioManagerService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )
    await portfolio.start()

    analytics = await portfolio.get_analytics_summary()
    assert analytics.total_equity_usd > Decimal("0.0")
    assert "USDT (Cash)" in analytics.allocation_labels
    assert len(analytics.allocation_colors) == len(analytics.allocation_labels)
    assert len(analytics.equity_timestamps) >= 1
    assert len(analytics.equity_values) == len(analytics.equity_timestamps)

    # Trigger a snapshot and re-verify
    await portfolio.tick()
    analytics2 = await portfolio.get_analytics_summary()
    assert len(analytics2.equity_values) >= 1


@pytest.mark.asyncio
async def test_portfolio_analytics_trade_history_fallback(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_evaluator: AssetEvaluatorService,
    sentiment_service: SentimentService,
    tmp_path: Path,
) -> None:
    """Verify analytics uses trade history when no snapshots exist."""
    db_file = tmp_path / "trade_port.db"
    cfg = test_settings.model_copy(
        update={
            "DB_PATH": str(db_file),
            "AUDIT_LOG_PATH": str(tmp_path / "a.log"),
        }
    )
    storage = StorageService(settings=cfg)
    storage.record_trade(
        {
            "timestamp": "2026-09-28T10:00:00Z",
            "symbol": "LTC/USDT",
            "buy_price": "65.00",
            "sell_price": "67.00",
            "amount": "1.0",
            "pnl": "2.00",
            "fee": "0.10",
        }
    )

    portfolio = PortfolioManagerService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )
    analytics = await portfolio.get_analytics_summary()
    assert len(analytics.equity_timestamps) >= 1
    assert analytics.cumulative_pnl_values[-1] == Decimal("2.00")


@pytest.mark.asyncio
async def test_portfolio_analytics_no_storage_and_ladders(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_evaluator: AssetEvaluatorService,
    sentiment_service: SentimentService,
) -> None:
    """Verify analytics without storage and with active grid ladder orders."""
    portfolio = PortfolioManagerService(
        settings=test_settings,
        exchange=mock_exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=None,
    )
    await portfolio.start()

    # Add mock open orders to the active strategy
    strat = portfolio.active_strategies["LTC/USDT"]
    strat.active_orders["buy-1"] = Order(
        id="buy-1",
        symbol="LTC/USDT",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal("63.00"),
        amount=Decimal("0.5"),
        status=OrderStatus.OPEN,
    )
    strat.active_orders["sell-1"] = Order(
        id="sell-1",
        symbol="LTC/USDT",
        side=OrderSide.SELL,
        order_type=OrderType.LIMIT,
        price=Decimal("67.00"),
        amount=Decimal("0.5"),
        status=OrderStatus.OPEN,
    )

    analytics = await portfolio.get_analytics_summary()
    assert len(analytics.grid_ladders) == 1
    ladder = analytics.grid_ladders[0]
    assert ladder.symbol == "LTC/USDT"
    assert ladder.next_buy_distance_pct is not None
    assert ladder.next_sell_distance_pct is not None
    assert len(ladder.buy_orders) == 1
    assert len(ladder.sell_orders) == 1


@pytest.mark.asyncio
async def test_portfolio_resilience_and_errors(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_evaluator: AssetEvaluatorService,
    sentiment_service: SentimentService,
    tmp_path: Path,
) -> None:
    """Verify error resilience in equity valuation and snapshot logging."""
    db_file = tmp_path / "resilient.db"
    cfg = test_settings.model_copy(
        update={
            "DB_PATH": str(db_file),
            "AUDIT_LOG_PATH": str(tmp_path / "a.log"),
        }
    )
    storage = StorageService(settings=cfg)

    portfolio = PortfolioManagerService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )

    # Test error in exchange fetch_market_stats during equity calculation
    cast(
        AsyncMock, mock_exchange.fetch_market_stats
    ).side_effect = RuntimeError("API timeout")
    cast(AsyncMock, mock_exchange.fetch_balances).return_value = {
        "USDT": Balance(
            currency="USDT",
            free=Decimal("50.00"),
            total=Decimal("50.00"),
        ),
        "LTC": Balance(
            currency="LTC",
            free=Decimal("1.00"),
            total=Decimal("1.00"),
        ),
    }

    equity = await portfolio.get_total_equity()
    assert equity >= Decimal("50.00")

    # Test error in save_equity_snapshot
    storage.save_equity_snapshot = MagicMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("DB disk full")
    )
    # Should not raise exception
    await portfolio._record_equity_snapshot()


@pytest.mark.asyncio
async def test_portfolio_budget_cap_and_discovery(
    mock_exchange: ExchangeService,
    sentiment_service: SentimentService,
    mock_evaluator: AssetEvaluatorService,
    tmp_path: Path,
) -> None:
    """Test max_capital_usd budget cap and auto asset discovery."""
    cfg = Settings(
        DB_PATH=str(tmp_path / "budget.db"),
        AUDIT_LOG_PATH=str(tmp_path / "budget.jsonl"),
    )
    storage = StorageService(settings=cfg)
    portfolio = PortfolioManagerService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )

    cast(
        AsyncMock, mock_exchange.discover_tradeable_balance_assets
    ).return_value = ["DOGE/USDT"]

    # Configure cap
    new_cfg = DynamicConfig(
        max_capital_usd=Decimal("50.00"),
        auto_discover_balance_assets=True,
    )
    await portfolio.update_dynamic_config(new_cfg)
    assert portfolio.dynamic_config.max_capital_usd == Decimal("50.00")

    portfolio.is_running = True
    new_cfg_running = DynamicConfig(
        max_capital_usd=Decimal("75.00"),
        auto_discover_balance_assets=True,
    )
    await portfolio.update_dynamic_config(new_cfg_running)

    # Check evaluator call arguments
    eval_call = cast(AsyncMock, mock_evaluator.evaluate_assets).call_args
    assert eval_call is not None
    assert eval_call.kwargs["total_equity"] == Decimal("75.00")
    assert "DOGE/USDT" in eval_call.kwargs["symbols"]


@pytest.mark.asyncio
async def test_portfolio_get_total_equity_fallback_on_exchange_error(
    test_settings: Settings,
    sentiment_service: SentimentService,
    mock_evaluator: AssetEvaluatorService,
    tmp_path: Path,
) -> None:
    """Verify get_total_equity falls back to paper balances on error."""
    exchange = MagicMock(spec=ExchangeService)

    async def mock_fetch_balances(
        force_real: bool = False,
    ) -> dict[str, Balance]:
        if force_real:
            raise RuntimeError("Authentication failed with exchange")
        return {
            "USDT": Balance(
                currency="USDT",
                free=Decimal("50.00"),
                used=Decimal("0.00"),
                total=Decimal("50.00"),
            )
        }

    exchange.fetch_balances = AsyncMock(side_effect=mock_fetch_balances)
    storage = StorageService(settings=test_settings)
    portfolio = PortfolioManagerService(
        settings=test_settings,
        exchange=exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )
    portfolio.dynamic_config = DynamicConfig(use_real_balance=True)

    equity = await portfolio.get_total_equity()
    assert equity == Decimal("50.00")


@pytest.mark.asyncio
async def test_portfolio_equity_unlisted_asset_no_phantom(
    test_settings: Settings,
    sentiment_service: SentimentService,
    mock_evaluator: AssetEvaluatorService,
) -> None:
    """Verify delisted coins with 0.0 price do not inflate equity."""
    exchange = MagicMock(spec=ExchangeService)
    exchange.fetch_balances = AsyncMock(
        return_value={
            "USDT": Balance(
                currency="USDT",
                free=Decimal("0.00"),
                used=Decimal("0.00"),
                total=Decimal("0.00"),
            ),
            "BTC": Balance(
                currency="BTC",
                free=Decimal("0.00017429"),
                used=Decimal("0.00"),
                total=Decimal("0.00017429"),
            ),
            "BCX": Balance(
                currency="BCX",
                free=Decimal("1.7429"),
                used=Decimal("0.00"),
                total=Decimal("1.7429"),
            ),
        }
    )

    async def mock_stats(sym: str) -> dict[str, Decimal]:
        if sym == "BTC/USDT":
            return {
                "last_price": Decimal("80000.00"),
                "volume_24h_usd": Decimal("1000000.00"),
                "price_change_24h_pct": Decimal("1.00"),
                "volatility_24h_pct": Decimal("2.00"),
            }
        # Unlisted / delisted coin has 0.0 price
        return {
            "last_price": Decimal("0.0"),
            "volume_24h_usd": Decimal("0.00"),
            "price_change_24h_pct": Decimal("0.00"),
            "volatility_24h_pct": Decimal("0.00"),
        }

    exchange.fetch_market_stats = AsyncMock(side_effect=mock_stats)
    storage = StorageService(settings=test_settings)
    portfolio = PortfolioManagerService(
        settings=test_settings,
        exchange=exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )
    portfolio.dynamic_config = DynamicConfig(
        use_real_balance=True,
        custom_symbols=["LTC/USDT", "BTC/USDT"],
    )

    equity = await portfolio.get_total_equity()
    # 0.00017429 * 80000 = 13.9432 -> quantize_down to tick 0.01 = 13.94
    # BCX should add 0.00, NOT $174.29
    assert equity == Decimal("13.94")


@pytest.mark.asyncio
async def test_pause_for_shutdown_preserves_running_state(
    test_settings: Settings,
    sentiment_service: SentimentService,
    mock_evaluator: AssetEvaluatorService,
) -> None:
    """Verify pause_for_shutdown keeps is_running=True in storage."""
    exchange = MagicMock(spec=ExchangeService)
    exchange.fetch_balances = AsyncMock(return_value={})
    storage = StorageService(settings=test_settings)
    portfolio = PortfolioManagerService(
        settings=test_settings,
        exchange=exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )
    portfolio.is_running = True
    mock_strat = MagicMock()
    mock_strat.pause = AsyncMock()
    mock_strat.stop = AsyncMock()
    mock_strat.realized_pnl = Decimal("0.0")
    mock_strat.active_orders = {}
    portfolio.active_strategies["LTC/USDT"] = mock_strat

    # Graceful shutdown pause
    await portfolio.pause_for_shutdown()

    assert not portfolio.is_running
    assert len(portfolio.active_strategies) == 0
    mock_strat.pause.assert_awaited_once()
    mock_strat.stop.assert_not_awaited()

    # Verify storage kept is_running=True
    saved_state = storage.load_state()
    assert saved_state is not None
    assert saved_state.is_running is True


@pytest.mark.asyncio
async def test_stop_persists_stopped_state(
    test_settings: Settings,
    sentiment_service: SentimentService,
    mock_evaluator: AssetEvaluatorService,
) -> None:
    """Verify explicit stop marks is_running=False in storage."""
    exchange = MagicMock(spec=ExchangeService)
    exchange.fetch_balances = AsyncMock(return_value={})
    storage = StorageService(settings=test_settings)
    portfolio = PortfolioManagerService(
        settings=test_settings,
        exchange=exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )
    portfolio.is_running = True
    mock_strat = MagicMock()
    mock_strat.stop = AsyncMock()
    mock_strat.realized_pnl = Decimal("0.0")
    mock_strat.active_orders = {}
    portfolio.active_strategies["LTC/USDT"] = mock_strat

    await portfolio.stop()

    assert not portfolio.is_running
    mock_strat.stop.assert_awaited_once()

    saved_state = storage.load_state()
    assert saved_state is not None
    assert saved_state.is_running is False


@pytest.mark.asyncio
async def test_portfolio_profit_metrics_and_trades(
    test_settings: Settings,
    sentiment_service: SentimentService,
    mock_evaluator: AssetEvaluatorService,
    tmp_path: Path,
) -> None:
    """Verify net profit, ROI, and unrealized PnL calculations."""
    isolated_settings = test_settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "bot.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "audit.jsonl"),
        }
    )
    exchange = MagicMock(spec=ExchangeService)
    exchange.fetch_balances = AsyncMock(
        return_value={
            "USDT": Balance(
                currency="USDT",
                free=Decimal("110.00"),
                used=Decimal("0.00"),
                total=Decimal("110.00"),
            )
        }
    )
    storage = StorageService(settings=isolated_settings)
    storage.record_trade(
        {
            "timestamp": "2026-10-03T12:00:00Z",
            "symbol": "BTC/USDT",
            "buy_price": "80000.00",
            "sell_price": "81000.00",
            "amount": "0.001",
            "pnl": "1.00",
            "fee": "0.10",
        }
    )

    portfolio = PortfolioManagerService(
        settings=isolated_settings,
        exchange=exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )
    portfolio.starting_capital_usd = Decimal("100.00")
    strat = MagicMock()
    strat.realized_pnl = Decimal("3.00")
    strat.active_orders = {}
    portfolio.active_strategies["BTC/USDT"] = strat

    state = await portfolio.get_state()
    # Total equity: 110.00, starting: 100.00 -> net profit: 10.00
    assert state.total_equity_usd == Decimal("110.00")
    assert state.starting_capital_usd == Decimal("100.00")
    assert state.net_profit_usd == Decimal("10.00")
    assert state.roi_pct == Decimal("10.00")
    # Unrealized = Net (10.00) - Realized (3.00) = 7.00
    assert state.realized_pnl == Decimal("3.00")
    assert state.unrealized_pnl == Decimal("7.00")

    trades = portfolio.get_trade_history()
    assert len(trades) == 1
    assert trades[0].symbol == "BTC/USDT"
    assert trades[0].pnl == Decimal("1.00")


@pytest.mark.asyncio
async def test_portfolio_reset_history(
    test_settings: Settings,
    sentiment_service: SentimentService,
    mock_evaluator: AssetEvaluatorService,
    tmp_path: Path,
) -> None:
    """Verify reset_history resets baseline and clears snapshots."""
    isolated_settings = test_settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "bot_reset.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "audit_reset.jsonl"),
        }
    )
    exchange = MagicMock(spec=ExchangeService)
    exchange.fetch_balances = AsyncMock(
        return_value={
            "USDT": Balance(
                currency="USDT",
                free=Decimal("15.28"),
                used=Decimal("0.00"),
                total=Decimal("15.28"),
            )
        }
    )
    storage = StorageService(settings=isolated_settings)
    storage.save_equity_snapshot(
        EquitySnapshot(
            timestamp="10:00:00",
            total_equity_usd=Decimal("349.00"),
            realized_pnl=Decimal("0.00"),
            free_usdt=Decimal("349.00"),
        )
    )
    portfolio = PortfolioManagerService(
        settings=isolated_settings,
        exchange=exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )
    portfolio.starting_capital_usd = Decimal("349.00")

    new_state = await portfolio.reset_history()
    assert new_state.starting_capital_usd == Decimal("15.28")
    assert new_state.total_equity_usd == Decimal("15.28")
    assert new_state.net_profit_usd == Decimal("0.00")
    assert new_state.roi_pct == Decimal("0.00")

    # History cleared and new snapshot recorded
    history = storage.load_equity_history()
    assert len(history) == 1
    assert history[0].total_equity_usd == Decimal("15.28")


@pytest.mark.asyncio
async def test_portfolio_start_test_mode(
    test_settings: Settings,
    sentiment_service: SentimentService,
    mock_evaluator: AssetEvaluatorService,
    tmp_path: Path,
) -> None:
    """Verify start_test_mode allocates random budget and resets baseline."""
    isolated_settings = test_settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "bot_test_mode.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "audit_test_mode.jsonl"),
        }
    )
    exchange = ExchangeService(settings=isolated_settings)
    storage = StorageService(settings=isolated_settings)

    mock_evaluator.evaluate_assets = AsyncMock(
        return_value=CoinRankingResult(
            timestamp="2026-10-07T10:00:00Z",
            mode=AllocationMode.AUTONOMOUS,
            rankings=[],
            active_allocations=[],
        )
    )

    portfolio = PortfolioManagerService(
        settings=isolated_settings,
        exchange=exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=storage,
    )

    state = await portfolio.start_test_mode()
    assert Decimal("100.00") <= state.total_equity_usd <= Decimal("500.00")
    assert state.starting_capital_usd == state.total_equity_usd
    assert state.net_profit_usd == Decimal("0.00")
    assert state.roi_pct == Decimal("0.00")
    assert state.is_running is True
    assert portfolio.dynamic_config.use_real_balance is False
    assert portfolio.dynamic_config.allocation_mode == "autonomous"
    assert (
        portfolio.dynamic_config.max_capital_usd == state.starting_capital_usd
    )
    assert mock_evaluator.evaluate_assets.called


@pytest.mark.asyncio
async def test_portfolio_ma_regime_exposure_scaling_and_deactivation(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_evaluator: AssetEvaluatorService,
    sentiment_service: SentimentService,
) -> None:
    """Verify Grok 50/150/200 MA scaling reduces budget and stops at 0%."""
    # Start in full bull regime (3/3 MAs -> 100% of $90 = $90)
    bull_closes = [Decimal(str(100 + i)) for i in range(205)]
    mock_exchange.fetch_daily_closes = AsyncMock(  # type: ignore[method-assign]
        return_value=bull_closes
    )
    cfg = test_settings.model_copy(
        update={
            "GRID_MA_REGIME_ENABLED": True,
            "GRID_MA_REGIME_SYMBOL": "BTC/USDT",
        }
    )
    portfolio = PortfolioManagerService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=sentiment_service,
        evaluator=mock_evaluator,
        storage=None,
    )
    portfolio.dynamic_config.max_capital_usd = Decimal("90.00")
    await portfolio.start()
    assert portfolio.ma_regime_exposure == Decimal("1.0000")
    assert "LTC/USDT" in portfolio.active_strategies

    # Cached call without force returns cached 1.0000 without hitting exchange
    assert await portfolio.get_ma_regime_exposure(force=False) == Decimal(
        "1.0000"
    )
    assert mock_exchange.fetch_daily_closes.await_count == 1

    # Partial regime (1/3 MAs -> 0.3333 * $90.00 = $30.00 passed to evaluator)
    one_ma_closes = (
        [Decimal("300")] * 100
        + [Decimal("200")] * 55
        + [Decimal("100")] * 49
        + [Decimal("120")]
    )
    mock_exchange.fetch_daily_closes = AsyncMock(  # type: ignore[method-assign]
        return_value=one_ma_closes
    )
    await portfolio.rebalance_and_evaluate(force=True)
    assert portfolio.ma_regime_exposure == Decimal("0.3333")
    eval_call = cast(AsyncMock, mock_evaluator.evaluate_assets).call_args
    assert eval_call is not None
    assert eval_call.kwargs["total_equity"] == Decimal("30.00")

    # Full bear regime (0/3 MAs -> $0.00 capital -> deactivates and stops grid)
    bear_closes = [Decimal(str(500 - i)) for i in range(205)]
    mock_exchange.fetch_daily_closes = AsyncMock(  # type: ignore[method-assign]
        return_value=bear_closes
    )
    mock_evaluator.evaluate_assets = AsyncMock(  # type: ignore[method-assign]
        return_value=CoinRankingResult(
            timestamp="2026-12-09T12:00:00Z",
            mode=AllocationMode.HYBRID,
            rankings=[],
            active_allocations=[
                AssetAllocation(
                    symbol="LTC/USDT",
                    allocated_usd=Decimal("0.00"),
                    is_active=False,
                )
            ],
        )
    )
    await portfolio.rebalance_and_evaluate(force=True)
    assert portfolio.ma_regime_exposure == Decimal("0.0000")
    assert len(portfolio.active_strategies) == 0

    # Disabled flag bypasses MA check and returns 1.0000
    portfolio.settings = cfg.model_copy(
        update={"GRID_MA_REGIME_ENABLED": False}
    )
    assert await portfolio.get_ma_regime_exposure(force=True) == Decimal(
        "1.0000"
    )
