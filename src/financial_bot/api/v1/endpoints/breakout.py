"""REST API endpoints for the Altcoin Breakout Scanner & Execution Engine."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from financial_bot.dependencies import (
    get_breakout_manager,
    get_catalyst_analyzer,
)
from financial_bot.domain.breakout import (
    BreakoutExecutionEvent,
    BreakoutPosition,
    BreakoutScanSummary,
    BreakoutSignal,
    BreakoutStatusResponse,
    CatalystAssessment,
)
from financial_bot.services.breakout_manager import BreakoutTradeManager
from financial_bot.services.catalyst_analyzer import CatalystAnalyzerService

router = APIRouter(prefix="/breakout", tags=["Altcoin Breakout Scanner"])


class BreakoutScanRequest(BaseModel):
    """Parameters for an on-demand Bybit altcoin breakout scan."""

    limit: int | None = Field(default=None, ge=1, le=50)
    min_probability: Decimal | None = Field(
        default=None, ge=Decimal("0.0"), le=Decimal("1.0")
    )
    auto_execute: bool = Field(
        default=False,
        description="Execute paper/testnet entries for actionable signals",
    )


class BreakoutTickRequest(BaseModel):
    """Optional price overrides to evaluate trailing stops and TP tiers."""

    price_overrides: dict[str, Decimal] | None = None


@router.get("/status", response_model=BreakoutStatusResponse)
async def get_breakout_status(
    manager: Annotated[BreakoutTradeManager, Depends(get_breakout_manager)],
) -> BreakoutStatusResponse:
    """Retrieve breakout engine status, risk circuit breakers, and trades."""
    return manager.get_status()


@router.post("/scan", response_model=BreakoutScanSummary)
async def trigger_breakout_scan(
    manager: Annotated[BreakoutTradeManager, Depends(get_breakout_manager)],
    payload: BreakoutScanRequest | None = None,
) -> BreakoutScanSummary:
    """Scan Bybit USDT pairs, compute P(breakout), and optionally trade."""
    req = payload or BreakoutScanRequest()
    return await manager.scan_and_score(
        limit=req.limit,
        min_probability=req.min_probability,
        auto_execute=req.auto_execute,
    )


@router.get("/signals", response_model=list[BreakoutSignal])
async def get_breakout_signals(
    manager: Annotated[BreakoutTradeManager, Depends(get_breakout_manager)],
    actionable_only: bool = False,
    limit: int = 25,
) -> list[BreakoutSignal]:
    """Retrieve the latest scored breakout signals."""
    signals = manager.latest_signals
    if actionable_only:
        signals = [s for s in signals if s.is_actionable]
    return signals[: max(1, limit)]


@router.get("/positions", response_model=list[BreakoutPosition])
async def get_breakout_positions(
    manager: Annotated[BreakoutTradeManager, Depends(get_breakout_manager)],
    include_closed: bool = True,
) -> list[BreakoutPosition]:
    """Retrieve active and optionally recently closed breakout positions."""
    positions = list(manager.positions.values())
    if include_closed:
        positions.extend(manager.closed_positions[:25])
    return positions


@router.post("/tick", response_model=list[BreakoutExecutionEvent])
async def tick_breakout_positions(
    manager: Annotated[BreakoutTradeManager, Depends(get_breakout_manager)],
    payload: BreakoutTickRequest | None = None,
) -> list[BreakoutExecutionEvent]:
    """Evaluate active breakout positions for TP tiers and trailing stops."""
    overrides = payload.price_overrides if payload is not None else None
    return await manager.tick_positions(price_overrides=overrides)


@router.get(
    "/catalyst/{symbol:path}",
    response_model=CatalystAssessment,
)
async def inspect_symbol_catalyst(
    symbol: str,
    analyzer: Annotated[
        CatalystAnalyzerService, Depends(get_catalyst_analyzer)
    ],
    refresh: bool = False,
) -> CatalystAssessment:
    """Run on-demand Stage-2 social, news, announcement & TVL analysis."""
    return await analyzer.evaluate_symbol(symbol=symbol, force=refresh)


@router.post(
    "/positions/{symbol:path}/close",
    response_model=BreakoutExecutionEvent,
)
async def close_breakout_position(
    symbol: str,
    manager: Annotated[BreakoutTradeManager, Depends(get_breakout_manager)],
) -> BreakoutExecutionEvent:
    """Manually close an open breakout position at current market price."""
    event = await manager.close_position_manually(symbol=symbol)
    if event is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No open breakout position found for {symbol}",
        )
    return event
