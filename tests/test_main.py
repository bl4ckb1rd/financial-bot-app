"""Unit tests for FastAPI application lifecycle and background workers."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI

from financial_bot.main import (
    _sentiment_worker,
    _trading_engine_worker,
    create_app,
    lifespan,
)


@pytest.mark.asyncio
async def test_trading_engine_worker_execution() -> None:
    """Verify background trading worker executes tick and handles errors."""
    mock_strategy = AsyncMock()
    mock_strategy.tick.side_effect = [None, RuntimeError("Transient error")]

    # Run worker briefly in background task
    task = asyncio.create_task(_trading_engine_worker(mock_strategy, 0))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert mock_strategy.tick.await_count >= 2


@pytest.mark.asyncio
async def test_sentiment_worker_execution() -> None:
    """Verify background sentiment worker handles errors."""
    mock_sentiment = AsyncMock()
    mock_sentiment.evaluate_sentiment.side_effect = [
        None,
        RuntimeError("API error"),
    ]

    task = asyncio.create_task(_sentiment_worker(mock_sentiment, 0))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert mock_sentiment.evaluate_sentiment.await_count >= 2


@pytest.mark.asyncio
async def test_app_lifespan() -> None:
    """Verify lifespan startup, dependency initialization, and shutdown."""
    app = FastAPI()
    with (
        patch(
            "financial_bot.main._trading_engine_worker",
            new_callable=AsyncMock,
        ),
        patch("financial_bot.main._sentiment_worker", new_callable=AsyncMock),
    ):
        async with lifespan(app):
            pass  # Startup completed


def test_create_app() -> None:
    """Verify app creation and router inclusion."""
    test_app = create_app()
    assert test_app.title == "Antigravity Quant Trading Bot"
    assert len(test_app.routes) > 5


@pytest.mark.asyncio
async def test_app_lifespan_autoresumes_if_previously_running() -> None:
    """Verify lifespan auto-starts portfolio if is_running was True."""
    app = FastAPI()
    with (
        patch(
            "financial_bot.main._trading_engine_worker",
            new_callable=AsyncMock,
        ),
        patch("financial_bot.main._sentiment_worker", new_callable=AsyncMock),
        patch(
            "financial_bot.services.portfolio.PortfolioManagerService.start",
            new_callable=AsyncMock,
        ) as mock_start,
        patch(
            "financial_bot.services.portfolio.PortfolioManagerService.pause_for_shutdown",
            new_callable=AsyncMock,
        ) as mock_pause,
        patch(
            "financial_bot.services.storage.StorageService.load_state",
            return_value=MagicMock(is_running=True),
        ),
    ):
        async with lifespan(app):
            mock_start.assert_awaited_once()

        mock_pause.assert_awaited_once()
