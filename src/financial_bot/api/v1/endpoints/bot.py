"""Bot lifecycle, audit, allocations, and multi-asset control endpoints."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from financial_bot.dependencies import get_portfolio, get_storage
from financial_bot.domain.models import (
    AllocationMode,
    AssetAllocation,
    AuditLogEntry,
    BotState,
    CoinRankingResult,
    PortfolioAnalytics,
    TradeRecord,
)
from financial_bot.services.portfolio import PortfolioManagerService
from financial_bot.services.storage import StorageService

router = APIRouter(prefix="/bot", tags=["Bot Control"])


class AllocationUpdateRequest(BaseModel):
    """Payload to update capital allocation or strategy mode."""

    symbol: str | None = None
    manual_amount_usd: Decimal | None = None
    manual_percentage: Decimal | None = None
    mode: AllocationMode | None = None


@router.get("/status", response_model=BotState)
async def get_bot_status(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> BotState:
    """Retrieve runtime state and metrics for the trading bot."""
    return await portfolio.get_state()


@router.post("/start", response_model=BotState)
async def start_bot(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> BotState:
    """Start automated trading across allocated coins."""
    await portfolio.start()
    return await portfolio.get_state()


@router.post("/stop", response_model=BotState)
async def stop_bot(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> BotState:
    """Emergency stop: cancel all open orders and halt trading."""
    await portfolio.stop()
    return await portfolio.get_state()


@router.get("/allocations", response_model=list[AssetAllocation])
async def get_allocations(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> list[AssetAllocation]:
    """Retrieve current asset allocations and budget limits."""
    return portfolio.allocations


@router.post("/allocations", response_model=list[AssetAllocation])
async def update_allocations(
    payload: AllocationUpdateRequest,
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> list[AssetAllocation]:
    """Update manual budget allocation or strategy mode."""
    if payload.mode is not None:
        portfolio.set_mode(payload.mode)

    if payload.symbol is not None:
        await portfolio.set_manual_allocation(
            symbol=payload.symbol,
            amount_usd=payload.manual_amount_usd,
            percentage=payload.manual_percentage,
        )
    return portfolio.allocations


@router.get("/evaluations", response_model=CoinRankingResult)
async def get_coin_evaluations(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> CoinRankingResult:
    """Retrieve latest algorithmic/LLM coin ranking results."""
    if portfolio.latest_ranking is None:
        await portfolio.rebalance_and_evaluate(force=True)
    if portfolio.latest_ranking is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Evaluation could not be completed",
        )
    return portfolio.latest_ranking


@router.post("/evaluate", response_model=CoinRankingResult)
async def trigger_re_evaluation(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> CoinRankingResult:
    """Trigger immediate on-demand market re-evaluation."""
    await portfolio.rebalance_and_evaluate(force=True)
    if portfolio.latest_ranking is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Evaluation could not be completed",
        )
    return portfolio.latest_ranking


@router.get("/audit", response_model=list[AuditLogEntry])
async def get_audit_logs(
    storage: Annotated[StorageService, Depends(get_storage)],
    limit: int = 50,
) -> list[AuditLogEntry]:
    """Retrieve recent structured audit log records."""
    return storage.load_audit_logs(limit)


@router.get("/analytics", response_model=PortfolioAnalytics)
async def get_portfolio_analytics(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> PortfolioAnalytics:
    """Retrieve consolidated portfolio charts and investment analytics."""
    return await portfolio.get_analytics_summary()


@router.get("/trades", response_model=list[TradeRecord])
async def get_trades(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
    symbol: str | None = None,
) -> list[TradeRecord]:
    """Retrieve completed trade rounds and profit history."""
    return portfolio.get_trade_history(symbol=symbol)


@router.post("/reset-history", response_model=BotState)
async def reset_history(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> BotState:
    """Clear past equity snapshots and reset baseline to current equity."""
    return await portfolio.reset_history()


@router.post("/test-mode", response_model=BotState)
async def start_test_mode(
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
) -> BotState:
    """Initialize AI Test & Benchmark mode with random budget and LLM."""
    return await portfolio.start_test_mode()
