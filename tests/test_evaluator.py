"""Unit tests for multi-asset evaluation and scoring service."""

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest

from financial_bot.config import Settings
from financial_bot.domain.models import (
    AllocationMode,
    AssetAllocation,
    RiskLevel,
    SentimentClassification,
    SentimentResult,
)
from financial_bot.services.evaluator import (
    AssetEvaluatorService,
)
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.sentiment import SentimentService


@pytest.fixture
def mock_exchange() -> ExchangeService:
    exchange = MagicMock(spec=ExchangeService)
    exchange.fetch_market_stats = AsyncMock(
        side_effect=lambda sym: {
            "last_price": Decimal("65.00"),
            "volume_24h_usd": Decimal("500000.00"),
            "price_change_24h_pct": Decimal("3.50"),
            "volatility_24h_pct": Decimal("4.00"),
        }
    )
    return exchange


@pytest.fixture
def mock_sentiment_svc() -> SentimentService:
    sentiment = MagicMock(spec=SentimentService)
    cached_result = SentimentResult(
        sentiment=SentimentClassification.BULLISH,
        risk_level=RiskLevel.LOW,
        score=Decimal("0.60"),
        reasoning="Market strong",
    )
    sentiment.get_latest_sentiment = AsyncMock(return_value=cached_result)
    sentiment.evaluate_sentiment = AsyncMock(return_value=cached_result)
    sentiment.fetch_headlines = AsyncMock(
        return_value=["Bitcoin breaks out", "Ethereum layer 2 gains"]
    )
    return sentiment


@pytest.mark.asyncio
async def test_evaluator_deterministic(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_sentiment_svc: SentimentService,
) -> None:
    """Verify rule-based evaluation without LLM."""
    evaluator = AssetEvaluatorService(
        settings=test_settings,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment_svc,
        llm=None,
    )
    result = await evaluator.evaluate_assets(
        symbols=["LTC/USDT", "BTC/USDT"],
        mode=AllocationMode.AUTONOMOUS,
        total_equity=Decimal("100.00"),
    )
    assert len(result.rankings) == 2
    assert result.rankings[0].score >= result.rankings[1].score
    assert len(result.active_allocations) == 2
    mock_sentiment_svc.get_latest_sentiment.assert_awaited_once()
    mock_sentiment_svc.evaluate_sentiment.assert_not_awaited()


@pytest.mark.asyncio
async def test_evaluator_with_mock_llm(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_sentiment_svc: SentimentService,
) -> None:
    """Verify evaluation parsing when LLM response is returned."""
    mock_llm = AsyncMock()
    mock_response = MagicMock()
    mock_response.content = (
        '{"rankings": ['
        '{"symbol": "BTC/USDT", "sentiment": "BULLISH", "score": 0.85, '
        '"reasoning": "High institutional inflows"},'
        '{"symbol": "ETH/USDT", "sentiment": "NEUTRAL", "score": 0.10, '
        '"reasoning": "Consolidating near resistance"}'
        "]}"
    )
    mock_llm.ainvoke = AsyncMock(return_value=mock_response)

    evaluator = AssetEvaluatorService(
        settings=test_settings,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment_svc,
        llm=mock_llm,
    )

    result = await evaluator.evaluate_assets(
        symbols=["BTC/USDT", "ETH/USDT"],
        mode=AllocationMode.HYBRID,
        total_equity=Decimal("100.00"),
    )
    assert len(result.rankings) == 2
    assert result.rankings[0].symbol == "BTC/USDT"
    assert result.rankings[0].score == Decimal("0.85")
    assert result.rankings[0].sentiment == SentimentClassification.BULLISH


@pytest.mark.asyncio
async def test_evaluator_llm_failure_falls_back(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_sentiment_svc: SentimentService,
) -> None:
    """Verify fallback to deterministic evaluation if LLM throws error."""
    mock_llm = AsyncMock()
    mock_llm.ainvoke = AsyncMock(side_effect=RuntimeError("OpenAI API error"))

    evaluator = AssetEvaluatorService(
        settings=test_settings,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment_svc,
        llm=mock_llm,
    )

    result = await evaluator.evaluate_assets(
        symbols=["SOL/USDT", "LTC/USDT"],
        mode=AllocationMode.AUTONOMOUS,
        total_equity=Decimal("100.00"),
    )
    assert len(result.rankings) == 2
    assert result.rankings[0].score is not None


@pytest.mark.asyncio
async def test_evaluator_manual_allocation_preservation(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_sentiment_svc: SentimentService,
) -> None:
    """Verify manual allocations are honored during evaluation."""
    evaluator = AssetEvaluatorService(
        settings=test_settings,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment_svc,
        llm=None,
    )
    manual = [
        AssetAllocation(
            symbol="LTC/USDT",
            allocated_usd=Decimal("60.00"),
            manual_amount=Decimal("60.00"),
            is_manual=True,
            is_active=True,
        )
    ]
    result = await evaluator.evaluate_assets(
        symbols=["LTC/USDT", "BTC/USDT"],
        mode=AllocationMode.HYBRID,
        manual_allocations=manual,
        total_equity=Decimal("100.00"),
    )
    ltc_alloc = next(
        a for a in result.active_allocations if a.symbol == "LTC/USDT"
    )
    assert ltc_alloc.allocated_usd == Decimal("60.00")
    assert ltc_alloc.is_manual is True


def test_evaluator_get_llm_without_key(
    test_settings: Settings,
    mock_exchange: ExchangeService,
    mock_sentiment_svc: SentimentService,
) -> None:
    """Verify _get_llm returns None when API key is not configured."""
    cfg = test_settings.model_copy(update={"OPENAI_API_KEY": ""})
    evaluator = AssetEvaluatorService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment_svc,
        llm=None,
    )
    assert evaluator._get_llm() is None

    # With API key configured, _get_llm initializes ChatOpenAI and logs usage
    cfg_key = test_settings.model_copy(
        update={"OPENAI_API_KEY": "sk-test-eval"}
    )
    mock_store = MagicMock()
    eval_with_key = AssetEvaluatorService(
        settings=cfg_key,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment_svc,
        llm=None,
        storage=mock_store,
    )
    assert eval_with_key._get_llm() is not None
    fake_resp = MagicMock()
    fake_resp.usage_metadata = None
    fake_resp.response_metadata = {
        "model_name": "gpt-4o-mini",
        "token_usage": {
            "prompt_tokens": 50,
            "completion_tokens": 10,
            "total_tokens": 60,
        },
    }
    eval_with_key._llm = MagicMock(model_name=None)
    eval_with_key._record_llm_usage(fake_resp, "p" * 260, "r" * 260)
    assert mock_store.record_token_usage.call_count == 1
