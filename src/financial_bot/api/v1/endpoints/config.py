"""Headless REST API endpoints for runtime dynamic configuration."""

from typing import Annotated

from fastapi import APIRouter, Depends

from financial_bot.dependencies import get_portfolio
from financial_bot.domain.dynamic_config import DynamicConfig
from financial_bot.services.portfolio import PortfolioManagerService

router = APIRouter(prefix="/config", tags=["Configuration"])


@router.get("", response_model=DynamicConfig)
async def get_config(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> DynamicConfig:
    """Retrieve current dynamic runtime configuration."""
    return portfolio.get_dynamic_config()


@router.put("", response_model=DynamicConfig)
async def update_config(
    new_config: DynamicConfig,
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> DynamicConfig:
    """Update runtime configuration on the fly and rebalance strategies."""
    await portfolio.update_dynamic_config(new_config)
    return portfolio.get_dynamic_config()
