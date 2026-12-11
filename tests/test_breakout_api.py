"""API integration and worker tests for the Altcoin Breakout endpoints."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from financial_bot import dependencies
from financial_bot.config import Settings
from financial_bot.dependencies import setup_dependencies
from financial_bot.domain.breakout import (
    BreakoutSignal,
    CatalystAssessment,
    CatalystVerdict,
    FeatureBreakdown,
    TakeProfitTier,
)
from financial_bot.main import _breakout_worker, app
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


def _sample_signal(
    symbol: str = "SOL/USDT", actionable: bool = True
) -> BreakoutSignal:
    """Build an actionable BreakoutSignal for API tests."""
    return BreakoutSignal(
        timestamp=datetime.now(UTC).isoformat(),
        symbol=symbol,
        probability=Decimal("0.8400") if actionable else Decimal("0.4200"),
        raw_score=Decimal("0.7900") if actionable else Decimal("0.4000"),
        feature_breakdown=FeatureBreakdown(
            squeeze_score=Decimal("0.85"),
            atr_contraction=Decimal("0.78"),
            breakout_proximity=Decimal("0.80"),
            rvol_score=Decimal("0.85"),
            cvd_divergence=Decimal("0.75"),
            orderbook_imbalance=Decimal("0.70"),
            oi_surge_score=Decimal("0.80"),
            funding_squeeze_score=Decimal("0.75"),
            rvol_15m=Decimal("3.10"),
            rvol_1h=Decimal("2.60"),
            atr_1h=Decimal("2.00"),
            has_derivatives=True,
        ),
        suggested_entry=Decimal("100.00"),
        stop_loss=Decimal("96.00"),
        take_profit_tiers=[
            TakeProfitTier(
                tier=1,
                target_pct=Decimal("8.0"),
                target_price=Decimal("108.00"),
                sell_fraction=Decimal("0.35"),
            ),
            TakeProfitTier(
                tier=2,
                target_pct=Decimal("15.0"),
                target_price=Decimal("115.00"),
                sell_fraction=Decimal("0.35"),
            ),
            TakeProfitTier(
                tier=3,
                target_pct=Decimal("25.0"),
                target_price=Decimal("125.00"),
                sell_fraction=Decimal("0.30"),
            ),
        ],
        atr_1h=Decimal("2.00"),
        spread_bps=Decimal("4.00"),
        expected_slippage_bps=Decimal("3.00"),
        turnover_24h_usd=Decimal("90000000.00"),
        is_actionable=actionable,
    )


@pytest.fixture
def api_client() -> httpx.AsyncClient:
    """Provide AsyncClient bound to the FastAPI ASGI app."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


@pytest.fixture(autouse=True)
def setup_breakout_test_app(test_settings: Settings, tmp_path: Path) -> None:
    """Wire mocked services for breakout API integration tests."""
    mock_ccxt = AsyncMock()
    mock_ccxt.fetch_ticker.return_value = {
        "symbol": "SOL/USDT",
        "last": 100.0,
        "bid": 99.95,
        "ask": 100.05,
        "timestamp": 1700000000000,
    }
    cfg = test_settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "brk_api.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "brk_api_audit.jsonl"),
            "DRY_RUN": True,
            "TRADING_MODE": "paper",
            "BREAKOUT_CAPITAL_ALLOCATION_USD": Decimal("300.00"),
            "BREAKOUT_MAX_SINGLE_POSITION_USD": Decimal("100.00"),
            "BREAKOUT_RISK_PER_TRADE_PCT": Decimal("0.05"),
        }
    )
    storage = StorageService(settings=cfg)
    exchange = ExchangeService(settings=cfg, client=mock_ccxt)
    exchange.reset_paper_wallet(Decimal("300.00"), quote_currency="USDT")
    sentiment = SentimentService(settings=cfg, storage=storage)
    strategy = GridStrategyService(
        settings=cfg,
        exchange=exchange,
        sentiment_service=sentiment,
        storage=storage,
    )
    evaluator = AssetEvaluatorService(
        settings=cfg, exchange=exchange, sentiment_service=sentiment
    )
    portfolio = PortfolioManagerService(
        settings=cfg,
        exchange=exchange,
        sentiment_service=sentiment,
        evaluator=evaluator,
        storage=storage,
    )
    scanner = BybitMarketScanner(settings=cfg)
    scanner.scan_market = AsyncMock(return_value=(2, []))  # type: ignore[method-assign]
    scorer = BreakoutProbabilityEngine(settings=cfg)
    scorer.score_batch = lambda _md, probability_threshold=None: [  # type: ignore[method-assign]
        _sample_signal("SOL/USDT", actionable=True),
        _sample_signal("XRP/USDT", actionable=False),
    ]
    catalyst = CatalystAnalyzerService(settings=cfg)
    catalyst.evaluate_symbol = AsyncMock(  # type: ignore[method-assign]
        return_value=CatalystAssessment(
            symbol="SOL/USDT",
            verdict=CatalystVerdict.BOOST,
            catalyst_score=Decimal("0.75"),
            probability_adjustment=Decimal("0.0900"),
            is_trending_coingecko=True,
            trending_rank=2,
            reasoning="Firedancer mainnet milestone + DeFi TVL growth",
        )
    )
    breakout_mgr = BreakoutTradeManager(
        settings=cfg,
        exchange=exchange,
        scanner=scanner,
        scorer=scorer,
        sentiment_service=sentiment,
        storage=storage,
        catalyst_analyzer=catalyst,
    )
    setup_dependencies(
        settings=cfg,
        exchange_service=exchange,
        sentiment_service=sentiment,
        strategy_service=strategy,
        storage_service=storage,
        evaluator_service=evaluator,
        portfolio_service=portfolio,
        market_scanner=scanner,
        breakout_scorer=scorer,
        breakout_manager=breakout_mgr,
        catalyst_analyzer=catalyst,
    )


@pytest.mark.asyncio
async def test_breakout_api_end_to_end_flow(
    api_client: httpx.AsyncClient,
) -> None:
    """Verify status -> scan+execute -> signals -> tick TP -> close flow."""
    status_resp = await api_client.get("/api/v1/breakout/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["risk_state"]["trading_mode"] == "paper"

    # Trigger scan with auto_execute=True
    scan_resp = await api_client.post(
        "/api/v1/breakout/scan",
        json={"limit": 10, "auto_execute": True},
    )
    assert scan_resp.status_code == 200
    scan_data = scan_resp.json()
    assert scan_data["actionable_count"] == 1
    assert len(scan_data["executed_entries"]) == 1
    assert scan_data["executed_entries"][0]["symbol"] == "SOL/USDT"

    # Signals endpoint (all vs actionable_only)
    all_sigs = await api_client.get("/api/v1/breakout/signals")
    assert len(all_sigs.json()) == 2
    act_sigs = await api_client.get(
        "/api/v1/breakout/signals?actionable_only=true"
    )
    assert len(act_sigs.json()) == 1

    # Positions endpoint shows open SOL/USDT
    pos_resp = await api_client.get("/api/v1/breakout/positions")
    assert pos_resp.status_code == 200
    assert len(pos_resp.json()) == 1
    assert pos_resp.json()[0]["symbol"] == "SOL/USDT"

    # Simulate tick to TP1 (+8.5%)
    tick_resp = await api_client.post(
        "/api/v1/breakout/tick",
        json={"price_overrides": {"SOL/USDT": "108.50"}},
    )
    assert tick_resp.status_code == 200
    events = tick_resp.json()
    assert len(events) == 1
    assert events[0]["reason"] == "tp_tier_1"

    # Manual close remaining position
    close_resp = await api_client.post(
        "/api/v1/breakout/positions/SOL/USDT/close"
    )
    assert close_resp.status_code == 200
    assert close_resp.json()["reason"] == "manual_close"

    # Closing already-closed symbol returns 404
    missing_resp = await api_client.post(
        "/api/v1/breakout/positions/SOL/USDT/close"
    )
    assert missing_resp.status_code == 404

    # On-demand Stage-2 catalyst inspection endpoint
    cat_resp = await api_client.get(
        "/api/v1/breakout/catalyst/SOL/USDT?refresh=true"
    )
    assert cat_resp.status_code == 200
    assert cat_resp.json()["verdict"] == "boost"
    assert cat_resp.json()["is_trending_coingecko"] is True


@pytest.mark.asyncio
async def test_breakout_worker_and_dependency_lazy_init() -> None:
    """Verify background worker error tolerance and lazy dependency getters."""
    mock_mgr = AsyncMock()
    mock_mgr.positions = {"SOL/USDT": object()}
    mock_mgr.tick_positions.side_effect = [None, RuntimeError("transient")]
    mock_mgr.scan_and_score.return_value = None

    task = asyncio.create_task(
        _breakout_worker(
            mock_mgr, scan_interval=0, poll_interval=0, enabled=True
        )
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert mock_mgr.tick_positions.await_count >= 2
    assert mock_mgr.scan_and_score.await_count >= 1

    # Lazy dependency initialization
    dependencies._market_scanner = None
    dependencies._breakout_scorer = None
    dependencies._catalyst_analyzer = None
    dependencies._breakout_manager = None
    assert dependencies.get_market_scanner() is not None
    assert dependencies.get_breakout_scorer() is not None
    assert dependencies.get_catalyst_analyzer() is not None
    assert dependencies.get_breakout_manager() is not None
