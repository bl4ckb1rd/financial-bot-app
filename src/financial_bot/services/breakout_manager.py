"""Automated breakout trade execution, tiered TPs, and ATR trailing stops."""

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from financial_bot.config import Settings
from financial_bot.domain.breakout import (
    BreakoutExecutionEvent,
    BreakoutPosition,
    BreakoutPositionStatus,
    BreakoutRiskState,
    BreakoutScanSummary,
    BreakoutSignal,
    BreakoutStatusResponse,
    CatalystVerdict,
    TradingMode,
    UniverseCandidate,
)
from financial_bot.domain.math import (
    calculate_ma_regime_exposure,
    calculate_pnl,
    quantize_down,
    quantize_price,
    validate_order_sizing,
)
from financial_bot.domain.models import (
    AuditLogEntry,
    Balance,
    OrderSide,
    OrderType,
    RiskLevel,
    SentimentClassification,
)
from financial_bot.services.breakout_scorer import BreakoutProbabilityEngine
from financial_bot.services.catalyst_analyzer import CatalystAnalyzerService
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.market_scanner import BybitMarketScanner
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService

logger = logging.getLogger(__name__)

DEC_ZERO = Decimal("0")
DEC_ONE = Decimal("1")


def resolve_trading_mode(settings: Settings) -> TradingMode:
    """Resolve effective execution mode with strict safety guardrails.

    Enforces PAPER mode whenever DRY_RUN is True so live mainnet orders can
    never fire unless both BOT_DRY_RUN=false and BOT_TRADING_MODE=live.
    """
    raw = (settings.TRADING_MODE or "paper").strip().lower()
    if settings.DRY_RUN:
        return TradingMode.PAPER
    if raw == TradingMode.LIVE.value:
        return TradingMode.LIVE
    if raw == TradingMode.TESTNET.value or settings.SANDBOX_MODE:
        return TradingMode.TESTNET
    return TradingMode.PAPER


class BreakoutTradeManager:
    """Manages breakout scanning, confidence sizing, exits, and risk guards."""

    def __init__(
        self,
        settings: Settings,
        exchange: ExchangeService,
        scanner: BybitMarketScanner,
        scorer: BreakoutProbabilityEngine,
        sentiment_service: SentimentService,
        storage: StorageService | None = None,
        catalyst_analyzer: CatalystAnalyzerService | None = None,
    ) -> None:
        self.settings = settings
        self.exchange = exchange
        self.scanner = scanner
        self.scorer = scorer
        self.sentiment_service = sentiment_service
        self.storage = storage
        self.catalyst_analyzer = catalyst_analyzer

        self.trading_mode: TradingMode = resolve_trading_mode(settings)
        self.positions: dict[str, BreakoutPosition] = {}
        self.closed_positions: list[BreakoutPosition] = []
        self.latest_signals: list[BreakoutSignal] = []
        self.last_scan_timestamp: str | None = None

        self._cooldowns: dict[str, datetime] = {}
        self._daily_pnl_date: str = datetime.now(UTC).date().isoformat()
        self._daily_realized_pnl_usd: Decimal = Decimal("0.00")
        self._bear_regime_cache_ts: float = 0.0
        self._bear_regime_cached: bool = False

        if self.storage is not None:
            self._restore_from_storage()

    def _restore_from_storage(self) -> None:
        """Reload open and recent closed breakout positions from SQLite."""
        if self.storage is None:
            return
        loaded = self.storage.load_breakout_positions()
        for pos in loaded:
            if pos.status == BreakoutPositionStatus.CLOSED:
                self.closed_positions.append(pos)
            else:
                self.positions[pos.symbol] = pos
        self.latest_signals = self.storage.load_breakout_signals(limit=50)
        if self.latest_signals:
            self.last_scan_timestamp = self.latest_signals[0].timestamp

    def _refresh_daily_window(self, now: datetime | None = None) -> None:
        """Reset daily realized PnL tracking at UTC midnight."""
        cur_date = (now or datetime.now(UTC)).date().isoformat()
        if cur_date != self._daily_pnl_date:
            self._daily_pnl_date = cur_date
            self._daily_realized_pnl_usd = Decimal("0.00")

    def _prune_cooldowns(self, now: datetime | None = None) -> None:
        """Remove expired per-symbol cooldown timestamps."""
        ref = now or datetime.now(UTC)
        expired = [
            sym for sym, until in self._cooldowns.items() if until <= ref
        ]
        for sym in expired:
            del self._cooldowns[sym]

    def get_risk_state(self, now: datetime | None = None) -> BreakoutRiskState:
        """Return snapshot of active breakout circuit breakers."""
        ref = now or datetime.now(UTC)
        self._refresh_daily_window(ref)
        self._prune_cooldowns(ref)

        capital = self.settings.BREAKOUT_CAPITAL_ALLOCATION_USD
        if capital > DEC_ZERO and self._daily_realized_pnl_usd < DEC_ZERO:
            dd_pct = (abs(self._daily_realized_pnl_usd) / capital).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )
        else:
            dd_pct = Decimal("0.0000")

        halted = dd_pct >= self.settings.BREAKOUT_MAX_DAILY_DRAWDOWN_PCT
        return BreakoutRiskState(
            trading_mode=self.trading_mode,
            dry_run=self.settings.DRY_RUN,
            active_positions_count=len(self.positions),
            max_concurrent_positions=(
                self.settings.BREAKOUT_MAX_CONCURRENT_POSITIONS
            ),
            daily_realized_pnl_usd=self._daily_realized_pnl_usd.quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            ),
            daily_drawdown_pct=dd_pct,
            max_daily_drawdown_pct=(
                self.settings.BREAKOUT_MAX_DAILY_DRAWDOWN_PCT
            ),
            drawdown_halted=halted,
            cooldowns_active={
                sym: until.isoformat()
                for sym, until in self._cooldowns.items()
            },
        )

    def get_status(self) -> BreakoutStatusResponse:
        """Return consolidated status for the breakout REST API."""
        return BreakoutStatusResponse(
            enabled=self.settings.BREAKOUT_SCANNER_ENABLED,
            risk_state=self.get_risk_state(),
            open_positions=list(self.positions.values()),
            recent_closed_positions=self.closed_positions[:25],
            last_scan_timestamp=self.last_scan_timestamp,
            last_signals_count=len(self.latest_signals),
        )

    def calculate_position_size(
        self,
        signal: BreakoutSignal,
        available_quote_usd: Decimal,
        step_size: Decimal,
        tick_size: Decimal,
        min_notional: Decimal,
    ) -> Decimal:
        """Compute confidence-scaled, risk-bounded, quantized base quantity."""
        entry = signal.suggested_entry
        if entry <= DEC_ZERO or available_quote_usd < min_notional:
            return DEC_ZERO

        threshold = self.settings.BREAKOUT_PROBABILITY_THRESHOLD
        denom = max(Decimal("0.05"), DEC_ONE - threshold)
        excess_prob = max(DEC_ZERO, signal.probability - threshold)
        conf_mult = DEC_ONE + Decimal("0.5") * min(
            DEC_ONE, excess_prob / denom
        )

        capital = self.settings.BREAKOUT_CAPITAL_ALLOCATION_USD
        max_slots = max(1, self.settings.BREAKOUT_MAX_CONCURRENT_POSITIONS)
        base_slot = capital / Decimal(str(max_slots))
        max_single = self.settings.BREAKOUT_MAX_SINGLE_POSITION_USD

        stop_dist_pct = max(
            Decimal("0.015"), (entry - signal.stop_loss) / entry
        )
        size_mult = max(DEC_ZERO, min(DEC_ONE, signal.size_multiplier))
        max_risk_usd = (
            capital * self.settings.BREAKOUT_RISK_PER_TRADE_PCT * size_mult
        )
        risk_capped_notional = max_risk_usd / stop_dist_pct

        target_notional = min(
            base_slot * conf_mult * size_mult,
            risk_capped_notional,
            max_single * size_mult,
            available_quote_usd,
        )
        if target_notional < min_notional:
            return DEC_ZERO

        qty = quantize_down(target_notional / entry, step_size)
        if not validate_order_sizing(
            price=entry,
            amount=qty,
            min_notional=min_notional,
            step_size=step_size,
            tick_size=tick_size,
        ):
            return DEC_ZERO
        return qty

    async def can_open_position(
        self,
        symbol: str,
        now: datetime | None = None,
    ) -> tuple[bool, str | None]:
        """Evaluate all hard risk circuit breakers before opening a trade."""
        risk = self.get_risk_state(now)
        if risk.drawdown_halted:
            return False, "daily_drawdown_circuit_breaker"
        if symbol in self.positions:
            return False, "position_already_open"
        if risk.active_positions_count >= risk.max_concurrent_positions:
            return False, "max_concurrent_positions_reached"
        if symbol in risk.cooldowns_active:
            return False, "symbol_in_cooldown"

        sentiment = await self.sentiment_service.get_latest_sentiment()
        if (
            sentiment.risk_level == RiskLevel.HIGH
            and sentiment.sentiment == SentimentClassification.BEARISH
        ):
            return False, "macro_sentiment_high_risk_bearish"
        return True, None

    async def enter_position(
        self,
        signal: BreakoutSignal,
        candidate: UniverseCandidate | None = None,
    ) -> BreakoutExecutionEvent | None:
        """Execute a confidence-sized breakout entry with full risk guards."""
        if not signal.is_actionable:
            return None

        allowed, reason = await self.can_open_position(signal.symbol)
        if not allowed:
            logger.info(
                "Skipping breakout entry for %s: %s", signal.symbol, reason
            )
            return None

        if candidate is not None:
            self.exchange.register_symbol_rules(
                symbol=candidate.symbol,
                step_size=candidate.step_size,
                tick_size=candidate.tick_size,
                min_notional=candidate.min_notional,
            )

        rules = self.exchange.get_symbol_rules(signal.symbol)
        step_size = rules["step_size"]
        tick_size = rules["tick_size"]
        min_notional = rules["min_notional"]

        balances = await self.exchange.fetch_balances()
        quote_ccy = self.settings.QUOTE_CURRENCY
        quote_bal = balances.get(quote_ccy, Balance(currency=quote_ccy))
        qty = self.calculate_position_size(
            signal=signal,
            available_quote_usd=quote_bal.free,
            step_size=step_size,
            tick_size=tick_size,
            min_notional=min_notional,
        )
        if qty <= DEC_ZERO:
            logger.info(
                "Skipping breakout entry for %s: insufficient size/balance "
                "(free %s=%s)",
                signal.symbol,
                quote_ccy,
                quote_bal.free,
            )
            return None

        order = await self.exchange.create_order(
            symbol=signal.symbol,
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            amount=qty,
            price=signal.suggested_entry,
        )

        filled_qty = qty
        entry_fee_usd = (
            signal.suggested_entry * qty * self.settings.FEE_RATE
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

        if self.settings.DRY_RUN:
            filled_orders = self.exchange.match_paper_orders(
                signal.suggested_entry, symbol=signal.symbol
            )
            for fo in filled_orders:
                if fo.id == order.id:
                    filled_qty = quantize_down(
                        max(DEC_ZERO, fo.filled - fo.fee), step_size
                    )
                    entry_fee_usd = (fo.fee * signal.suggested_entry).quantize(
                        Decimal("0.0001"), rounding=ROUND_HALF_UP
                    )
                    break

        if filled_qty <= DEC_ZERO:
            return None

        now_iso = datetime.now(UTC).isoformat()
        pos = BreakoutPosition(
            id=f"brk-{uuid.uuid4().hex[:8]}",
            symbol=signal.symbol,
            status=BreakoutPositionStatus.OPEN,
            trading_mode=self.trading_mode,
            entry_price=signal.suggested_entry,
            initial_amount=filled_qty,
            remaining_amount=filled_qty,
            entry_notional_usd=(signal.suggested_entry * filled_qty).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            ),
            probability=signal.probability,
            atr_at_entry=signal.atr_1h,
            initial_stop_loss=signal.stop_loss,
            trailing_stop_loss=signal.stop_loss,
            highest_price=signal.suggested_entry,
            take_profit_tiers=[
                t.model_copy() for t in signal.take_profit_tiers
            ],
            realized_pnl_usd=Decimal("0.00"),
            fees_paid_usd=entry_fee_usd,
            opened_at=now_iso,
            entry_order_id=order.id,
        )
        self.positions[signal.symbol] = pos

        if self.storage is not None:
            self.storage.save_breakout_position(pos)
            self.storage.record_audit(
                AuditLogEntry(
                    timestamp=now_iso,
                    action="BREAKOUT_ENTRY",
                    inputs={
                        "symbol": pos.symbol,
                        "mode": pos.trading_mode.value,
                        "entry_price": str(pos.entry_price),
                        "amount": str(pos.initial_amount),
                        "stop_loss": str(pos.initial_stop_loss),
                    },
                    metrics={
                        "probability": str(pos.probability),
                        "notional_usd": str(pos.entry_notional_usd),
                        "atr_1h": str(pos.atr_at_entry),
                    },
                    execution_status="SUCCESS",
                    order_id=order.id,
                )
            )

        return BreakoutExecutionEvent(
            timestamp=now_iso,
            symbol=pos.symbol,
            action="BUY_ENTRY",
            price=pos.entry_price,
            amount=pos.initial_amount,
            pnl_usd=Decimal("0.00"),
            reason=f"P_breakout={pos.probability}",
            order_id=order.id,
        )

    async def _execute_sell_slice(
        self,
        pos: BreakoutPosition,
        sell_amount: Decimal,
        exit_price: Decimal,
        reason: str,
        is_final_exit: bool,
    ) -> BreakoutExecutionEvent:
        """Dispatch spot SELL order for a TP tier, trailing stop, or close."""
        rules = self.exchange.get_symbol_rules(pos.symbol)
        q_price = quantize_price(exit_price, rules["tick_size"])
        q_amount = quantize_down(sell_amount, rules["step_size"])
        if q_amount <= DEC_ZERO:
            q_amount = pos.remaining_amount

        order = await self.exchange.create_order(
            symbol=pos.symbol,
            side=OrderSide.SELL,
            order_type=OrderType.MARKET,
            amount=q_amount,
            price=q_price,
        )
        if self.settings.DRY_RUN:
            self.exchange.match_paper_orders(q_price, symbol=pos.symbol)

        pnl, total_fee = calculate_pnl(
            buy_price=pos.entry_price,
            sell_price=q_price,
            amount=q_amount,
            fee_rate=self.settings.FEE_RATE,
        )
        now = datetime.now(UTC)
        now_iso = now.isoformat()
        self._refresh_daily_window(now)

        pos.remaining_amount = max(
            DEC_ZERO,
            quantize_down(pos.remaining_amount - q_amount, rules["step_size"]),
        )
        pos.realized_pnl_usd = (pos.realized_pnl_usd + pnl).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        pos.fees_paid_usd = (pos.fees_paid_usd + total_fee).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        self._daily_realized_pnl_usd += pnl

        if is_final_exit or pos.remaining_amount <= DEC_ZERO:
            pos.remaining_amount = DEC_ZERO
            pos.status = BreakoutPositionStatus.CLOSED
            pos.closed_at = now_iso
            pos.close_reason = reason
            self.positions.pop(pos.symbol, None)
            self.closed_positions.insert(0, pos)

            # Longer cooldown after stop-outs, shorter after profitable exits
            cd_mins = (
                self.settings.BREAKOUT_COOLDOWN_MINUTES
                if pos.realized_pnl_usd <= DEC_ZERO
                else min(60, self.settings.BREAKOUT_COOLDOWN_MINUTES)
            )
            self._cooldowns[pos.symbol] = now + timedelta(minutes=cd_mins)
        else:
            pos.status = BreakoutPositionStatus.PARTIAL

        if self.storage is not None:
            self.storage.save_breakout_position(pos)
            self.storage.record_trade(
                {
                    "timestamp": now_iso,
                    "symbol": pos.symbol,
                    "buy_price": str(pos.entry_price),
                    "sell_price": str(q_price),
                    "amount": str(q_amount),
                    "pnl": str(pnl),
                    "fee": str(total_fee),
                }
            )
            self.storage.record_audit(
                AuditLogEntry(
                    timestamp=now_iso,
                    action=f"BREAKOUT_{reason.upper()}",
                    inputs={
                        "symbol": pos.symbol,
                        "exit_price": str(q_price),
                        "amount": str(q_amount),
                    },
                    metrics={
                        "slice_pnl_usd": str(pnl),
                        "position_pnl_usd": str(pos.realized_pnl_usd),
                        "remaining": str(pos.remaining_amount),
                    },
                    execution_status="SUCCESS",
                    order_id=order.id,
                )
            )

        return BreakoutExecutionEvent(
            timestamp=now_iso,
            symbol=pos.symbol,
            action="SELL_EXIT",
            price=q_price,
            amount=q_amount,
            pnl_usd=pnl.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
            reason=reason,
            order_id=order.id,
        )

    async def evaluate_position_on_price(
        self,
        symbol: str,
        current_price: Decimal,
    ) -> list[BreakoutExecutionEvent]:
        """Update trailing stop and execute TP tiers or stop-loss on tick."""
        pos = self.positions.get(symbol)
        if pos is None or current_price <= DEC_ZERO:
            return []

        events: list[BreakoutExecutionEvent] = []
        rules = self.exchange.get_symbol_rules(symbol)
        step_size = rules["step_size"]
        tick_size = rules["tick_size"]
        min_notional = rules["min_notional"]

        if current_price > pos.highest_price:
            pos.highest_price = current_price

        # 1. Check Hard / Trailing Stop-Loss
        if current_price <= pos.trailing_stop_loss:
            reason = (
                "trailing_stop"
                if pos.trailing_stop_loss > pos.initial_stop_loss
                else "stop_loss"
            )
            ev = await self._execute_sell_slice(
                pos=pos,
                sell_amount=pos.remaining_amount,
                exit_price=current_price,
                reason=reason,
                is_final_exit=True,
            )
            events.append(ev)
            return events

        # 2. Check Tiered Take-Profits (+8%, +15%, +25%)
        now_iso = datetime.now(UTC).isoformat()
        for tier in pos.take_profit_tiers:
            if tier.filled or pos.status == BreakoutPositionStatus.CLOSED:
                continue
            if current_price >= tier.target_price:
                unfilled_after = (
                    sum(1 for t in pos.take_profit_tiers if not t.filled) - 1
                )
                desired_qty = quantize_down(
                    pos.initial_amount * tier.sell_fraction, step_size
                )
                rem_after = pos.remaining_amount - desired_qty
                close_all = (
                    unfilled_after == 0
                    or desired_qty >= pos.remaining_amount
                    or (rem_after * current_price) < min_notional
                )
                sell_qty = pos.remaining_amount if close_all else desired_qty
                if sell_qty * current_price < min_notional and not close_all:
                    continue

                tier.filled = True
                tier.filled_at = now_iso
                ev = await self._execute_sell_slice(
                    pos=pos,
                    sell_amount=sell_qty,
                    exit_price=current_price,
                    reason=f"tp_tier_{tier.tier}",
                    is_final_exit=close_all,
                )
                events.append(ev)

                # Ratchet stop to breakeven + fees after TP1
                if close_all:
                    break
                if tier.tier == 1:
                    be_stop = quantize_price(
                        pos.entry_price * Decimal("1.003"), tick_size
                    )
                    if be_stop > pos.trailing_stop_loss:
                        pos.trailing_stop_loss = be_stop

        # 3. Continuous ATR-based Trailing Stop Ratchet
        if pos.status != BreakoutPositionStatus.CLOSED:
            any_tp_filled = any(t.filled for t in pos.take_profit_tiers)
            atr = (
                pos.atr_at_entry
                if pos.atr_at_entry > DEC_ZERO
                else pos.entry_price * Decimal("0.02")
            )
            activation_price = pos.entry_price + Decimal("1.5") * atr
            if any_tp_filled or pos.highest_price >= activation_price:
                trail_mult = (
                    Decimal("1.5") if any_tp_filled else Decimal("2.0")
                )
                cand_stop = quantize_price(
                    pos.highest_price - trail_mult * atr, tick_size
                )
                if cand_stop > pos.trailing_stop_loss:
                    pos.trailing_stop_loss = cand_stop
            if self.storage is not None:
                self.storage.save_breakout_position(pos)

        return events

    async def tick_positions(
        self,
        price_overrides: dict[str, Decimal] | None = None,
    ) -> list[BreakoutExecutionEvent]:
        """Evaluate open breakout positions against live or override prices."""
        all_events: list[BreakoutExecutionEvent] = []
        overrides = price_overrides or {}

        for symbol in list(self.positions.keys()):
            try:
                if symbol in overrides:
                    price = overrides[symbol]
                else:
                    ticker = await self.exchange.fetch_ticker(symbol)
                    price = ticker.last
                evs = await self.evaluate_position_on_price(symbol, price)
                all_events.extend(evs)
            except Exception as exc:
                logger.error(
                    "Error updating breakout position %s: %s", symbol, exc
                )
        return all_events

    async def close_position_manually(
        self,
        symbol: str,
        exit_price: Decimal | None = None,
    ) -> BreakoutExecutionEvent | None:
        """Force-close an active breakout position at market/override price."""
        pos = self.positions.get(symbol)
        if pos is None:
            return None
        if exit_price is None:
            ticker = await self.exchange.fetch_ticker(symbol)
            price = ticker.last
        else:
            price = exit_price
        return await self._execute_sell_slice(
            pos=pos,
            sell_amount=pos.remaining_amount,
            exit_price=price,
            reason="manual_close",
            is_final_exit=True,
        )

    async def _is_btc_bear_regime(self) -> bool:
        """Return True when benchmark BTC daily 50/150/200 MA exposure = 0%."""
        if not self.settings.GRID_MA_REGIME_ENABLED or not hasattr(
            self.exchange, "fetch_daily_closes"
        ):
            return False
        now = time.time()
        if (
            self._bear_regime_cache_ts > 0.0
            and (now - self._bear_regime_cache_ts) < 900
        ):
            return self._bear_regime_cached
        try:
            closes = await self.exchange.fetch_daily_closes(
                self.settings.GRID_MA_REGIME_SYMBOL, limit=205
            )
            if isinstance(closes, list) and closes:
                exp = calculate_ma_regime_exposure(closes)
                self._bear_regime_cached = exp == Decimal("0.0000")
            else:
                self._bear_regime_cached = False
        except Exception as exc:
            logger.debug("BTC bear regime check skipped: %s", exc)
            self._bear_regime_cached = False
        self._bear_regime_cache_ts = now
        return self._bear_regime_cached

    async def _apply_stage2_catalyst_funnel(
        self,
        signals: list[BreakoutSignal],
        effective_threshold: Decimal,
    ) -> list[BreakoutSignal]:
        """Run Stage-2 social, news, announcement & TVL gate on candidates."""
        if (
            self.catalyst_analyzer is None
            or not self.settings.BREAKOUT_CATALYST_ENABLED
            or not signals
        ):
            return signals

        stage1_floor = min(
            effective_threshold, self.settings.BREAKOUT_STAGE1_MIN_PROBABILITY
        )
        shortlisted = [
            sig
            for sig in signals
            if sig.probability >= stage1_floor
            and all(
                r.startswith("probability_below_threshold")
                for r in sig.rejection_reasons
            )
        ]
        if not shortlisted:
            return signals

        bear_regime = await self._is_btc_bear_regime()
        for sig in shortlisted:
            orig_math = sig.probability
            assessment = await self.catalyst_analyzer.evaluate_symbol(
                sig.symbol, math_probability=orig_math
            )
            sig.math_probability = orig_math
            sig.catalyst = assessment

            adj_prob = (
                orig_math + assessment.probability_adjustment
            ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            new_prob = max(Decimal("0.0000"), min(Decimal("1.0000"), adj_prob))
            sig.probability = new_prob
            sig.size_multiplier = Decimal("1.00")

            reasons: list[str] = []
            if assessment.verdict == CatalystVerdict.VETO:
                reasons.append(f"catalyst_veto({assessment.reasoning[:60]})")
            if new_prob < effective_threshold:
                reasons.append(
                    f"probability_below_threshold("
                    f"{new_prob}<{effective_threshold})"
                )
            if (
                bear_regime
                and self.settings.BREAKOUT_REQUIRE_CATALYST_IN_BEAR
                and assessment.verdict != CatalystVerdict.BOOST
            ):
                bypass_floor = (
                    self.settings.BREAKOUT_BEAR_BYPASS_MIN_PROBABILITY
                )
                min_cat_score = (
                    self.settings.BREAKOUT_BEAR_BYPASS_MIN_CATALYST_SCORE
                )
                if (
                    assessment.verdict != CatalystVerdict.VETO
                    and new_prob >= bypass_floor
                    and assessment.catalyst_score >= min_cat_score
                ):
                    sig.size_multiplier = (
                        self.settings.BREAKOUT_BEAR_BYPASS_SIZE_MULTIPLIER
                    )
                else:
                    reasons.append("bear_regime_requires_catalyst")

            sig.rejection_reasons = reasons
            sig.is_actionable = len(reasons) == 0

        signals.sort(
            key=lambda s: (s.is_actionable, s.probability, s.raw_score),
            reverse=True,
        )
        return signals

    async def scan_and_score(
        self,
        limit: int | None = None,
        min_probability: Decimal | None = None,
        auto_execute: bool = False,
    ) -> BreakoutScanSummary:
        """Scan Bybit universe, score probabilities, and optionally trade."""
        universe_size, market_data = await self.scanner.scan_market(
            limit=limit
        )
        cand_map: dict[str, UniverseCandidate] = {}
        for md in market_data:
            cand_map[md.candidate.symbol] = md.candidate
            self.exchange.register_symbol_rules(
                symbol=md.candidate.symbol,
                step_size=md.candidate.step_size,
                tick_size=md.candidate.tick_size,
                min_notional=md.candidate.min_notional,
            )

        effective_threshold = (
            min_probability
            if min_probability is not None
            else self.settings.BREAKOUT_PROBABILITY_THRESHOLD
        )
        signals = self.scorer.score_batch(
            market_data, probability_threshold=min_probability
        )
        signals = await self._apply_stage2_catalyst_funnel(
            signals, effective_threshold=effective_threshold
        )
        now_iso = datetime.now(UTC).isoformat()
        self.latest_signals = signals
        self.last_scan_timestamp = now_iso

        if self.storage is not None and signals:
            self.storage.save_breakout_signals(signals)

        executed: list[BreakoutExecutionEvent] = []
        if auto_execute:
            for sig in signals:
                if not sig.is_actionable:
                    continue
                ev = await self.enter_position(
                    sig, candidate=cand_map.get(sig.symbol)
                )
                if ev is not None:
                    executed.append(ev)

        actionable_count = sum(1 for s in signals if s.is_actionable)
        return BreakoutScanSummary(
            timestamp=now_iso,
            trading_mode=self.trading_mode,
            universe_size=universe_size,
            scored_count=len(signals),
            actionable_count=actionable_count,
            executed_entries=executed,
            signals=signals,
        )
