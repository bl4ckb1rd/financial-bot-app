"""Macro news sentiment endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends

from ltc_bot.dependencies import get_sentiment
from ltc_bot.domain.models import SentimentResult
from ltc_bot.services.sentiment import SentimentService

router = APIRouter(prefix="/sentiment", tags=["Sentiment & Risk"])


@router.get("", response_model=SentimentResult)
async def get_sentiment_status(
    sentiment_service: Annotated[SentimentService, Depends(get_sentiment)],
) -> SentimentResult:
    """Retrieve the latest sentiment analysis and risk score."""
    return await sentiment_service.get_latest_sentiment()


@router.post("/refresh", response_model=SentimentResult)
async def refresh_sentiment(
    sentiment_service: Annotated[SentimentService, Depends(get_sentiment)],
) -> SentimentResult:
    """Trigger out-of-band evaluation of latest news headlines."""
    return await sentiment_service.evaluate_sentiment()
