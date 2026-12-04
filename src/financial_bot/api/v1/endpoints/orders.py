"""Spot orders endpoints."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from financial_bot.config import Settings
from financial_bot.dependencies import (
    get_app_settings,
    get_exchange,
    get_strategy,
)
from financial_bot.domain.math import validate_order_sizing
from financial_bot.domain.models import Order, OrderSide, OrderType
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.strategy import GridStrategyService

router = APIRouter(prefix="/orders", tags=["Orders"])


class CreateOrderRequest(BaseModel):
    """Payload for placing a new spot order."""

    symbol: str = Field(default="LTC/USDT")
    side: OrderSide
    order_type: OrderType = Field(default=OrderType.LIMIT)
    price: Decimal
    amount: Decimal


@router.get("", response_model=list[Order])
async def list_orders(
    exchange: Annotated[ExchangeService, Depends(get_exchange)],
    symbol: str | None = None,
) -> list[Order]:
    """List open spot orders."""
    return await exchange.fetch_open_orders(symbol)


@router.post("", response_model=Order, status_code=status.HTTP_201_CREATED)
async def create_order(
    request: CreateOrderRequest,
    exchange: Annotated[ExchangeService, Depends(get_exchange)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Order:
    rules = exchange.get_symbol_rules(request.symbol)
    valid = validate_order_sizing(
        price=request.price,
        amount=request.amount,
        min_notional=rules["min_notional"],
        step_size=rules["step_size"],
        tick_size=rules["tick_size"],
    )
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Order sizing violates exchange minimum notional or precision"
            ),
        )

    try:
        return await exchange.create_order(
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            amount=request.amount,
            price=request.price,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.delete("/{order_id}", response_model=Order)
async def cancel_order(
    order_id: str,
    exchange: Annotated[ExchangeService, Depends(get_exchange)],
    strategy: Annotated[GridStrategyService, Depends(get_strategy)],
    symbol: str = "LTC/USDT",
) -> Order:
    """Cancel an active spot order."""
    try:
        order = await exchange.cancel_order(order_id, symbol)
        if order_id in strategy.active_orders:
            del strategy.active_orders[order_id]
        return order
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
