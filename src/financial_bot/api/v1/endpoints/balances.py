"""Account balances endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends

from financial_bot.dependencies import get_exchange, get_portfolio
from financial_bot.domain.models import Balance
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.portfolio import PortfolioManagerService

router = APIRouter(prefix="/balances", tags=["Balances"])


@router.get("", response_model=dict[str, Balance])
async def get_balances(
    exchange: Annotated[ExchangeService, Depends(get_exchange)],
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> dict[str, Balance]:
    """Retrieve asset balances for base and quote currencies."""
    force_real = portfolio.dynamic_config.use_real_balance
    return await exchange.fetch_balances(force_real=force_real)
