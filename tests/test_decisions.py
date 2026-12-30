"""Unit tests for OpenAI Decisions API (gpt-6-luna) integration."""

from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from financial_bot.config import Settings
from financial_bot.domain.models import (
    AllocationMode,
    RiskLevel,
    SentimentClassification,
    SentimentResult,
)
from financial_bot.domain.tokens import calculate_token_cost
from financial_bot.services.decisions_client import (
    DECISIONS_MODEL,
    MAX_DECISION_QUESTIONS,
    DecisionResponse,
    DecisionUsage,
    OpenAIDecisionsClient,
    normalize_rubric_score,
)
from financial_bot.services.evaluator import AssetEvaluatorService
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService


def test_normalize_rubric_score() -> None:
    """Verify 0-indexed Decisions rubric scores map to [-1.00, 1.00]."""
    assert normalize_rubric_score(0, 5) == Decimal("-1.00")
    assert normalize_rubric_score(2, 5) == Decimal("0.00")
    assert normalize_rubric_score(4, 5) == Decimal("1.00")
    assert normalize_rubric_score(3.2, 5) == Decimal("0.60")
    assert normalize_rubric_score(Decimal("1.0"), 5) == Decimal("-0.50")
    # Out-of-range scores are clamped safely
    assert normalize_rubric_score(99, 5) == Decimal("1.00")
    assert normalize_rubric_score(-5, 5) == Decimal("-1.00")

    with pytest.raises(ValueError, match="at least 2"):
        normalize_rubric_score(0, 1)


def test_calculate_token_cost_gpt_6_luna() -> None:
    """Verify gpt-6-luna pricing: $0.10/1M in, $0.01/1M cached, $0 out."""
    # 10,000 uncached input tokens = $0.001000; output tokens are free
    cost_uncached = calculate_token_cost(
        model="gpt-6-luna",
        prompt_tokens=10_000,
        completion_tokens=500,
    )
    assert cost_uncached == Decimal("0.001000")

    # 10,000 total input with 8,000 cached:
    # 2,000 * $0.10/1M ($0.000200) + 8,000 * $0.01/1M ($0.000080) = $0.000280
    cost_cached = calculate_token_cost(
        model="gpt-6-luna",
        prompt_tokens=10_000,
        completion_tokens=200,
        cached_tokens=8_000,
    )
    assert cost_cached == Decimal("0.000280")

    # Clamping when cached_tokens > prompt_tokens
    cost_clamped = calculate_token_cost(
        model="gpt-6-luna",
        prompt_tokens=1_000,
        completion_tokens=0,
        cached_tokens=5_000,
    )
    assert cost_clamped == Decimal("0.000010")


@pytest.mark.asyncio
async def test_decisions_client_create_decision_success() -> None:
    """Verify client posts to /decisions with gpt-6-luna and parses usage."""
    mock_http = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {
        "model": "gpt-6-luna",
        "answers": [
            {
                "type": "choice",
                "name": "macro_sentiment",
                "choice": "BULLISH",
                "confidence": 0.91,
            },
            {"type": "choice", "choice": "IGNORED_NO_NAME"},
        ],
        "usage": {
            "input_tokens": 1200,
            "output_tokens": 0,
            "input_tokens_details": {
                "cached_tokens": 1000,
                "cache_write_tokens": 200,
            },
        },
    }
    mock_http.post.return_value = mock_resp

    client = OpenAIDecisionsClient(
        api_key="sk-test",
        base_url="https://api.openai.com/v1/",
        http_client=mock_http,
    )
    questions = [
        {
            "type": "choice",
            "name": "macro_sentiment",
            "instructions": "Classify sentiment",
            "choices": [{"value": "BULLISH"}, {"value": "BEARISH"}],
        }
    ]
    result = await client.create_decision(
        input_data="Bitcoin rallies",
        questions=questions,
    )

    mock_http.post.assert_awaited_once()
    call_args = mock_http.post.call_args
    assert call_args.args[0] == "https://api.openai.com/v1/decisions"
    assert call_args.kwargs["json"]["model"] == DECISIONS_MODEL
    assert call_args.kwargs["headers"]["Authorization"] == "Bearer sk-test"
    assert result.model == "gpt-6-luna"
    assert result.answers["macro_sentiment"]["choice"] == "BULLISH"
    assert result.usage.input_tokens == 1200
    assert result.usage.cached_tokens == 1000
    assert result.usage.cache_write_tokens == 200
    assert result.usage.total_tokens == 1200


@pytest.mark.asyncio
async def test_decisions_client_closes_internal_http_client() -> None:
    """Verify internally created httpx.AsyncClient is closed after request."""
    fake_http = AsyncMock(spec=httpx.AsyncClient)
    fake_resp = MagicMock()
    fake_resp.raise_for_status = MagicMock()
    fake_resp.json.return_value = {
        "model": DECISIONS_MODEL,
        "answers": [],
        "usage": {"input_tokens": 10, "output_tokens": 0},
    }
    fake_http.post.return_value = fake_resp

    with patch(
        "financial_bot.services.decisions_client.httpx.AsyncClient",
        return_value=fake_http,
    ):
        client = OpenAIDecisionsClient(api_key="sk-test")
        resp = await client.create_decision(
            input_data="ping",
            questions=[
                {
                    "type": "predicate",
                    "name": "ok",
                    "instructions": "Is this ok?",
                }
            ],
        )

    assert resp.usage.input_tokens == 10
    fake_http.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_decisions_client_question_count_validation() -> None:
    """Verify empty or oversized question lists raise ValueError."""
    client = OpenAIDecisionsClient(api_key="sk-test")

    with pytest.raises(ValueError, match="questions must contain"):
        await client.create_decision(input_data="test", questions=[])

    too_many = [
        {"type": "predicate", "name": f"q{i}", "instructions": "?"}
        for i in range(MAX_DECISION_QUESTIONS + 1)
    ]
    with pytest.raises(ValueError, match="questions must contain"):
        await client.create_decision(input_data="test", questions=too_many)


@pytest.mark.asyncio
async def test_sentiment_decisions_mode_success_and_token_recording(
    tmp_path: Path,
) -> None:
    """Verify SentimentService uses Decisions API and logs luna costs."""
    settings = Settings(
        DB_PATH=str(tmp_path / "decisions_sent.db"),
        AUDIT_LOG_PATH=str(tmp_path / "decisions_sent.jsonl"),
        OPENAI_API_KEY="sk-test",
        LLM_PROVIDER="decisions",
        LLM_MODEL="gpt-4o-mini",
    )
    storage = StorageService(settings=settings)

    mock_client = AsyncMock(spec=OpenAIDecisionsClient)
    mock_client.create_decision.return_value = DecisionResponse(
        model=DECISIONS_MODEL,
        answers={
            "macro_sentiment": {
                "type": "choice",
                "name": "macro_sentiment",
                "choice": "BULLISH",
                "confidence": 0.88,
            },
            "risk_level": {
                "type": "choice",
                "name": "risk_level",
                "choice": "LOW",
                "confidence": 0.82,
            },
            "sentiment_score": {
                "type": "score",
                "name": "sentiment_score",
                "score": 3.4,
                "confidence": 0.76,
            },
        },
        raw_answers=[{"type": "choice", "name": "macro_sentiment"}],
        usage=DecisionUsage(
            input_tokens=500,
            output_tokens=0,
            cached_tokens=0,
            cache_write_tokens=0,
        ),
    )

    service = SentimentService(
        settings=settings,
        storage=storage,
        decisions_client=mock_client,
    )
    result = await service.evaluate_sentiment(
        headlines=["Bitcoin ETF inflows hit record high"]
    )

    assert result.sentiment == SentimentClassification.BULLISH
    assert result.risk_level == RiskLevel.LOW
    assert result.score == Decimal("0.70")
    assert result.confidence == Decimal("0.82")
    assert "gpt-6-luna" in result.reasoning
    assert "88% conf" in result.reasoning

    records = storage.get_token_usage_history(caller="macro_sentiment")
    assert len(records) == 1
    assert records[0].model == "gpt-6-luna"
    assert records[0].prompt_tokens == 500
    assert records[0].completion_tokens == 0
    assert records[0].cost_usd == Decimal("0.000050")


@pytest.mark.asyncio
async def test_sentiment_decisions_refusal_and_error_fallback(
    test_settings: Settings,
) -> None:
    """Verify Decisions refusal or API error falls back deterministically."""
    cfg = test_settings.model_copy(
        update={"LLM_PROVIDER": "decisions", "OPENAI_API_KEY": "sk-test"}
    )

    # Case 1: Refusal answer
    refusal_client = AsyncMock(spec=OpenAIDecisionsClient)
    refusal_client.create_decision.return_value = DecisionResponse(
        model=DECISIONS_MODEL,
        answers={
            "macro_sentiment": {"type": "refusal", "name": "macro_sentiment"},
            "risk_level": {
                "type": "choice",
                "name": "risk_level",
                "choice": "LOW",
            },
            "sentiment_score": {
                "type": "score",
                "name": "sentiment_score",
                "score": 2.0,
            },
        },
        raw_answers=[],
        usage=DecisionUsage(input_tokens=100),
    )
    svc_refusal = SentimentService(
        settings=cfg, decisions_client=refusal_client
    )
    res_refusal = await svc_refusal.evaluate_sentiment(
        headlines=["Crypto market rally and surge"]
    )
    assert res_refusal.sentiment == SentimentClassification.BULLISH
    assert "Rule-based" in res_refusal.reasoning

    # Case 2: No API key -> lazy client returns None -> deterministic
    no_key_cfg = cfg.model_copy(update={"OPENAI_API_KEY": ""})
    svc_no_key = SentimentService(settings=no_key_cfg)
    assert svc_no_key._get_decisions_client() is None
    res_no_key = await svc_no_key.evaluate_sentiment(
        headlines=["Exchange hack causes crash"]
    )
    assert res_no_key.sentiment == SentimentClassification.BEARISH

    # Case 3: Lazy initialization creates OpenAIDecisionsClient
    svc_lazy = SentimentService(settings=cfg)
    lazy_client = svc_lazy._get_decisions_client()
    assert isinstance(lazy_client, OpenAIDecisionsClient)

    # Case 4: Storage error & storage=None during token recording
    svc_no_key._record_decisions_usage(
        decision_resp=DecisionResponse(
            model=DECISIONS_MODEL,
            answers={},
            raw_answers=[],
            usage=DecisionUsage(input_tokens=10),
        ),
        prompt_text="p",
        response_text="r",
    )
    bad_storage = MagicMock()
    bad_storage.record_token_usage.side_effect = RuntimeError("db locked")
    svc_bad_storage = SentimentService(
        settings=cfg, storage=bad_storage, decisions_client=refusal_client
    )
    svc_bad_storage._record_decisions_usage(
        decision_resp=DecisionResponse(
            model=DECISIONS_MODEL,
            answers={},
            raw_answers=[],
            usage=DecisionUsage(input_tokens=100),
        ),
        prompt_text="x" * 300,
        response_text="y" * 300,
    )


@pytest.mark.asyncio
async def test_evaluator_decisions_mode_success_and_partial_refusal(
    tmp_path: Path,
) -> None:
    """Verify AssetEvaluatorService uses Decisions API with input_json."""
    settings = Settings(
        DB_PATH=str(tmp_path / "decisions_eval.db"),
        AUDIT_LOG_PATH=str(tmp_path / "decisions_eval.jsonl"),
        OPENAI_API_KEY="sk-test",
        LLM_PROVIDER="decisions",
    )
    storage = StorageService(settings=settings)

    mock_exchange = MagicMock(spec=ExchangeService)
    mock_exchange.fetch_market_stats = AsyncMock(
        side_effect=lambda sym: {
            "last_price": Decimal("100.00"),
            "volume_24h_usd": Decimal("1000000.00"),
            "price_change_24h_pct": Decimal("4.20"),
            "volatility_24h_pct": Decimal("3.80"),
        }
    )
    mock_sentiment = MagicMock(spec=SentimentService)
    mock_sentiment.get_latest_sentiment = AsyncMock(
        return_value=SentimentResult(
            sentiment=SentimentClassification.NEUTRAL,
            risk_level=RiskLevel.MEDIUM,
            score=Decimal("0.00"),
            reasoning="Neutral",
        )
    )
    mock_sentiment.fetch_headlines = AsyncMock(
        return_value=["BTC breaks higher", "ETH staking grows"]
    )

    mock_client = AsyncMock(spec=OpenAIDecisionsClient)
    mock_client.create_decision.return_value = DecisionResponse(
        model=DECISIONS_MODEL,
        answers={
            "score__BTC/USDT": {
                "type": "score",
                "name": "score__BTC/USDT",
                "score": 3.6,
                "confidence": 0.85,
            },
            "sentiment__BTC/USDT": {
                "type": "choice",
                "name": "sentiment__BTC/USDT",
                "choice": "BULLISH",
                "confidence": 0.90,
            },
            # Partial refusal for ETH/USDT -> should default to neutral 0.00
            "score__ETH/USDT": {
                "type": "refusal",
                "name": "score__ETH/USDT",
            },
            "sentiment__ETH/USDT": {
                "type": "refusal",
                "name": "sentiment__ETH/USDT",
            },
        },
        raw_answers=[{"type": "score", "name": "score__BTC/USDT"}],
        usage=DecisionUsage(input_tokens=900, output_tokens=0),
    )

    evaluator = AssetEvaluatorService(
        settings=settings,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment,
        storage=storage,
        decisions_client=mock_client,
    )
    result = await evaluator.evaluate_assets(
        symbols=["BTC/USDT", "ETH/USDT"],
        mode=AllocationMode.AUTONOMOUS,
        total_equity=Decimal("100.00"),
    )

    assert len(result.rankings) == 2
    assert result.rankings[0].symbol == "BTC/USDT"
    assert result.rankings[0].score == Decimal("0.80")
    assert result.rankings[0].sentiment == SentimentClassification.BULLISH
    assert "gpt-6-luna" in result.rankings[0].reasoning

    assert result.rankings[1].symbol == "ETH/USDT"
    assert result.rankings[1].score == Decimal("0.00")
    assert result.rankings[1].sentiment == SentimentClassification.NEUTRAL

    records = storage.get_token_usage_history(caller="market_intelligence")
    assert len(records) == 1
    assert records[0].model == "gpt-6-luna"
    assert records[0].cost_usd == Decimal("0.000090")


@pytest.mark.asyncio
async def test_evaluator_decisions_all_refused_and_fallbacks(
    test_settings: Settings,
) -> None:
    """Verify full refusal, missing key, and storage error handling."""
    cfg = test_settings.model_copy(
        update={"LLM_PROVIDER": "decisions", "OPENAI_API_KEY": "sk-test"}
    )
    mock_exchange = MagicMock(spec=ExchangeService)
    mock_exchange.fetch_market_stats = AsyncMock(
        return_value={
            "last_price": Decimal("70.00"),
            "volume_24h_usd": Decimal("200000.00"),
            "price_change_24h_pct": Decimal("2.00"),
            "volatility_24h_pct": Decimal("4.00"),
        }
    )
    mock_sentiment = MagicMock(spec=SentimentService)
    mock_sentiment.get_latest_sentiment = AsyncMock(
        return_value=SentimentResult(
            sentiment=SentimentClassification.NEUTRAL,
            risk_level=RiskLevel.MEDIUM,
            score=Decimal("0.10"),
            reasoning="Neutral",
        )
    )
    mock_sentiment.fetch_headlines = AsyncMock(return_value=["Sideways"])

    # Case 1: All refused -> falls back to deterministic
    refuse_all = AsyncMock(spec=OpenAIDecisionsClient)
    refuse_all.create_decision.return_value = DecisionResponse(
        model=DECISIONS_MODEL,
        answers={},
        raw_answers=[],
        usage=DecisionUsage(input_tokens=100),
    )
    eval_refused = AssetEvaluatorService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment,
        decisions_client=refuse_all,
    )
    res_refused = await eval_refused.evaluate_assets(
        symbols=["LTC/USDT"],
        mode=AllocationMode.AUTONOMOUS,
        total_equity=Decimal("100.00"),
    )
    assert "Algorithmic score" in res_refused.rankings[0].reasoning

    # Case 2: No API key -> deterministic fallback
    no_key_cfg = cfg.model_copy(update={"OPENAI_API_KEY": ""})
    eval_no_key = AssetEvaluatorService(
        settings=no_key_cfg,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment,
    )
    assert eval_no_key._get_decisions_client() is None
    res_no_key = await eval_no_key.evaluate_assets(
        symbols=["LTC/USDT"],
        mode=AllocationMode.AUTONOMOUS,
        total_equity=Decimal("100.00"),
    )
    assert "Algorithmic score" in res_no_key.rankings[0].reasoning

    # Case 3: Lazy client initialization
    eval_lazy = AssetEvaluatorService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment,
    )
    assert isinstance(eval_lazy._get_decisions_client(), OpenAIDecisionsClient)

    # Case 4: Storage error & storage=None during token recording
    eval_no_key._record_decisions_usage(
        decision_resp=DecisionResponse(
            model=DECISIONS_MODEL,
            answers={},
            raw_answers=[],
            usage=DecisionUsage(input_tokens=10),
        ),
        prompt_text="p",
        response_text="r",
    )
    bad_storage = MagicMock()
    bad_storage.record_token_usage.side_effect = RuntimeError("db error")
    eval_bad_storage = AssetEvaluatorService(
        settings=cfg,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment,
        storage=bad_storage,
        decisions_client=refuse_all,
    )
    eval_bad_storage._record_decisions_usage(
        decision_resp=DecisionResponse(
            model=DECISIONS_MODEL,
            answers={},
            raw_answers=[],
            usage=DecisionUsage(input_tokens=100),
        ),
        prompt_text="p" * 300,
        response_text="r" * 300,
    )
