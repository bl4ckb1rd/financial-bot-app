"""Unit and integration tests for FastAPI REST API endpoints and HTMX views."""

from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from financial_bot import dependencies
from financial_bot.config import Settings, get_settings
from financial_bot.dependencies import setup_dependencies
from financial_bot.domain.models import (
    Order,
    OrderSide,
    OrderStatus,
    OrderType,
)
from financial_bot.main import app
from financial_bot.services.evaluator import AssetEvaluatorService
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.portfolio import PortfolioManagerService
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService
from financial_bot.services.strategy import GridStrategyService


@pytest.fixture
def client() -> httpx.AsyncClient:
    """Provide AsyncClient for API integration tests."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


@pytest.fixture(autouse=True)
def setup_test_app(test_settings: Settings, tmp_path: Path) -> None:
    """Configure mocked application dependencies before tests."""
    mock_ccxt = AsyncMock()
    mock_ccxt.fetch_ticker.return_value = {
        "symbol": "LTC/USDT",
        "last": 70.0,
        "bid": 69.9,
        "ask": 70.1,
        "timestamp": 1700000000000,
    }
    cfg = test_settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "api_test.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "api_audit.jsonl"),
        }
    )
    storage = StorageService(settings=cfg)
    exchange = ExchangeService(settings=cfg, client=mock_ccxt)
    sentiment = SentimentService(settings=cfg)
    strategy = GridStrategyService(
        settings=cfg,
        exchange=exchange,
        sentiment_service=sentiment,
        storage=storage,
    )
    evaluator = AssetEvaluatorService(
        settings=cfg,
        exchange=exchange,
        sentiment_service=sentiment,
    )
    portfolio = PortfolioManagerService(
        settings=cfg,
        exchange=exchange,
        sentiment_service=sentiment,
        evaluator=evaluator,
        storage=storage,
    )
    setup_dependencies(
        settings=cfg,
        exchange_service=exchange,
        sentiment_service=sentiment,
        strategy_service=strategy,
        storage_service=storage,
        evaluator_service=evaluator,
        portfolio_service=portfolio,
    )


@pytest.mark.asyncio
async def test_api_ticker(client: httpx.AsyncClient) -> None:
    """Verify /api/v1/ticker endpoint."""
    resp = await client.get("/api/v1/ticker")
    assert resp.status_code == 200
    data = resp.json()
    assert data["symbol"] == "LTC/USDT"
    assert Decimal(data["last"]) == Decimal("70.0")


@pytest.mark.asyncio
async def test_api_balances(client: httpx.AsyncClient) -> None:
    """Verify /api/v1/balances endpoint."""
    resp = await client.get("/api/v1/balances")
    assert resp.status_code == 200
    data = resp.json()
    assert "USDT" in data
    assert "LTC" in data


@pytest.mark.asyncio
async def test_api_order_lifecycle(client: httpx.AsyncClient) -> None:
    """Verify order creation, listing, and cancellation via API."""
    resp = await client.get("/api/v1/orders")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)

    create_payload = {
        "symbol": "LTC/USDT",
        "side": "buy",
        "order_type": "limit",
        "price": "65.00",
        "amount": "0.100",
    }
    create_resp = await client.post("/api/v1/orders", json=create_payload)
    assert create_resp.status_code == 201
    order_data = create_resp.json()
    assert order_data["id"].startswith("paper-")
    assert order_data["side"] == "buy"

    # Track in strategy active_orders
    strategy = dependencies.get_strategy()
    strategy.active_orders[order_data["id"]] = Order(
        id=order_data["id"],
        symbol=order_data["symbol"],
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=Decimal(order_data["price"]),
        amount=Decimal(order_data["amount"]),
        status=OrderStatus.OPEN,
    )

    cancel_resp = await client.delete(f"/api/v1/orders/{order_data['id']}")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "canceled"
    assert order_data["id"] not in strategy.active_orders

    fail_cancel = await client.delete("/api/v1/orders/invalid-id")
    assert fail_cancel.status_code == 404


@pytest.mark.asyncio
async def test_api_order_create_exchange_error(
    client: httpx.AsyncClient,
) -> None:
    """Verify 400 error when exchange order placement throws."""
    exchange = dependencies.get_exchange()
    with patch.object(
        exchange,
        "create_order",
        side_effect=RuntimeError("Exchange unavailable"),
    ):
        payload = {
            "symbol": "LTC/USDT",
            "side": "buy",
            "order_type": "limit",
            "price": "65.00",
            "amount": "0.100",
        }
        resp = await client.post("/api/v1/orders", json=payload)
        assert resp.status_code == 400
        assert "Exchange unavailable" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_api_order_sizing_validation_failure(
    client: httpx.AsyncClient,
) -> None:
    """Verify 422 error when order does not meet minimum notional."""
    invalid_payload = {
        "symbol": "LTC/USDT",
        "side": "buy",
        "order_type": "limit",
        "price": "70.00",
        "amount": "0.010",
    }
    resp = await client.post("/api/v1/orders", json=invalid_payload)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_api_sentiment(client: httpx.AsyncClient) -> None:
    """Verify /api/v1/sentiment retrieval and refresh."""
    resp = await client.get("/api/v1/sentiment")
    assert resp.status_code == 200
    assert "sentiment" in resp.json()

    refresh_resp = await client.post("/api/v1/sentiment/refresh")
    assert refresh_resp.status_code == 200
    assert "risk_level" in refresh_resp.json()


@pytest.mark.asyncio
async def test_api_bot_controls(client: httpx.AsyncClient) -> None:
    """Verify /api/v1/bot status, start, and stop endpoints."""
    status_resp = await client.get("/api/v1/bot/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["is_running"] is False

    start_resp = await client.post("/api/v1/bot/start")
    assert start_resp.status_code == 200
    assert start_resp.json()["is_running"] is True

    stop_resp = await client.post("/api/v1/bot/stop")
    assert stop_resp.status_code == 200
    assert stop_resp.json()["is_running"] is False


@pytest.mark.asyncio
async def test_frontend_spa_serving(client: httpx.AsyncClient) -> None:
    """Verify root serves the Vue SPA or API fallback."""
    from financial_bot.main import create_app

    root_resp = await client.get("/")
    assert root_resp.status_code == 200
    assert (
        "<!DOCTYPE html>" in root_resp.text or "Antigravity" in root_resp.text
    )

    with patch("financial_bot.main.Path.is_dir", return_value=False):
        test_app = create_app()
        test_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=test_app),
            base_url="http://testserver",
        )
        fallback_resp = await test_client.get("/")
        assert fallback_resp.status_code == 200
        assert fallback_resp.json()["docs"] == "/docs"
        await test_client.aclose()


def test_dependency_providers_uninitialized() -> None:
    """Verify fallback initialization when singletons are uninitialized."""
    dependencies._settings = None
    dependencies._exchange_service = None
    dependencies._sentiment_service = None
    dependencies._storage_service = None
    dependencies._strategy_service = None
    dependencies._evaluator_service = None
    dependencies._portfolio_service = None

    s = dependencies.get_app_settings()
    assert s is not None
    e = dependencies.get_exchange()
    assert e is not None
    sent = dependencies.get_sentiment()
    assert sent is not None
    store = dependencies.get_storage()
    assert store is not None
    strat = dependencies.get_strategy()
    assert strat is not None
    ev = dependencies.get_evaluator()
    assert ev is not None
    port = dependencies.get_portfolio()
    assert port is not None


@pytest.mark.asyncio
async def test_api_bot_audit_endpoint(
    client: httpx.AsyncClient,
) -> None:
    """Verify retrieval of structured audit logs via API."""
    resp = await client.get("/api/v1/bot/audit?limit=10")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)


@pytest.mark.asyncio
async def test_api_bot_allocations_and_evaluations(
    client: httpx.AsyncClient,
) -> None:
    """Verify allocations and evaluations REST endpoints."""
    # Test GET allocations
    get_allocs = await client.get("/api/v1/bot/allocations")
    assert get_allocs.status_code == 200
    assert isinstance(get_allocs.json(), list)

    # Test POST allocations
    post_payload = {
        "symbol": "BTC/USDT",
        "manual_amount_usd": "50.00",
        "mode": "manual",
    }
    update_resp = await client.post(
        "/api/v1/bot/allocations", json=post_payload
    )
    assert update_resp.status_code == 200
    data = update_resp.json()
    btc = next((a for a in data if a["symbol"] == "BTC/USDT"), None)
    assert btc is not None
    assert btc["manual_amount"] == "50.00"

    # Test evaluations
    eval_resp = await client.get("/api/v1/bot/evaluations")
    assert eval_resp.status_code == 200
    eval_data = eval_resp.json()
    assert "rankings" in eval_data
    assert "mode" in eval_data

    # Test on-demand evaluate trigger
    trigger_resp = await client.post("/api/v1/bot/evaluate")
    assert trigger_resp.status_code == 200
    assert "rankings" in trigger_resp.json()


@pytest.mark.asyncio
async def test_api_multi_tickers_endpoint(
    client: httpx.AsyncClient,
) -> None:
    """Verify GET /api/v1/tickers batch endpoint with and without symbols."""
    resp = await client.get("/api/v1/tickers")
    assert resp.status_code == 200
    tickers = resp.json()
    assert isinstance(tickers, list)

    query_resp = await client.get("/api/v1/tickers?symbols=LTC/USDT")
    assert query_resp.status_code == 200
    single_list = query_resp.json()
    assert len(single_list) == 1
    assert single_list[0]["symbol"] == "LTC/USDT"
    assert "volatility_24h_pct" in single_list[0]


@pytest.mark.asyncio
async def test_api_portfolio_analytics(client: httpx.AsyncClient) -> None:
    """Verify GET /api/v1/bot/analytics endpoint returns chart data."""
    resp = await client.get("/api/v1/bot/analytics")
    assert resp.status_code == 200
    data = resp.json()
    assert "total_equity_usd" in data
    assert "allocation_labels" in data
    assert "allocation_values" in data
    assert "equity_timestamps" in data
    assert "equity_values" in data


@pytest.mark.asyncio
async def test_api_analytics_metrics(client: httpx.AsyncClient) -> None:
    """Verify GET /api/v1/bot/analytics includes grid ladders and metrics."""
    resp = await client.get("/api/v1/bot/analytics")
    assert resp.status_code == 200
    data = resp.json()
    assert "grid_ladders" in data
    assert "unallocated_usdt" in data
    assert isinstance(data["grid_ladders"], list)


def test_config_helper() -> None:
    """Verify get_settings returns Settings instance."""
    cfg = get_settings()
    assert cfg.SYMBOL == "LTC/USDT"


@pytest.mark.asyncio
async def test_api_get_and_put_config(client: httpx.AsyncClient) -> None:
    """Verify GET and PUT /api/v1/config endpoints."""
    get_resp = await client.get("/api/v1/config")
    assert get_resp.status_code == 200
    cfg_data = get_resp.json()
    assert "custom_symbols" in cfg_data

    # Update config via PUT
    put_payload = {
        "max_capital_usd": "180.00",
        "use_real_balance": False,
        "auto_discover_balance_assets": True,
        "custom_symbols": ["BTC/USDT", "ETH/USDT"],
        "max_active_coins": 3,
        "min_coin_allocation_usd": "30.00",
        "grid_num_levels": 6,
        "dynamic_grid_spread_pct": "0.03",
        "allocation_mode": "autonomous",
        "poll_interval_seconds": 10,
    }
    put_resp = await client.put("/api/v1/config", json=put_payload)
    assert put_resp.status_code == 200
    updated = put_resp.json()
    assert updated["max_capital_usd"] == "180.00"
    assert updated["max_active_coins"] == 3
    assert updated["grid_num_levels"] == 6
    assert updated["allocation_mode"] == "autonomous"


@pytest.mark.asyncio
async def test_api_config_validation_and_errors(
    client: httpx.AsyncClient,
) -> None:
    """Verify validation errors when updating dynamic config."""
    bad_payload = {
        "allocation_mode": "invalid_mode_name",
        "poll_interval_seconds": 5,
    }
    resp = await client.put("/api/v1/config", json=bad_payload)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_health_endpoint(
    client: httpx.AsyncClient,
) -> None:
    """Verify dedicated /health endpoint returns 200 OK."""
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_api_bot_trades_and_reset_history(
    client: httpx.AsyncClient,
) -> None:
    """Verify /api/v1/bot/trades and /api/v1/bot/reset-history endpoints."""
    # Test trades endpoint
    trades_resp = await client.get("/api/v1/bot/trades")
    assert trades_resp.status_code == 200
    assert isinstance(trades_resp.json(), list)

    # Test reset-history endpoint
    reset_resp = await client.post("/api/v1/bot/reset-history")
    assert reset_resp.status_code == 200
    state = reset_resp.json()
    assert "starting_capital_usd" in state
    assert "net_profit_usd" in state
    assert "roi_pct" in state
    assert "unrealized_pnl" in state


@pytest.mark.asyncio
async def test_api_bot_test_mode(
    client: httpx.AsyncClient,
) -> None:
    """Verify POST /api/v1/bot/test-mode endpoint."""
    resp = await client.post("/api/v1/bot/test-mode")
    assert resp.status_code == 200
    state = resp.json()
    assert (
        Decimal("100.00")
        <= Decimal(state["total_equity_usd"])
        <= Decimal("500.00")
    )
    assert (
        Decimal("100.00")
        <= Decimal(state["starting_capital_usd"])
        <= Decimal("500.00")
    )
    # Balanced grid startup executes a seed market buy paying ~0.1% taker fee
    drift = abs(
        Decimal(state["starting_capital_usd"])
        - Decimal(state["total_equity_usd"])
    )
    assert drift <= Decimal(state["starting_capital_usd"]) * Decimal("0.002")
    assert state["is_running"] is True
