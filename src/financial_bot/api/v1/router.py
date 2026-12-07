"""Aggregation of v1 headless REST API endpoints."""

from fastapi import APIRouter

from financial_bot.api.v1.endpoints.balances import router as balances_router
from financial_bot.api.v1.endpoints.bot import router as bot_router
from financial_bot.api.v1.endpoints.breakout import router as breakout_router
from financial_bot.api.v1.endpoints.config import router as config_router
from financial_bot.api.v1.endpoints.orders import router as orders_router
from financial_bot.api.v1.endpoints.sentiment import router as sentiment_router
from financial_bot.api.v1.endpoints.tickers import router as tickers_router
from financial_bot.api.v1.endpoints.tokens import router as tokens_router

api_v1_router = APIRouter(prefix="/api/v1")

api_v1_router.include_router(tickers_router)
api_v1_router.include_router(balances_router)
api_v1_router.include_router(orders_router)
api_v1_router.include_router(sentiment_router)
api_v1_router.include_router(bot_router)
api_v1_router.include_router(breakout_router)
api_v1_router.include_router(config_router)
api_v1_router.include_router(tokens_router)
