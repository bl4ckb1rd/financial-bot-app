"""Pytest configuration and deterministic test fixtures."""

from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import pytest

from financial_bot.config import Settings
from financial_bot.domain.models import (
    RiskLevel,
    SentimentClassification,
    SentimentResult,
)
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.strategy import GridStrategyService


@pytest.fixture
def test_settings() -> Settings:
    """Provide deterministic settings for unit testing."""
    return Settings(
        API_KEY="test_key",
        API_SECRET="test_secret",
        OPENAI_API_KEY="",
        SYMBOL="LTC/USDT",
        BASE_CURRENCY="LTC",
        QUOTE_CURRENCY="USDT",
        STARTING_BALANCE_USD=Decimal("100.00"),
        DRY_RUN=True,
        SANDBOX_MODE=True,
        GRID_NUM_LEVELS=5,
        GRID_LOWER_PRICE=Decimal("60.00"),
        GRID_UPPER_PRICE=Decimal("80.00"),
        MIN_NOTIONAL=Decimal("5.00"),
        STEP_SIZE=Decimal("0.001"),
        TICK_SIZE=Decimal("0.01"),
        FEE_RATE=Decimal("0.001"),
    )


@pytest.fixture
def mock_ccxt_client() -> Any:
    """Mock asynchronous CCXT exchange client."""
    client = AsyncMock()
    client.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.95,
        "ask": 70.05,
        "timestamp": 1700000000000,
    }
    client.fetch_balance.return_value = {
        "USDT": {"free": 50.0, "used": 0.0, "total": 50.0},
        "LTC": {"free": 0.714, "used": 0.0, "total": 0.714},
    }
    client.create_order.return_value = {
        "id": "mock-order-1",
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
    client.cancel_order.return_value = {
        "id": "mock-order-1",
        "symbol": "LTC/USDT",
        "side": "buy",
        "type": "limit",
        "price": 68.0,
        "amount": 0.1,
        "status": "canceled",
        "filled": 0.0,
        "remaining": 0.0,
        "cost": 0.0,
    }
    client.fetch_open_orders.return_value = []
    client.close = AsyncMock()
    return client


@pytest.fixture
def paper_exchange(test_settings: Settings) -> ExchangeService:
    """Provide paper trading exchange service."""
    return ExchangeService(settings=test_settings)


@pytest.fixture
def sentiment_service(test_settings: Settings) -> SentimentService:
    """Provide sentiment service with deterministic defaults."""
    return SentimentService(settings=test_settings)


@pytest.fixture
def bullish_sentiment() -> SentimentResult:
    """Provide bullish sentiment result fixture."""
    return SentimentResult(
        sentiment=SentimentClassification.BULLISH,
        risk_level=RiskLevel.LOW,
        score=Decimal("0.80"),
        reasoning="Strong on-chain volume and institutional demand",
    )


@pytest.fixture
def bearish_high_risk_sentiment() -> SentimentResult:
    """Provide bearish high-risk sentiment fixture."""
    return SentimentResult(
        sentiment=SentimentClassification.BEARISH,
        risk_level=RiskLevel.HIGH,
        score=Decimal("-0.80"),
        reasoning="Regulatory crackdown and sudden macro sell-off",
    )


@pytest.fixture
def grid_strategy(
    test_settings: Settings,
    paper_exchange: ExchangeService,
    sentiment_service: SentimentService,
) -> GridStrategyService:
    """Provide grid strategy service fixture."""
    return GridStrategyService(
        settings=test_settings,
        exchange=paper_exchange,
        sentiment_service=sentiment_service,
    )
