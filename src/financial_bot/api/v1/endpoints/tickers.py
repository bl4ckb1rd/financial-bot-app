import asyncio
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from financial_bot.dependencies import get_exchange, get_portfolio
from financial_bot.domain.models import MarketTickerSummary, Ticker
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.portfolio import PortfolioManagerService

router = APIRouter(tags=["Market Data"])


@router.get("/ticker", response_model=Ticker)
async def get_ticker(
    exchange: Annotated[ExchangeService, Depends(get_exchange)],
    symbol: str | None = None,
) -> Ticker:
    """Fetch current market ticker for symbol or default pair."""
    return await exchange.fetch_ticker(symbol)


@router.get("/tickers", response_model=list[MarketTickerSummary])
async def get_multi_tickers(
    exchange: Annotated[ExchangeService, Depends(get_exchange)],
    portfolio: Annotated[PortfolioManagerService, Depends(get_portfolio)],
    symbols: Annotated[list[str] | None, Query()] = None,
) -> list[MarketTickerSummary]:
    """Fetch aggregated 24h market tickers for all monitored pairs."""
    target_symbols = symbols or list(portfolio.dynamic_config.custom_symbols)

    async def _fetch_sym(sym: str) -> MarketTickerSummary | None:
        try:
            ticker, stats = await asyncio.gather(
                exchange.fetch_ticker(sym),
                exchange.fetch_market_stats(sym),
            )
            return MarketTickerSummary(
                symbol=sym,
                bid=ticker.bid,
                ask=ticker.ask,
                last=ticker.last,
                price_change_24h_pct=stats.get(
                    "price_change_24h_pct", Decimal("0.0")
                ),
                volume_24h_usd=stats.get("volume_24h_usd", Decimal("0.0")),
                volatility_24h_pct=stats.get(
                    "volatility_24h_pct", Decimal("0.0")
                ),
            )
        except Exception:
            return None

    tasks = [_fetch_sym(s) for s in target_symbols]
    summaries = await asyncio.gather(*tasks)
    return [s for s in summaries if s is not None]
