"""LLM token consumption and cost analytics endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from financial_bot.dependencies import get_storage
from financial_bot.domain.tokens import (
    GroupByDimension,
    TokenUsageGroup,
    TokenUsageRecord,
    TokenUsageSummary,
)
from financial_bot.services.storage import StorageService

router = APIRouter(prefix="/tokens", tags=["Token Tracking & Cost"])


@router.get("/summary", response_model=TokenUsageSummary)
async def get_token_summary(
    storage: Annotated[StorageService, Depends(get_storage)],
) -> TokenUsageSummary:
    """Retrieve multi-timeframe token metrics (Day/Week/Month)."""
    return storage.get_token_usage_summary()


@router.get("/history", response_model=list[TokenUsageRecord])
async def get_token_history(
    storage: Annotated[StorageService, Depends(get_storage)],
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    caller: Annotated[str | None, Query()] = None,
    model: Annotated[str | None, Query()] = None,
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
) -> list[TokenUsageRecord]:
    """Retrieve detailed message-by-message token usage logs with filters."""
    return storage.get_token_usage_history(
        limit=limit,
        offset=offset,
        caller=caller,
        model=model,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/breakdown", response_model=list[TokenUsageGroup])
async def get_token_breakdown(
    storage: Annotated[StorageService, Depends(get_storage)],
    group_by: Annotated[GroupByDimension, Query()] = "day",
) -> list[TokenUsageGroup]:
    """Retrieve aggregated token metrics grouped by day, caller, or model."""
    return storage.get_token_usage_breakdown(group_by=group_by)
