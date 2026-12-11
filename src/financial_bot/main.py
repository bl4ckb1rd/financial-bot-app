"""FastAPI application factory, lifespan management, and background workers."""

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from financial_bot.api.v1.router import api_v1_router
from financial_bot.config import Settings, get_settings
from financial_bot.dependencies import (
    setup_dependencies,
)
from financial_bot.services.breakout_manager import BreakoutTradeManager
from financial_bot.services.breakout_scorer import BreakoutProbabilityEngine
from financial_bot.services.catalyst_analyzer import CatalystAnalyzerService
from financial_bot.services.evaluator import AssetEvaluatorService
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.market_scanner import BybitMarketScanner
from financial_bot.services.portfolio import PortfolioManagerService
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService
from financial_bot.services.strategy import GridStrategyService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("financial_bot")


class EndpointFilter(logging.Filter):
    """Filter out probe endpoints from uvicorn access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.getMessage().find("/health") == -1


logging.getLogger("uvicorn.access").addFilter(EndpointFilter())


async def _trading_engine_worker(
    portfolio: PortfolioManagerService, interval: int
) -> None:
    """Background worker executing trading engine ticks periodically."""
    while True:
        try:
            await portfolio.tick()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Error in trading engine tick loop: %s", exc)
        await asyncio.sleep(interval)


async def _sentiment_worker(
    sentiment_svc: SentimentService, interval: int
) -> None:
    """Background worker periodically updating macro news sentiment."""
    while True:
        try:
            await sentiment_svc.evaluate_sentiment()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Error in sentiment analysis worker loop: %s", exc)
        await asyncio.sleep(interval)


async def _breakout_worker(
    manager: BreakoutTradeManager,
    scan_interval: int,
    poll_interval: int,
    enabled: bool,
) -> None:
    """Background worker ticking breakout exits and running periodic scans."""
    elapsed = scan_interval
    while True:
        try:
            if manager.positions:
                await manager.tick_positions()
            if enabled and elapsed >= scan_interval:
                await manager.scan_and_score(auto_execute=True)
                elapsed = 0
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Error in breakout worker loop: %s", exc)
        await asyncio.sleep(poll_interval)
        elapsed += poll_interval


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application startup, background tasks, and graceful shutdown."""
    settings = get_settings()
    exchange_svc = ExchangeService(settings=settings)
    storage_svc = StorageService(settings=settings)
    sentiment_svc = SentimentService(settings=settings, storage=storage_svc)
    evaluator_svc = AssetEvaluatorService(
        settings=settings,
        exchange=exchange_svc,
        sentiment_service=sentiment_svc,
        storage=storage_svc,
    )
    strategy_svc = GridStrategyService(
        settings=settings,
        exchange=exchange_svc,
        sentiment_service=sentiment_svc,
        storage=storage_svc,
    )
    portfolio_svc = PortfolioManagerService(
        settings=settings,
        exchange=exchange_svc,
        sentiment_service=sentiment_svc,
        evaluator=evaluator_svc,
        storage=storage_svc,
    )
    scanner_svc = BybitMarketScanner(settings=settings)
    scorer_svc = BreakoutProbabilityEngine(settings=settings)
    catalyst_svc = CatalystAnalyzerService(
        settings=settings,
        storage=storage_svc,
    )
    breakout_mgr = BreakoutTradeManager(
        settings=settings,
        exchange=exchange_svc,
        scanner=scanner_svc,
        scorer=scorer_svc,
        sentiment_service=sentiment_svc,
        storage=storage_svc,
        catalyst_analyzer=catalyst_svc,
    )
    setup_dependencies(
        settings=settings,
        exchange_service=exchange_svc,
        sentiment_service=sentiment_svc,
        strategy_service=strategy_svc,
        storage_service=storage_svc,
        evaluator_service=evaluator_svc,
        portfolio_service=portfolio_svc,
        market_scanner=scanner_svc,
        breakout_scorer=scorer_svc,
        breakout_manager=breakout_mgr,
        catalyst_analyzer=catalyst_svc,
    )

    logger.info(
        "Trading Bot initialized. Mode=%s, Dry-run=%s, Capital=$%s",
        breakout_mgr.trading_mode.value,
        settings.DRY_RUN,
        settings.STARTING_BALANCE_USD,
    )

    if portfolio_svc.is_running:
        logger.info(
            "Detected prior running state. Auto-resuming trading engine..."
        )
        try:
            await portfolio_svc.start()
        except Exception as exc:
            logger.error("Failed to auto-resume trading on startup: %s", exc)

    tick_task = asyncio.create_task(
        _trading_engine_worker(portfolio_svc, settings.POLL_INTERVAL_SECONDS)
    )
    sentiment_task = asyncio.create_task(
        _sentiment_worker(sentiment_svc, settings.SENTIMENT_INTERVAL_SECONDS)
    )
    breakout_task = asyncio.create_task(
        _breakout_worker(
            breakout_mgr,
            settings.BREAKOUT_SCAN_INTERVAL_SECONDS,
            settings.POLL_INTERVAL_SECONDS,
            settings.BREAKOUT_SCANNER_ENABLED,
        )
    )

    try:
        yield
    finally:
        logger.info("Initiating graceful shutdown...")
        tick_task.cancel()
        sentiment_task.cancel()
        breakout_task.cancel()
        await asyncio.gather(
            tick_task, sentiment_task, breakout_task, return_exceptions=True
        )
        await portfolio_svc.pause_for_shutdown()
        await catalyst_svc.close()
        await scanner_svc.close()
        await exchange_svc.close()
        logger.info("Trading bot shutdown completed.")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure FastAPI application instance."""
    app = FastAPI(
        title="Antigravity Quant Trading Bot",
        description="Automated spot multi-crypto trading bot",
        version="0.3.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_v1_router)

    @app.get("/health", include_in_schema=False)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    frontend_dist = Path("frontend/dist")
    if frontend_dist.is_dir():
        app.mount(
            "/",
            StaticFiles(directory=str(frontend_dist), html=True),
            name="frontend",
        )
    else:

        @app.get("/", include_in_schema=False)
        async def root() -> dict[str, str]:
            return {
                "message": "Antigravity Quant API is online",
                "docs": "/docs",
            }

    return app


app = create_app()
