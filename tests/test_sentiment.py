"""Unit tests for LangChain sentiment analysis and risk guard service."""

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from financial_bot.config import Settings
from financial_bot.domain.models import (
    RiskLevel,
    SentimentClassification,
)
from financial_bot.services.sentiment import SentimentService


@pytest.fixture
def sample_rss_xml() -> str:
    """Provide sample RSS XML payload matching news feeds."""
    return """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
        <channel>
            <title>Crypto News</title>
            <item>
                <title>Litecoin Network Hash Rate Reaches High</title>
                <link>https://example.com/1</link>
            </item>
            <item>
                <title>Bitcoin ETF Sees Record Institutional Inflow</title>
                <link>https://example.com/2</link>
            </item>
            <item>
                <description>Missing title item</description>
            </item>
        </channel>
    </rss>
    """


@pytest.mark.asyncio
async def test_sentiment_deterministic_fallback_bullish(
    sentiment_service: SentimentService,
) -> None:
    """Verify keyword fallback detection for bullish news."""
    headlines = [
        "Litecoin rallies with massive growth and strong surge",
        "Crypto market gains momentum",
    ]
    result = await sentiment_service.evaluate_sentiment(headlines)
    assert result.sentiment == SentimentClassification.BULLISH
    assert result.risk_level == RiskLevel.LOW
    assert result.score > Decimal("0.0")


@pytest.mark.asyncio
async def test_sentiment_deterministic_fallback_bearish(
    sentiment_service: SentimentService,
) -> None:
    """Verify keyword fallback detection for bearish news."""
    headlines = [
        "Major exchange hack leads to crypto market crash and dump",
        "Regulators ban mining in new crackdown",
    ]
    result = await sentiment_service.evaluate_sentiment(headlines)
    assert result.sentiment == SentimentClassification.BEARISH
    assert result.risk_level == RiskLevel.HIGH
    assert result.score < Decimal("0.0")


@pytest.mark.asyncio
async def test_sentiment_deterministic_fallback_neutral(
    sentiment_service: SentimentService,
) -> None:
    """Verify keyword fallback detection for balanced or neutral news."""
    headlines = [
        "Network difficulty adjusts as expected",
        "Miners maintain steady hash rate",
    ]
    result = await sentiment_service.evaluate_sentiment(headlines)
    assert result.sentiment == SentimentClassification.NEUTRAL
    assert result.risk_level == RiskLevel.MEDIUM
    assert result.score == Decimal("0.00")


@pytest.mark.asyncio
async def test_sentiment_with_llm_success(test_settings: Settings) -> None:
    """Verify structured output parsing from LLM completion."""
    mock_llm = AsyncMock()
    valid_json = """```json
{
  "sentiment": "BULLISH",
  "risk_level": "LOW",
  "score": "0.75",
  "reasoning": "Strong macroeconomic indicators and institutional inflows"
}
```"""
    mock_response = AsyncMock()
    mock_response.content = valid_json
    mock_llm.ainvoke.return_value = mock_response

    service = SentimentService(settings=test_settings, llm=mock_llm)
    result = await service.evaluate_sentiment(["LTC adoption expands"])

    assert result.sentiment == SentimentClassification.BULLISH
    assert result.risk_level == RiskLevel.LOW
    assert result.score == Decimal("0.75")
    latest = await service.get_latest_sentiment()
    assert latest == result


@pytest.mark.asyncio
async def test_sentiment_with_corrupted_llm_json(
    test_settings: Settings,
) -> None:
    """Verify fallback to deterministic rules when LLM output is corrupted."""
    mock_llm = AsyncMock()
    mock_response = AsyncMock()
    mock_response.content = "INVALID NON-JSON RESPONSE {broken"
    mock_llm.ainvoke.return_value = mock_response

    service = SentimentService(settings=test_settings, llm=mock_llm)
    headlines = ["Market experiences strong surge"]
    result = await service.evaluate_sentiment(headlines)

    # Should not crash; gracefully fall back to keyword evaluator
    assert result.sentiment == SentimentClassification.BULLISH


@pytest.mark.asyncio
async def test_fetch_headlines_rss_xml_success(
    test_settings: Settings, sample_rss_xml: str
) -> None:
    """Verify parsing and aggregation of RSS XML feeds."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.text = sample_rss_xml
    mock_client.get.return_value = mock_resp

    service = SentimentService(settings=test_settings, http_client=mock_client)
    headlines = await service.fetch_headlines()
    assert len(headlines) == 2
    assert "Litecoin Network Hash Rate Reaches High" in headlines
    assert "Bitcoin ETF Sees Record Institutional Inflow" in headlines


@pytest.mark.asyncio
async def test_fetch_headlines_partial_feed_failure(
    test_settings: Settings, sample_rss_xml: str
) -> None:
    """Verify resilient fallback when one RSS feed fails but others work."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    good_resp = MagicMock()
    good_resp.status_code = 200
    good_resp.text = sample_rss_xml

    bad_resp = MagicMock()
    bad_resp.status_code = 500

    # First feed fails, second succeeds, third raises exception
    mock_client.get.side_effect = [
        bad_resp,
        good_resp,
        httpx.ConnectTimeout("Timeout connecting"),
    ]

    service = SentimentService(settings=test_settings, http_client=mock_client)
    headlines = await service.fetch_headlines()
    assert len(headlines) == 2
    assert "Litecoin Network Hash Rate Reaches High" in headlines


@pytest.mark.asyncio
async def test_fetch_headlines_json_fallback(
    test_settings: Settings,
) -> None:
    """Verify compatibility when endpoint returns JSON instead of XML."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.text = '{"results": [{"title": "JSON Feed Article"}]}'
    mock_resp.json.return_value = {"results": [{"title": "JSON Feed Article"}]}
    mock_client.get.return_value = mock_resp

    service = SentimentService(settings=test_settings, http_client=mock_client)
    headlines = await service.fetch_headlines()
    assert len(headlines) == 1
    assert "JSON Feed Article" in headlines


def test_parse_rss_titles_invalid_xml(
    sentiment_service: SentimentService,
) -> None:
    """Verify invalid XML content does not crash the RSS parser."""
    titles = sentiment_service._parse_rss_titles("NOT VALID XML <<??")
    assert titles == []


@pytest.mark.asyncio
async def test_fetch_headlines_http_failure_fallback(
    test_settings: Settings,
) -> None:
    """Verify fallback headlines when all HTTP requests fail."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get.side_effect = httpx.ConnectError("Network down")

    service = SentimentService(settings=test_settings, http_client=mock_client)
    headlines = await service.fetch_headlines()
    assert len(headlines) > 0
    assert "Litecoin" in headlines[0]


def test_default_rss_feeds_replaces_coindesk(test_settings: Settings) -> None:
    """Verify broken CoinDesk RSS feed is replaced with CryptoSlate."""
    assert "https://cryptoslate.com/feed/" in test_settings.RSS_FEEDS
    assert all("coindesk.com" not in url for url in test_settings.RSS_FEEDS)


@pytest.mark.asyncio
async def test_sentiment_headline_hash_deduplication(
    test_settings: Settings,
) -> None:
    """Verify scheduled polls skip LLM when fetched headlines are unchanged."""
    mock_llm = AsyncMock()
    mock_response = AsyncMock()
    mock_response.content = """{
      "sentiment": "BULLISH",
      "risk_level": "LOW",
      "score": "0.60",
      "reasoning": "Strong inflows"
    }"""
    mock_llm.ainvoke.return_value = mock_response

    service = SentimentService(settings=test_settings, llm=mock_llm)
    fetch_mock = AsyncMock(return_value=["BTC breaks out", "ETH rallies"])
    service.fetch_headlines = fetch_mock  # type: ignore[method-assign]

    # Poll 1 evaluates via LLM
    res1 = await service.evaluate_sentiment()
    assert res1.sentiment == SentimentClassification.BULLISH
    assert mock_llm.ainvoke.await_count == 1

    # Poll 2 with identical headlines returns cached result without LLM call
    res2 = await service.evaluate_sentiment()
    assert res2 == res1
    assert mock_llm.ainvoke.await_count == 1

    # Poll 3 with changed headlines re-evaluates via LLM
    fetch_mock.return_value = ["BTC consolidates", "ETH steady"]
    await service.evaluate_sentiment()
    assert mock_llm.ainvoke.await_count == 2

    # Explicit headlines override always evaluates even if identical
    await service.evaluate_sentiment(
        headlines=["BTC consolidates", "ETH steady"]
    )
    assert mock_llm.ainvoke.await_count == 3
