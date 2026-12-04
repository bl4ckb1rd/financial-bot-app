"""Unit and integration tests for LLM token usage tracking and analytics."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from financial_bot.config import Settings
from financial_bot.domain.tokens import (
    TokenUsageRecord,
    calculate_token_cost,
)
from financial_bot.main import app
from financial_bot.services.evaluator import AssetEvaluatorService
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService


def test_calculate_token_cost() -> None:
    """Test cost calculation across known models and default fallbacks."""
    # gpt-4o-mini: $0.15 / 1M prompt, $0.60 / 1M completion
    # 10,000 prompt = $0.0015, 5,000 completion = $0.003 -> total $0.0045
    cost_mini = calculate_token_cost(
        model="gpt-4o-mini",
        prompt_tokens=10000,
        completion_tokens=5000,
    )
    assert cost_mini == Decimal("0.004500")

    # gpt-4o: $2.50 / 1M prompt, $10.00 / 1M completion
    # 1,000 prompt = $0.0025, 1,000 completion = $0.010 -> total $0.0125
    cost_4o = calculate_token_cost(
        model="gpt-4o",
        prompt_tokens=1000,
        completion_tokens=1000,
    )
    assert cost_4o == Decimal("0.012500")

    # Zero tokens
    cost_zero = calculate_token_cost(
        model="gpt-4o-mini",
        prompt_tokens=0,
        completion_tokens=0,
    )
    assert cost_zero == Decimal("0.000000")

    # Unknown model fallback (uses mini tier)
    cost_unknown = calculate_token_cost(
        model="custom-future-model",
        prompt_tokens=10000,
        completion_tokens=5000,
    )
    assert cost_unknown == Decimal("0.004500")


def test_storage_token_usage_lifecycle(tmp_path: Path) -> None:
    """Test recording, summarizing, history filtering, and grouping."""
    db_file = tmp_path / "tokens_test.db"
    audit_file = tmp_path / "tokens_test.jsonl"
    settings = Settings(
        DB_PATH=str(db_file),
        AUDIT_LOG_PATH=str(audit_file),
    )
    storage = StorageService(settings=settings)

    now = datetime.now(UTC)
    ts_today = now.isoformat()
    ts_3d_ago = (now - timedelta(days=3)).isoformat()
    ts_15d_ago = (now - timedelta(days=15)).isoformat()
    ts_45d_ago = (now - timedelta(days=45)).isoformat()

    # Seed 4 records across different time windows, callers, and models
    rec1 = TokenUsageRecord(
        timestamp=ts_today,
        caller="macro_sentiment",
        model="gpt-4o-mini",
        prompt_tokens=1000,
        completion_tokens=200,
        total_tokens=1200,
        cost_usd=Decimal("0.000270"),
        prompt_preview="Today sentiment headlines",
        response_preview="Bullish evaluation",
    )
    rec2 = TokenUsageRecord(
        timestamp=ts_3d_ago,
        caller="market_intelligence",
        model="gpt-4o-mini",
        prompt_tokens=2000,
        completion_tokens=500,
        total_tokens=2500,
        cost_usd=Decimal("0.000600"),
        prompt_preview="Ranking 6 coins",
        response_preview="Top score BTC",
    )
    rec3 = TokenUsageRecord(
        timestamp=ts_15d_ago,
        caller="macro_sentiment",
        model="gpt-4o",
        prompt_tokens=1500,
        completion_tokens=300,
        total_tokens=1800,
        cost_usd=Decimal("0.006750"),
        prompt_preview="Two weeks ago",
        response_preview="Neutral",
    )
    rec4 = TokenUsageRecord(
        timestamp=ts_45d_ago,
        caller="macro_sentiment",
        model="gpt-4o-mini",
        prompt_tokens=500,
        completion_tokens=100,
        total_tokens=600,
        cost_usd=Decimal("0.000135"),
        prompt_preview="Old test",
        response_preview="Neutral",
    )

    for r in [rec1, rec2, rec3, rec4]:
        storage.record_token_usage(r)

    # 1. Summary Check
    summary = storage.get_token_usage_summary()
    assert summary.today.request_count == 1
    assert summary.today.total_tokens == 1200
    assert summary.today.cost_usd == Decimal("0.000270")

    assert summary.this_week.request_count == 2
    assert summary.this_week.total_tokens == 3700

    assert summary.this_month.request_count == 3
    assert summary.this_month.total_tokens == 5500

    assert summary.all_time.request_count == 4
    assert summary.all_time.total_tokens == 6100

    # 2. History with Filters
    # Filter by caller
    sent_recs = storage.get_token_usage_history(caller="macro_sentiment")
    assert len(sent_recs) == 3
    for s in sent_recs:
        assert s.caller == "macro_sentiment"

    # Filter by model
    model_recs = storage.get_token_usage_history(model="gpt-4o")
    assert len(model_recs) == 1
    assert model_recs[0].model == "gpt-4o"

    # Pagination
    paged = storage.get_token_usage_history(limit=2, offset=0)
    # Ordered by id DESC (latest inserted)
    assert paged[0].prompt_tokens == 500

    # 3. Breakdown Grouping
    group_by_caller = storage.get_token_usage_breakdown(group_by="caller")
    caller_map = {g.group_key: g for g in group_by_caller}
    assert "macro_sentiment" in caller_map
    assert "market_intelligence" in caller_map
    assert caller_map["macro_sentiment"].request_count == 3
    assert caller_map["market_intelligence"].request_count == 1

    group_by_model = storage.get_token_usage_breakdown(group_by="model")
    model_map = {g.group_key: g for g in group_by_model}
    assert "gpt-4o-mini" in model_map
    assert "gpt-4o" in model_map
    assert model_map["gpt-4o-mini"].request_count == 3
    assert model_map["gpt-4o"].request_count == 1

    group_by_day = storage.get_token_usage_breakdown(group_by="day")
    assert len(group_by_day) >= 3


@pytest.mark.asyncio
async def test_tokens_api_endpoints() -> None:
    """Test REST API routes /tokens/summary, /history, and /breakdown."""
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        # Summary
        sum_resp = await client.get("/api/v1/tokens/summary")
        assert sum_resp.status_code == 200
        sum_data = sum_resp.json()
        assert "today" in sum_data
        assert "this_week" in sum_data
        assert "this_month" in sum_data
        assert "all_time" in sum_data

        # History
        hist_resp = await client.get("/api/v1/tokens/history?limit=10")
        assert hist_resp.status_code == 200
        assert isinstance(hist_resp.json(), list)

        # Breakdown
        break_resp = await client.get(
            "/api/v1/tokens/breakdown?group_by=caller"
        )
        assert break_resp.status_code == 200
        assert isinstance(break_resp.json(), list)


@pytest.mark.asyncio
async def test_sentiment_service_token_recording(tmp_path: Path) -> None:
    """Verify SentimentService extracts tokens and records to storage."""
    db_file = tmp_path / "sentiment_tokens.db"
    audit_file = tmp_path / "sentiment_tokens.jsonl"
    settings = Settings(
        DB_PATH=str(db_file),
        AUDIT_LOG_PATH=str(audit_file),
        OPENAI_API_KEY="sk-test",
    )
    storage = StorageService(settings=settings)

    mock_llm = AsyncMock()
    mock_resp = MagicMock()
    mock_resp.content = (
        '{"sentiment": "BULLISH", "risk_level": "LOW", '
        '"score": 0.8, "reasoning": "Strong rally"}'
    )
    mock_resp.usage_metadata = {
        "input_tokens": 420,
        "output_tokens": 65,
        "total_tokens": 485,
    }
    mock_resp.response_metadata = {
        "model_name": "gpt-4o-mini-2024-07-18",
    }
    mock_llm.ainvoke.return_value = mock_resp

    service = SentimentService(
        settings=settings,
        llm=mock_llm,
        storage=storage,
    )
    result = await service.evaluate_sentiment(headlines=["Bitcoin breaks 85k"])
    assert result.sentiment == "BULLISH"

    records = storage.get_token_usage_history(caller="macro_sentiment")
    assert len(records) == 1
    rec = records[0]
    assert rec.prompt_tokens == 420
    assert rec.completion_tokens == 65
    assert rec.total_tokens == 485
    assert rec.cost_usd > Decimal("0.000000")


@pytest.mark.asyncio
async def test_evaluator_service_token_recording(tmp_path: Path) -> None:
    """Verify AssetEvaluatorService records token metrics from LLM ranking."""
    db_file = tmp_path / "evaluator_tokens.db"
    audit_file = tmp_path / "evaluator_tokens.jsonl"
    settings = Settings(
        DB_PATH=str(db_file),
        AUDIT_LOG_PATH=str(audit_file),
        OPENAI_API_KEY="sk-test",
    )
    storage = StorageService(settings=settings)

    mock_exchange = AsyncMock()
    mock_sentiment = AsyncMock()
    mock_sentiment.evaluate_sentiment.return_value = MagicMock(
        score=Decimal("0.5")
    )

    mock_llm = AsyncMock()
    mock_resp = MagicMock()
    mock_resp.content = (
        '{"rankings": [{"symbol": "BTC/USDT", "sentiment": "BULLISH", '
        '"score": 0.9, "reasoning": "Leader"}]}'
    )
    mock_resp.usage_metadata = {
        "input_tokens": 850,
        "output_tokens": 120,
        "total_tokens": 970,
    }
    mock_resp.response_metadata = {
        "model_name": "gpt-4o-mini",
    }
    mock_llm.ainvoke.return_value = mock_resp

    service = AssetEvaluatorService(
        settings=settings,
        exchange=mock_exchange,
        sentiment_service=mock_sentiment,
        llm=mock_llm,
        storage=storage,
    )

    evals = await service._evaluate_with_llm(
        symbols=["BTC/USDT"],
        market_stats={"BTC/USDT": {"last_price": Decimal("85000.00")}},
        headlines=["Crypto momentum high"],
        llm=mock_llm,
    )
    assert len(evals) == 1
    assert evals[0].symbol == "BTC/USDT"

    records = storage.get_token_usage_history(caller="market_intelligence")
    assert len(records) == 1
    rec = records[0]
    assert rec.prompt_tokens == 850
    assert rec.completion_tokens == 120
    assert rec.total_tokens == 970
    assert rec.caller == "market_intelligence"
