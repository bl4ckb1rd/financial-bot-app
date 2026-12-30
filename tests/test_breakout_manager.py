"""Unit tests for BreakoutTradeManager execution, exits, and risk guards."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from financial_bot.config import Settings
from financial_bot.domain.breakout import (
    BreakoutPositionStatus,
    BreakoutSignal,
    CatalystAssessment,
    CatalystVerdict,
    FeatureBreakdown,
    SymbolMarketData,
    TakeProfitTier,
    TradingMode,
    UniverseCandidate,
)
from financial_bot.domain.models import (
    RiskLevel,
    SentimentClassification,
    SentimentResult,
    Ticker,
)
from financial_bot.services.breakout_manager import (
    BreakoutTradeManager,
    resolve_trading_mode,
)
from financial_bot.services.breakout_scorer import BreakoutProbabilityEngine
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.market_scanner import BybitMarketScanner
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService


def _make_signal(
    symbol: str = "SOL/USDT",
    entry: Decimal = Decimal("100.00"),
    stop: Decimal = Decimal("96.50"),
    probability: Decimal = Decimal("0.8200"),
    atr: Decimal = Decimal("1.75"),
    actionable: bool = True,
) -> BreakoutSignal:
    """Create a deterministic BreakoutSignal fixture."""
    return BreakoutSignal(
        timestamp=datetime.now(UTC).isoformat(),
        symbol=symbol,
        probability=probability,
        raw_score=Decimal("0.7800"),
        feature_breakdown=FeatureBreakdown(
            squeeze_score=Decimal("0.85"),
            atr_contraction=Decimal("0.80"),
            breakout_proximity=Decimal("0.82"),
            rvol_score=Decimal("0.85"),
            cvd_divergence=Decimal("0.78"),
            orderbook_imbalance=Decimal("0.70"),
            oi_surge_score=Decimal("0.80"),
            funding_squeeze_score=Decimal("0.75"),
            rvol_15m=Decimal("3.20"),
            rvol_1h=Decimal("2.80"),
            atr_1h=atr,
            has_derivatives=True,
        ),
        suggested_entry=entry,
        stop_loss=stop,
        take_profit_tiers=[
            TakeProfitTier(
                tier=1,
                target_pct=Decimal("8.0"),
                target_price=(entry * Decimal("1.08")).quantize(
                    Decimal("0.01")
                ),
                sell_fraction=Decimal("0.35"),
            ),
            TakeProfitTier(
                tier=2,
                target_pct=Decimal("15.0"),
                target_price=(entry * Decimal("1.15")).quantize(
                    Decimal("0.01")
                ),
                sell_fraction=Decimal("0.35"),
            ),
            TakeProfitTier(
                tier=3,
                target_pct=Decimal("25.0"),
                target_price=(entry * Decimal("1.25")).quantize(
                    Decimal("0.01")
                ),
                sell_fraction=Decimal("0.30"),
            ),
        ],
        atr_1h=atr,
        spread_bps=Decimal("4.00"),
        expected_slippage_bps=Decimal("2.50"),
        turnover_24h_usd=Decimal("80000000.00"),
        is_actionable=actionable,
    )


def _make_manager(
    test_settings: Settings, tmp_path: Path
) -> BreakoutTradeManager:
    """Build a paper-mode BreakoutTradeManager backed by temp SQLite."""
    cfg = test_settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "breakout.db"),
            "AUDIT_LOG_PATH": str(tmp_path / "breakout_audit.jsonl"),
            "DRY_RUN": True,
            "TRADING_MODE": "paper",
            "BREAKOUT_CAPITAL_ALLOCATION_USD": Decimal("300.00"),
            "BREAKOUT_MAX_SINGLE_POSITION_USD": Decimal("100.00"),
            "BREAKOUT_RISK_PER_TRADE_PCT": Decimal("0.05"),
            "BREAKOUT_MAX_CONCURRENT_POSITIONS": 2,
            "BREAKOUT_MAX_DAILY_DRAWDOWN_PCT": Decimal("0.05"),
            "BREAKOUT_COOLDOWN_MINUTES": 120,
        }
    )
    storage = StorageService(settings=cfg)
    exchange = ExchangeService(settings=cfg)
    exchange.reset_paper_wallet(Decimal("300.00"), quote_currency="USDT")
    scanner = BybitMarketScanner(settings=cfg)
    scorer = BreakoutProbabilityEngine(settings=cfg)
    sentiment = SentimentService(settings=cfg, storage=storage)
    return BreakoutTradeManager(
        settings=cfg,
        exchange=exchange,
        scanner=scanner,
        scorer=scorer,
        sentiment_service=sentiment,
        storage=storage,
    )


def test_resolve_trading_mode_guardrails(test_settings: Settings) -> None:
    """Verify DRY_RUN always forces PAPER even if TRADING_MODE='live'."""
    live_blocked = test_settings.model_copy(
        update={"DRY_RUN": True, "TRADING_MODE": "live"}
    )
    assert resolve_trading_mode(live_blocked) == TradingMode.PAPER

    testnet_cfg = test_settings.model_copy(
        update={
            "DRY_RUN": False,
            "TRADING_MODE": "testnet",
            "SANDBOX_MODE": True,
        }
    )
    assert resolve_trading_mode(testnet_cfg) == TradingMode.TESTNET

    live_explicit = test_settings.model_copy(
        update={
            "DRY_RUN": False,
            "TRADING_MODE": "live",
            "SANDBOX_MODE": False,
        }
    )
    assert resolve_trading_mode(live_explicit) == TradingMode.LIVE

    paper_fallback = test_settings.model_copy(
        update={
            "DRY_RUN": False,
            "TRADING_MODE": "paper",
            "SANDBOX_MODE": False,
        }
    )
    assert resolve_trading_mode(paper_fallback) == TradingMode.PAPER


def test_confidence_scaled_position_sizing(
    test_settings: Settings, tmp_path: Path
) -> None:
    """Verify higher probability increases size within risk & notional caps."""
    mgr = _make_manager(test_settings, tmp_path)
    low_sig = _make_signal(probability=Decimal("0.7200"))
    high_sig = _make_signal(probability=Decimal("0.9600"))

    qty_low = mgr.calculate_position_size(
        signal=low_sig,
        available_quote_usd=Decimal("300.00"),
        step_size=Decimal("0.001"),
        tick_size=Decimal("0.01"),
        min_notional=Decimal("5.00"),
    )
    qty_high = mgr.calculate_position_size(
        signal=high_sig,
        available_quote_usd=Decimal("300.00"),
        step_size=Decimal("0.001"),
        tick_size=Decimal("0.01"),
        min_notional=Decimal("5.00"),
    )
    assert qty_low > Decimal("0")
    assert qty_high >= qty_low

    # Insufficient quote balance returns 0
    assert mgr.calculate_position_size(
        signal=low_sig,
        available_quote_usd=Decimal("2.00"),
        step_size=Decimal("0.001"),
        tick_size=Decimal("0.01"),
        min_notional=Decimal("5.00"),
    ) == Decimal("0")


@pytest.mark.asyncio
async def test_tiered_take_profit_and_trailing_stop_lifecycle(
    test_settings: Settings, tmp_path: Path
) -> None:
    """Verify entry -> TP1 (+8% + breakeven) -> TP2 (+15%) -> TP3 (+25%)."""
    mgr = _make_manager(test_settings, tmp_path)
    sig = _make_signal(
        symbol="SOL/USDT",
        entry=Decimal("100.00"),
        stop=Decimal("96.50"),
        atr=Decimal("1.75"),
    )
    cand = UniverseCandidate(
        symbol="SOL/USDT",
        exchange_symbol="SOLUSDT",
        base_coin="SOL",
        last_price=Decimal("100.00"),
        bid_price=Decimal("99.98"),
        ask_price=Decimal("100.00"),
        spread_bps=Decimal("2.00"),
        turnover_24h_usd=Decimal("90000000.00"),
        price_change_24h_pct=Decimal("4.00"),
        step_size=Decimal("0.001"),
        tick_size=Decimal("0.01"),
        min_notional=Decimal("5.00"),
        has_linear_contract=True,
    )

    entry_ev = await mgr.enter_position(sig, candidate=cand)
    assert entry_ev is not None
    assert entry_ev.action == "BUY_ENTRY"
    assert "SOL/USDT" in mgr.positions

    pos = mgr.positions["SOL/USDT"]
    assert pos.status == BreakoutPositionStatus.OPEN
    assert pos.trailing_stop_loss == Decimal("96.50")

    # 1. Price moves to +4% (> 1.5*ATR) -> ATR trailing stop ratchets upward
    ev0 = await mgr.evaluate_position_on_price("SOL/USDT", Decimal("104.00"))
    assert ev0 == []
    assert pos.highest_price == Decimal("104.00")
    assert pos.trailing_stop_loss > Decimal("96.50")

    # 2. Price hits TP1 (+8%) -> sells 35% and ratchets stop >= breakeven
    ev1 = await mgr.evaluate_position_on_price("SOL/USDT", Decimal("108.50"))
    assert len(ev1) == 1
    assert ev1[0].reason == "tp_tier_1"
    assert ev1[0].pnl_usd > Decimal("0")
    assert pos.status == BreakoutPositionStatus.PARTIAL
    assert pos.take_profit_tiers[0].filled is True
    assert pos.trailing_stop_loss >= Decimal("100.30")

    # 3. Price hits TP2 (+15% = 115.00) -> sells next 35%
    ev2 = await mgr.evaluate_position_on_price("SOL/USDT", Decimal("115.50"))
    assert len(ev2) == 1
    assert ev2[0].reason == "tp_tier_2"
    assert pos.take_profit_tiers[1].filled is True

    # 4. Price hits TP3 (+25% = 125.00) -> closes remaining runner
    ev3 = await mgr.evaluate_position_on_price("SOL/USDT", Decimal("125.50"))
    assert len(ev3) == 1
    assert ev3[0].reason == "tp_tier_3"
    assert "SOL/USDT" not in mgr.positions
    assert len(mgr.closed_positions) == 1
    closed = mgr.closed_positions[0]
    assert closed.status == BreakoutPositionStatus.CLOSED
    assert closed.realized_pnl_usd > Decimal("0")

    # Persistence restore check: new manager reloads closed position
    mgr2 = BreakoutTradeManager(
        settings=mgr.settings,
        exchange=mgr.exchange,
        scanner=mgr.scanner,
        scorer=mgr.scorer,
        sentiment_service=mgr.sentiment_service,
        storage=mgr.storage,
    )
    assert len(mgr2.closed_positions) == 1
    assert mgr2.closed_positions[0].id == closed.id


@pytest.mark.asyncio
async def test_failed_breakout_stop_loss_and_circuit_breakers(
    test_settings: Settings, tmp_path: Path
) -> None:
    """Verify hard stop-out, cooldown, max concurrent, drawdown, & macro."""
    mgr = _make_manager(test_settings, tmp_path)

    # Non-actionable signal skipped
    non_act = _make_signal(symbol="NO/USDT", actionable=False)
    assert await mgr.enter_position(non_act) is None

    # Open position 1 & stop it out -> triggers cooldown
    sig1 = _make_signal(
        symbol="AVAX/USDT", entry=Decimal("50.00"), stop=Decimal("48.00")
    )
    ev1 = await mgr.enter_position(sig1)
    assert ev1 is not None

    # Duplicate symbol blocked
    ok, reason = await mgr.can_open_position("AVAX/USDT")
    assert ok is False
    assert reason == "position_already_open"

    # Trigger hard stop-loss
    stop_evs = await mgr.evaluate_position_on_price(
        "AVAX/USDT", Decimal("47.50")
    )
    assert len(stop_evs) == 1
    assert stop_evs[0].reason == "stop_loss"
    assert stop_evs[0].pnl_usd < Decimal("0")

    # Symbol is now in cooldown
    ok_cd, reason_cd = await mgr.can_open_position("AVAX/USDT")
    assert ok_cd is False
    assert reason_cd == "symbol_in_cooldown"

    # Cooldown expires in the future
    future = datetime.now(UTC) + timedelta(minutes=180)
    ok_after, _ = await mgr.can_open_position("AVAX/USDT", now=future)
    assert ok_after is True

    # Max concurrent positions circuit breaker (cap=2)
    assert (
        await mgr.enter_position(_make_signal(symbol="NEAR/USDT")) is not None
    )
    assert (
        await mgr.enter_position(_make_signal(symbol="SUI/USDT")) is not None
    )
    ok_max, reason_max = await mgr.can_open_position("ARB/USDT")
    assert ok_max is False
    assert reason_max == "max_concurrent_positions_reached"

    # Manual close via tick / close_position_manually
    manual_ev = await mgr.close_position_manually(
        "NEAR/USDT", exit_price=Decimal("102.00")
    )
    assert manual_ev is not None
    assert manual_ev.reason == "manual_close"
    assert await mgr.close_position_manually("MISSING/USDT") is None

    # Daily drawdown circuit breaker
    mgr._daily_realized_pnl_usd = Decimal("-20.00")
    ok_dd, reason_dd = await mgr.can_open_position("ARB/USDT")
    assert ok_dd is False
    assert reason_dd == "daily_drawdown_circuit_breaker"

    # Midnight rollover resets daily PnL
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    risk_tomorrow = mgr.get_risk_state(now=tomorrow)
    assert risk_tomorrow.drawdown_halted is False
    assert risk_tomorrow.daily_realized_pnl_usd == Decimal("0.00")

    # Macro BEARISH + HIGH risk blocks entry
    mgr.sentiment_service.get_latest_sentiment = AsyncMock(  # type: ignore[method-assign]
        return_value=SentimentResult(
            sentiment=SentimentClassification.BEARISH,
            risk_level=RiskLevel.HIGH,
            score=Decimal("-0.90"),
            reasoning="Macro crash",
        )
    )
    ok_sent, reason_sent = await mgr.can_open_position("ARB/USDT")
    assert ok_sent is False
    assert reason_sent == "macro_sentiment_high_risk_bearish"


@pytest.mark.asyncio
async def test_tick_positions_and_scan_and_score(
    test_settings: Settings, tmp_path: Path
) -> None:
    """Verify tick_positions with ticker fetch and scan_and_score."""
    mgr = _make_manager(test_settings, tmp_path)
    sig = _make_signal(
        symbol="SOL/USDT", entry=Decimal("100.00"), stop=Decimal("96.00")
    )
    await mgr.enter_position(sig)

    # Tick with live ticker fetch triggering trailing stop exit
    mgr.positions["SOL/USDT"].trailing_stop_loss = Decimal("101.00")
    mgr.exchange.fetch_ticker = AsyncMock(  # type: ignore[method-assign]
        return_value=Ticker(
            symbol="SOL/USDT",
            bid=Decimal("100.4"),
            ask=Decimal("100.6"),
            last=Decimal("100.50"),
            timestamp=1700000000,
        )
    )
    evs = await mgr.tick_positions()
    assert len(evs) == 1
    assert evs[0].reason == "trailing_stop"

    # scan_and_score with mocked scanner & scorer
    mgr.scanner.scan_market = AsyncMock(return_value=(1, []))  # type: ignore[method-assign]
    mgr.scorer.score_batch = lambda _md, probability_threshold=None: [  # type: ignore[method-assign]
        _make_signal(symbol="LINK/USDT", probability=Decimal("0.8500")),
        _make_signal(symbol="SKIP/USDT", actionable=False),
    ]
    summary = await mgr.scan_and_score(auto_execute=True)
    assert summary.universe_size == 1
    assert summary.scored_count == 2
    assert summary.actionable_count == 1
    assert len(summary.executed_entries) == 1
    assert summary.executed_entries[0].symbol == "LINK/USDT"

    status = mgr.get_status()
    assert status.last_signals_count == 2
    assert len(status.open_positions) == 1

    # Storage filtering & empty signals save
    assert mgr.storage is not None
    open_stored = mgr.storage.load_breakout_positions(status="open")
    assert len(open_stored) == 1
    mgr.storage.save_breakout_signals([])

    # Restore open position + signals into fresh manager
    restored = BreakoutTradeManager(
        settings=mgr.settings,
        exchange=mgr.exchange,
        scanner=mgr.scanner,
        scorer=mgr.scorer,
        sentiment_service=mgr.sentiment_service,
        storage=mgr.storage,
    )
    assert "LINK/USDT" in restored.positions
    assert restored.last_scan_timestamp is not None

    # Error in tick_positions for a symbol is caught cleanly
    mgr.exchange.fetch_ticker = AsyncMock(side_effect=RuntimeError("net err"))  # type: ignore[method-assign]
    assert await mgr.tick_positions() == []

    # Entry skipped when free balance is insufficient
    mgr.exchange.reset_paper_wallet(Decimal("1.00"), quote_currency="USDT")
    assert await mgr.enter_position(_make_signal(symbol="POOR/USDT")) is None

    # Evaluate missing or zero price returns []
    assert (
        await mgr.evaluate_position_on_price("NOPE/USDT", Decimal("10")) == []
    )
    assert (
        await mgr.evaluate_position_on_price("LINK/USDT", Decimal("0")) == []
    )


@pytest.mark.asyncio
async def test_stage2_catalyst_funnel_boost_veto_and_bear_regime_guard(
    test_settings: Settings, tmp_path: Path
) -> None:
    """Verify Stage-2 boosts near-threshold setups and vetoes traps."""
    mgr = _make_manager(test_settings, tmp_path)
    mgr.settings = mgr.settings.model_copy(
        update={
            "BREAKOUT_PROBABILITY_THRESHOLD": Decimal("0.65"),
            "BREAKOUT_STAGE1_MIN_PROBABILITY": Decimal("0.55"),
            "BREAKOUT_CATALYST_ENABLED": True,
            "BREAKOUT_REQUIRE_CATALYST_IN_BEAR": True,
            "GRID_MA_REGIME_ENABLED": True,
        }
    )

    # Simulate BTC daily closes in 0% bear regime (declining from 300 -> 96)
    bear_closes = [Decimal(str(300 - i)) for i in range(205)]
    mgr.exchange.fetch_daily_closes = AsyncMock(return_value=bear_closes)  # type: ignore[method-assign]
    mgr.scanner.scan_market = AsyncMock(return_value=(4, []))  # type: ignore[method-assign]

    sig_boost = _make_signal(
        symbol="AAVE/USDT",
        probability=Decimal("0.5800"),
        actionable=False,
    )
    sig_boost.rejection_reasons = ["probability_below_threshold(0.5800<0.65)"]

    sig_veto = _make_signal(
        symbol="HACK/USDT",
        probability=Decimal("0.7800"),
        actionable=True,
    )

    sig_neutral_low = _make_signal(
        symbol="QUIET/USDT",
        probability=Decimal("0.6800"),
        actionable=True,
    )

    sig_neutral_high = _make_signal(
        symbol="STRONG/USDT",
        probability=Decimal("0.7500"),
        actionable=True,
    )

    sig_neutral_neg = _make_signal(
        symbol="NEGNEUT/USDT",
        probability=Decimal("0.7600"),
        actionable=True,
    )

    sig_wick_rejected = _make_signal(
        symbol="WICK/USDT",
        probability=Decimal("0.6200"),
        actionable=False,
    )
    sig_wick_rejected.rejection_reasons = [
        "probability_below_threshold(0.6200<0.65)",
        "trigger_ibs_below_threshold(0.3000<0.75)",
    ]

    mgr.scorer.score_batch = lambda _md, probability_threshold=None: [  # type: ignore[method-assign]
        sig_veto,
        sig_neutral_neg,
        sig_neutral_high,
        sig_neutral_low,
        sig_wick_rejected,
        sig_boost,
    ]

    assessments = {
        "AAVE/USDT": CatalystAssessment(
            symbol="AAVE/USDT",
            verdict=CatalystVerdict.BOOST,
            catalyst_score=Decimal("0.85"),
            probability_adjustment=Decimal("0.1000"),
            reasoning="V4 mainnet + TVL inflow",
        ),
        "HACK/USDT": CatalystAssessment(
            symbol="HACK/USDT",
            verdict=CatalystVerdict.VETO,
            catalyst_score=Decimal("-0.95"),
            probability_adjustment=Decimal("-0.5000"),
            reasoning="Bridge exploit reported",
        ),
        "QUIET/USDT": CatalystAssessment(
            symbol="QUIET/USDT",
            verdict=CatalystVerdict.NEUTRAL,
            catalyst_score=Decimal("0.00"),
            probability_adjustment=Decimal("0.0000"),
            reasoning="No off-chart catalyst",
        ),
        "STRONG/USDT": CatalystAssessment(
            symbol="STRONG/USDT",
            verdict=CatalystVerdict.NEUTRAL,
            catalyst_score=Decimal("0.00"),
            probability_adjustment=Decimal("0.0000"),
            reasoning="Clean chart, no negative news",
        ),
        "NEGNEUT/USDT": CatalystAssessment(
            symbol="NEGNEUT/USDT",
            verdict=CatalystVerdict.NEUTRAL,
            catalyst_score=Decimal("-0.23"),
            probability_adjustment=Decimal("-0.0092"),
            reasoning="Mildly negative rubric headlines",
        ),
    }

    mock_catalyst = AsyncMock()
    mock_catalyst.evaluate_symbol.side_effect = (
        lambda sym, math_probability=Decimal("0.60"): assessments[sym]
    )
    mgr.catalyst_analyzer = mock_catalyst

    summary = await mgr.scan_and_score(auto_execute=True)

    # WICK/USDT must NOT call Stage-2 because it failed trigger_ibs gate
    called_syms = [
        c.args[0] for c in mock_catalyst.evaluate_symbol.await_args_list
    ]
    assert "WICK/USDT" not in called_syms
    assert set(called_syms) == {
        "AAVE/USDT",
        "HACK/USDT",
        "QUIET/USDT",
        "STRONG/USDT",
        "NEGNEUT/USDT",
    }

    # Both AAVE/USDT (BOOST, 1.0x size) and STRONG/USDT (NEUTRAL >= 0.72,
    # score >= 0.00, 0.50x size) execute; NEGNEUT (score -0.23 < 0) blocks!
    assert summary.actionable_count == 2
    assert len(summary.executed_entries) == 2
    exec_by_sym = {e.symbol: e for e in summary.executed_entries}
    assert set(exec_by_sym) == {"AAVE/USDT", "STRONG/USDT"}
    assert exec_by_sym["STRONG/USDT"].amount < exec_by_sym["AAVE/USDT"].amount

    by_sym = {s.symbol: s for s in summary.signals}
    assert by_sym["NEGNEUT/USDT"].is_actionable is False
    assert (
        "bear_regime_requires_catalyst"
        in by_sym["NEGNEUT/USDT"].rejection_reasons
    )
    assert by_sym["AAVE/USDT"].math_probability == Decimal("0.5800")
    assert by_sym["AAVE/USDT"].probability == Decimal("0.6800")
    assert by_sym["AAVE/USDT"].size_multiplier == Decimal("1.00")
    assert by_sym["AAVE/USDT"].is_actionable is True

    assert by_sym["STRONG/USDT"].probability == Decimal("0.7500")
    assert by_sym["STRONG/USDT"].size_multiplier == Decimal("0.50")
    assert by_sym["STRONG/USDT"].is_actionable is True

    assert by_sym["HACK/USDT"].is_actionable is False
    assert any(
        r.startswith("catalyst_veto")
        for r in by_sym["HACK/USDT"].rejection_reasons
    )

    assert by_sym["QUIET/USDT"].is_actionable is False
    assert (
        "bear_regime_requires_catalyst"
        in by_sym["QUIET/USDT"].rejection_reasons
    )

    # Cached bear regime branch + empty shortlist branch
    assert await mgr._is_btc_bear_regime() is True
    assert await mgr._apply_stage2_catalyst_funnel(
        [sig_wick_rejected], Decimal("0.65")
    ) == [sig_wick_rejected]

    # Bear regime disabled / empty / error fallback branches
    mgr._bear_regime_cache_ts = 0.0
    mgr.exchange.fetch_daily_closes = AsyncMock(return_value=[])  # type: ignore[method-assign]
    assert await mgr._is_btc_bear_regime() is False
    mgr._bear_regime_cache_ts = 0.0
    mgr.exchange.fetch_daily_closes = AsyncMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("ccxt timeout")
    )
    assert await mgr._is_btc_bear_regime() is False
    mgr.settings = mgr.settings.model_copy(
        update={"GRID_MA_REGIME_ENABLED": False}
    )
    assert await mgr._is_btc_bear_regime() is False

    # Cover duplicate entry rejection + scan auto_execute=False
    assert await mgr.enter_position(_make_signal(symbol="AAVE/USDT")) is None
    sample_md = SymbolMarketData(
        candidate=UniverseCandidate(
            symbol="AAVE/USDT",
            exchange_symbol="AAVEUSDT",
            base_coin="AAVE",
            quote_coin="USDT",
            last_price=Decimal("100.00"),
            bid_price=Decimal("99.95"),
            ask_price=Decimal("100.05"),
            spread_bps=Decimal("10.0"),
            turnover_24h_usd=Decimal("15000000"),
            price_change_24h_pct=Decimal("4.2"),
            step_size=Decimal("0.01"),
            tick_size=Decimal("0.01"),
            min_notional=Decimal("5.0"),
        )
    )
    mgr.scanner.scan_market = AsyncMock(return_value=(1, [sample_md]))  # type: ignore[method-assign]
    no_exec = await mgr.scan_and_score(auto_execute=False)
    assert no_exec.executed_entries == []
