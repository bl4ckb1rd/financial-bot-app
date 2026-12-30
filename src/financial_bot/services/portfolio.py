"""Portfolio manager orchestrating multi-asset evaluation and grid trading."""

import logging
import random
import time
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from financial_bot.config import Settings
from financial_bot.domain.dynamic_config import DynamicConfig
from financial_bot.domain.math import (
    calculate_ma_regime_exposure,
    quantize_down,
)
from financial_bot.domain.models import (
    AllocationMode,
    AssetAllocation,
    Balance,
    BotState,
    CoinRankingResult,
    EquitySnapshot,
    GridLadderData,
    OrderSide,
    OrderStatus,
    PortfolioAnalytics,
    TradeRecord,
)
from financial_bot.services.evaluator import AssetEvaluatorService
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService
from financial_bot.services.strategy import GridStrategyService

logger = logging.getLogger(__name__)

ASSET_COLORS: dict[str, str] = {
    "BTC/USDT": "#f59e0b",
    "LTC/USDT": "#94a3b8",
    "ETH/USDT": "#6366f1",
    "SOL/USDT": "#a855f7",
    "BNB/USDT": "#eab308",
    "XRP/USDT": "#06b6d4",
    "USDT (Cash)": "#10b981",
}


class PortfolioManagerService:
    """Manages multi-crypto asset selection and dynamic grid strategies."""

    def __init__(
        self,
        settings: Settings,
        exchange: ExchangeService,
        sentiment_service: SentimentService,
        evaluator: AssetEvaluatorService,
        storage: StorageService | None = None,
    ) -> None:
        self.settings = settings
        self.exchange = exchange
        self.sentiment_service = sentiment_service
        self.evaluator = evaluator
        self.storage = storage

        if self.storage is not None:
            self.dynamic_config = self.storage.get_dynamic_config()
        else:
            self.dynamic_config = DynamicConfig(
                max_capital_usd=None,
                use_real_balance=not settings.DRY_RUN,
                auto_discover_balance_assets=True,
                custom_symbols=list(settings.SUPPORTED_SYMBOLS),
                max_active_coins=settings.MAX_ACTIVE_COINS,
                min_coin_allocation_usd=settings.MIN_COIN_ALLOCATION_USD,
                grid_num_levels=settings.GRID_NUM_LEVELS,
                dynamic_grid_spread_pct=settings.DYNAMIC_GRID_SPREAD_PCT,
                allocation_mode=settings.DEFAULT_ALLOCATION_MODE,
                poll_interval_seconds=settings.POLL_INTERVAL_SECONDS,
            )

        self.mode = AllocationMode(self.dynamic_config.allocation_mode)
        self.active_strategies: dict[str, GridStrategyService] = {}
        self.allocations: list[AssetAllocation] = []
        self.latest_ranking: CoinRankingResult | None = None
        self._last_evaluation_time: float = 0.0
        self.ma_regime_exposure: Decimal = Decimal("1.0000")
        self._last_regime_check_time: float = 0.0
        self._last_snapshot_time: float = 0.0
        self.is_running: bool = False
        self.starting_capital_usd: Decimal = Decimal("0.00")
        self._last_heartbeat: str = datetime.now(UTC).isoformat()

        if self.storage is not None:
            self._restore_from_storage()

    def _restore_from_storage(self) -> None:
        """Restore allocations and strategies from persistence."""
        if self.storage is None:
            return
        saved_allocs = self.storage.load_allocations()
        if saved_allocs:
            self.allocations = saved_allocs

        saved_state = self.storage.load_state()
        if saved_state is not None:
            self.is_running = saved_state.is_running
            self.starting_capital_usd = saved_state.starting_capital_usd

    async def get_total_equity(self) -> Decimal:
        """Calculate total portfolio equity converted to quote currency."""
        force_real = self.dynamic_config.use_real_balance
        try:
            balances = await self.exchange.fetch_balances(
                force_real=force_real
            )
        except Exception as exc:
            logger.warning(
                "Failed to fetch balances for equity calculation (%s). "
                "Falling back to paper balances.",
                exc,
            )
            balances = await self.exchange.fetch_balances(force_real=False)
        quote = self.settings.QUOTE_CURRENCY
        total_usd = balances.get(quote, Balance(currency=quote)).total

        symbols_to_value = set(self.dynamic_config.custom_symbols)
        for asset, bal in balances.items():
            if asset.upper() != quote.upper() and bal.total > Decimal("0.0"):
                symbols_to_value.add(f"{asset.upper()}/{quote.upper()}")

        for sym in symbols_to_value:
            base = sym.split("/")[0] if "/" in sym else sym
            bal = balances.get(base, Balance(currency=base))
            if bal.total > Decimal("0.0"):
                try:
                    stats = await self.exchange.fetch_market_stats(sym)
                    price = stats.get("last_price", Decimal("0.0"))
                    total_usd += bal.total * price
                except Exception as exc:
                    logger.warning("Error valuing %s: %s", sym, exc)

        return quantize_down(total_usd, self.settings.TICK_SIZE)

    async def start(self) -> None:
        """Start portfolio operations and active asset trading strategies."""
        logger.info("Starting portfolio manager in mode=%s", self.mode)
        self.is_running = True

        total_equity = await self.get_total_equity()
        if self.starting_capital_usd <= Decimal("0.00"):
            self.starting_capital_usd = total_equity

        if not self.allocations or self.mode != AllocationMode.MANUAL:
            await self.rebalance_and_evaluate(force=True)
        else:
            await self._deploy_strategies_from_allocations()

        if self.storage is not None:
            state = await self.get_state()
            self.storage.save_state(state)

    async def pause_for_shutdown(self) -> None:
        """Gracefully pause trading engine on container/process shutdown.

        Pauses active strategies while preserving open orders and desired
        running state in storage, enabling automatic resumption upon restart.
        """
        logger.info(
            "Pausing portfolio operations for graceful process shutdown..."
        )
        was_running = self.is_running
        self.is_running = False

        for sym, strat in list(self.active_strategies.items()):
            try:
                await strat.pause()
            except Exception as exc:
                logger.error("Error pausing strategy for %s: %s", sym, exc)

        self.active_strategies.clear()

        if self.storage is not None and was_running:
            state = await self.get_state()
            state.is_running = True
            self.storage.save_state(state)

    async def stop(self) -> None:
        """Emergency stop: cancel all open orders across all active coins."""
        logger.warning("Emergency stop triggered for entire portfolio!")
        self.is_running = False

        for sym, strat in list(self.active_strategies.items()):
            try:
                await strat.stop()
            except Exception as exc:
                logger.error("Error stopping strategy for %s: %s", sym, exc)

        self.active_strategies.clear()

        if self.storage is not None:
            state = await self.get_state()
            self.storage.save_state(state)

    async def tick(self) -> None:
        """Periodic orchestration tick: runs cycles and checks re-eval."""
        self._last_heartbeat = datetime.now(UTC).isoformat()
        if not self.is_running:
            return

        # 1. Run tick for each active strategy
        for sym, strat in list(self.active_strategies.items()):
            try:
                await strat.tick()
                if strat.wind_down and len(strat.active_orders) == 0:
                    logger.info(
                        "Wind-down complete for %s; removing strategy.", sym
                    )
                    del self.active_strategies[sym]
            except Exception as exc:
                logger.error("Error in %s strategy tick: %s", sym, exc)

        # 2. Check if periodic LLM/algorithm re-evaluation is due
        now = time.time()
        interval_secs = self.settings.COIN_EVALUATION_INTERVAL_MINUTES * 60
        if (now - self._last_evaluation_time) >= interval_secs:
            await self.rebalance_and_evaluate(force=False)
        else:
            await self._record_equity_snapshot()

    async def get_ma_regime_exposure(self, force: bool = False) -> Decimal:
        """Return Grok 50/150/200 daily MA exposure factor (0, 1/3, 2/3, 1)."""
        if not self.settings.GRID_MA_REGIME_ENABLED:
            self.ma_regime_exposure = Decimal("1.0000")
            return self.ma_regime_exposure

        now = time.time()
        cache_ttl = self.settings.COIN_EVALUATION_INTERVAL_MINUTES * 60
        if (
            not force
            and self._last_regime_check_time > 0.0
            and (now - self._last_regime_check_time) < cache_ttl
        ):
            return self.ma_regime_exposure

        if not hasattr(self.exchange, "fetch_daily_closes"):
            self.ma_regime_exposure = Decimal("1.0000")
            return self.ma_regime_exposure

        try:
            closes = await self.exchange.fetch_daily_closes(
                symbol=self.settings.GRID_MA_REGIME_SYMBOL,
                limit=205,
            )
            if isinstance(closes, list):
                self.ma_regime_exposure = calculate_ma_regime_exposure(closes)
            else:
                self.ma_regime_exposure = Decimal("1.0000")
            self._last_regime_check_time = now
        except Exception as exc:
            logger.warning(
                "MA regime check failed (%s); keeping exposure=%s",
                exc,
                self.ma_regime_exposure,
            )
        return self.ma_regime_exposure

    async def rebalance_and_evaluate(self, force: bool = False) -> None:
        """Re-evaluate candidate coins and update capital allocations."""
        total_equity = await self.get_total_equity()

        usable_capital = total_equity
        if (
            self.dynamic_config.max_capital_usd is not None
            and self.dynamic_config.max_capital_usd > Decimal("0.0")
        ):
            usable_capital = min(
                total_equity, self.dynamic_config.max_capital_usd
            )

        if (
            self.settings.GRID_MA_REGIME_ENABLED
            and self.mode != AllocationMode.MANUAL
        ):
            exposure = await self.get_ma_regime_exposure(force=force)
            if exposure < Decimal("1.0000"):
                logger.info(
                    "MA regime scaling (%s): exposure=%s, capital $%s -> $%s",
                    self.settings.GRID_MA_REGIME_SYMBOL,
                    exposure,
                    usable_capital,
                    (usable_capital * exposure).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    ),
                )
            usable_capital = (usable_capital * exposure).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

        candidate_symbols = list(self.dynamic_config.custom_symbols)
        if self.dynamic_config.auto_discover_balance_assets:
            discovered = await self.exchange.discover_tradeable_balance_assets(
                quote_currency=self.settings.QUOTE_CURRENCY
            )
            for d in discovered:
                if d not in candidate_symbols:
                    candidate_symbols.append(d)

        ranking_result = await self.evaluator.evaluate_assets(
            symbols=candidate_symbols,
            mode=self.mode,
            manual_allocations=self.allocations,
            total_equity=usable_capital,
            max_active_coins=self.dynamic_config.max_active_coins,
            min_coin_allocation=self.dynamic_config.min_coin_allocation_usd,
        )
        self.latest_ranking = ranking_result
        self.allocations = ranking_result.active_allocations
        self._last_evaluation_time = time.time()

        if self.storage is not None:
            self.storage.save_allocations(self.allocations)

        await self._deploy_strategies_from_allocations()
        await self._record_equity_snapshot(force=True)

    async def _deploy_strategies_from_allocations(self) -> None:
        """Deploy, update, or wind down strategies per allocations."""
        active_symbols: set[str] = set()
        for alloc in self.allocations:
            if alloc.is_active and alloc.allocated_usd > Decimal("0.0"):
                active_symbols.add(alloc.symbol)
                if alloc.symbol not in self.active_strategies:
                    strat = GridStrategyService(
                        settings=self.settings,
                        exchange=self.exchange,
                        sentiment_service=self.sentiment_service,
                        storage=self.storage,
                        symbol=alloc.symbol,
                        capital=alloc.allocated_usd,
                        grid_num_levels=self.dynamic_config.grid_num_levels,
                        grid_spread_pct=(
                            self.dynamic_config.dynamic_grid_spread_pct
                        ),
                    )
                    self.active_strategies[alloc.symbol] = strat
                    if self.is_running:
                        try:
                            await strat.start()
                        except Exception as exc:
                            logger.error(
                                "Failed to start grid for %s: %s",
                                alloc.symbol,
                                exc,
                            )
                else:
                    # Update capital and rungs on existing strategy
                    strat = self.active_strategies[alloc.symbol]
                    strat.wind_down = False
                    strat.capital = alloc.allocated_usd
                    strat.grid_num_levels = self.dynamic_config.grid_num_levels
                    strat.grid_spread_pct = (
                        self.dynamic_config.dynamic_grid_spread_pct
                    )
                    if (
                        self.is_running
                        and strat.is_running
                        and len(strat.active_orders) == 0
                    ):
                        try:
                            ticker = await self.exchange.fetch_ticker(
                                alloc.symbol
                            )
                            await strat.setup_grid(ticker.last)
                        except Exception as exc:
                            logger.error(
                                "Failed to deploy idle grid for %s: %s",
                                alloc.symbol,
                                exc,
                            )

        # Clean up rotated-out coins: cancel BUYs, preserve SELLs in wind-down
        for sym, strat in list(self.active_strategies.items()):
            if sym in active_symbols:
                continue
            strat.wind_down = True
            strat.capital = Decimal("0.00")
            await strat.cancel_open_buy_orders()
            if len(strat.active_orders) == 0:
                del self.active_strategies[sym]
            else:
                logger.info(
                    "Keeping %s in wind-down mode (%d open SELL order(s)).",
                    sym,
                    len(strat.active_orders),
                )

        # Cancel orphaned persisted BUY orders for inactive symbols
        await self._cleanup_orphaned_persisted_buys(active_symbols)

    async def _cleanup_orphaned_persisted_buys(
        self, active_symbols: set[str]
    ) -> None:
        """Cancel persisted BUY orders for symbols that are not active."""
        if self.storage is None:
            return
        persisted_orders = self.storage.load_active_orders()
        canceled_by_symbol: dict[str, set[str]] = {}
        for order in persisted_orders.values():
            if order.side != OrderSide.BUY:
                continue
            if (
                order.symbol in active_symbols
                or order.symbol in self.active_strategies
            ):
                continue
            try:
                await self.exchange.cancel_order(order.id, order.symbol)
            except Exception as exc:
                logger.error(
                    "Error canceling orphaned BUY %s for %s: %s",
                    order.id,
                    order.symbol,
                    exc,
                )
            self.storage.delete_order(order.id)
            canceled_by_symbol.setdefault(order.symbol, set()).add(order.id)

        for sym, canceled_ids in canceled_by_symbol.items():
            levels = self.storage.load_grid_levels(sym)
            for lvl in levels:
                if lvl.active_order_id in canceled_ids:
                    lvl.active_order_id = None
            if levels:
                self.storage.save_grid_levels(levels, sym)

    async def update_dynamic_config(self, new_config: DynamicConfig) -> None:
        """Update runtime configuration and rebalance active strategies."""
        self.dynamic_config = new_config
        self.mode = AllocationMode(new_config.allocation_mode)

        if self.storage is not None:
            self.storage.save_dynamic_config(new_config)

        if self.is_running:
            await self.rebalance_and_evaluate(force=True)

    async def set_manual_allocation(
        self,
        symbol: str,
        amount_usd: Decimal | None = None,
        percentage: Decimal | None = None,
    ) -> None:
        """Set or update manual capital allocation for a specific symbol."""
        found = False
        for alloc in self.allocations:
            if alloc.symbol == symbol:
                alloc.manual_amount = amount_usd
                alloc.manual_percentage = percentage
                alloc.is_manual = (
                    amount_usd is not None and amount_usd > 0
                ) or (percentage is not None and percentage > 0)
                found = True
                break

        if not found:
            is_man = (amount_usd is not None and amount_usd > 0) or (
                percentage is not None and percentage > 0
            )
            self.allocations.append(
                AssetAllocation(
                    symbol=symbol,
                    allocated_usd=amount_usd or Decimal("0.00"),
                    manual_amount=amount_usd,
                    manual_percentage=percentage,
                    is_manual=is_man,
                    is_active=is_man,
                )
            )

        if self.storage is not None:
            self.storage.save_allocations(self.allocations)

        await self.rebalance_and_evaluate(force=True)

    def get_dynamic_config(self) -> DynamicConfig:
        """Return current dynamic runtime configuration."""
        return self.dynamic_config

    def set_mode(self, mode: AllocationMode) -> None:
        """Change capital allocation mode."""
        self.mode = mode

    def _get_total_realized_pnl(self) -> Decimal:
        """Return cumulative realized PnL from storage or strategies."""
        if self.storage is not None:
            return self.storage.get_total_realized_pnl()
        return sum(
            (s.realized_pnl for s in self.active_strategies.values()),
            Decimal("0.00"),
        )

    async def get_state(self) -> BotState:
        """Produce unified portfolio state aggregating all coins."""
        total_equity = await self.get_total_equity()
        total_realized_pnl = self._get_total_realized_pnl()
        total_open_orders = sum(
            len(strat.active_orders)
            for strat in self.active_strategies.values()
        )

        active_symbols = list(self.active_strategies.keys())

        starting_cap = self.starting_capital_usd
        if starting_cap <= Decimal("0.00") and self.storage is not None:
            saved_state = self.storage.load_state()
            if saved_state and saved_state.starting_capital_usd > Decimal(
                "0.00"
            ):
                starting_cap = saved_state.starting_capital_usd
                self.starting_capital_usd = starting_cap

        net_profit = (
            total_equity - starting_cap
            if starting_cap > Decimal("0.00")
            else Decimal("0.00")
        )
        roi = (
            ((net_profit / starting_cap) * Decimal("100.00")).quantize(
                Decimal("0.01")
            )
            if starting_cap > Decimal("0.00")
            else Decimal("0.00")
        )
        unrealized = net_profit - total_realized_pnl

        return BotState(
            is_running=self.is_running,
            dry_run=self.settings.DRY_RUN,
            symbol="PORTFOLIO",
            total_equity_usd=total_equity,
            realized_pnl=total_realized_pnl,
            starting_capital_usd=starting_cap,
            net_profit_usd=net_profit,
            roi_pct=roi,
            unrealized_pnl=unrealized,
            open_orders_count=total_open_orders,
            last_heartbeat=self._last_heartbeat,
            active_symbols=active_symbols,
            allocations=self.allocations,
            ma_regime_exposure=self.ma_regime_exposure,
        )

    async def reset_history(self) -> BotState:
        """Reset historical equity snapshots and reset baseline to equity."""
        logger.info(
            "Resetting equity history and updating baseline to current equity"
        )
        total_equity = await self.get_total_equity()
        self.starting_capital_usd = total_equity
        if self.storage is not None:
            self.storage.clear_equity_history()
            state = await self.get_state()
            self.storage.save_state(state)
            await self._record_equity_snapshot(force=True)
        return await self.get_state()

    async def start_test_mode(
        self,
        min_budget: Decimal = Decimal("100.00"),
        max_budget: Decimal = Decimal("500.00"),
    ) -> BotState:
        """Initialize AI Test & Benchmark mode with random budget and LLM."""
        raw_budget = random.uniform(float(min_budget), float(max_budget))
        budget = Decimal(f"{raw_budget:.2f}")

        # Dynamically scale active coins based on generated budget
        if budget <= Decimal("200.00"):
            max_active_coins = 2
        elif budget <= Decimal("350.00"):
            max_active_coins = 3
        else:
            max_active_coins = 4

        # Min allocation per coin ensures viable grid rungs
        slice_target = (
            budget / Decimal(str(max_active_coins)) * Decimal("0.75")
        ).quantize(Decimal("0.01"))
        min_coin_allocation = max(Decimal("10.00"), slice_target)

        logger.info(
            "Starting AI Test Mode: budget=$%s, max_coins=%d, min_alloc=$%s",
            budget,
            max_active_coins,
            min_coin_allocation,
        )

        # 1. Halt existing strategies and clear active orders
        for strat in list(self.active_strategies.values()):
            await strat.stop()
        self.active_strategies.clear()

        # 2. Reset paper wallet to exact test budget in quote currency
        self.exchange.reset_paper_wallet(
            budget=budget,
            quote_currency=self.settings.QUOTE_CURRENCY,
        )

        # 3. Update dynamic configuration
        self.dynamic_config.use_real_balance = False
        self.dynamic_config.max_capital_usd = budget
        self.dynamic_config.allocation_mode = "autonomous"
        self.dynamic_config.max_active_coins = max_active_coins
        self.dynamic_config.min_coin_allocation_usd = min_coin_allocation
        self.mode = AllocationMode.AUTONOMOUS
        if self.storage is not None:
            self.storage.save_dynamic_config(self.dynamic_config)

        # 4. Clear any manual allocations
        self.allocations = [
            AssetAllocation(
                symbol=sym,
                allocated_usd=Decimal("0.00"),
                manual_amount=None,
                manual_percentage=None,
                is_manual=False,
                is_active=False,
            )
            for sym in self.dynamic_config.custom_symbols
        ]
        if self.storage is not None:
            self.storage.save_allocations(self.allocations)

        # 5. Set baseline capital and reset equity history
        self.starting_capital_usd = budget
        if self.storage is not None:
            self.storage.clear_equity_history()

        # 6. Start bot execution
        self.is_running = True

        # 7. Trigger LLM market re-evaluation & strategy deployment
        await self.rebalance_and_evaluate(force=True)

        # 8. Record state and initial baseline snapshot
        if self.storage is not None:
            state = await self.get_state()
            self.storage.save_state(state)
            await self._record_equity_snapshot(force=True)

        return await self.get_state()

    def get_trade_history(
        self, symbol: str | None = None
    ) -> list[TradeRecord]:
        """Retrieve completed trade rounds from storage."""
        if self.storage is None:
            return []
        raw_trades = self.storage.load_trade_history(symbol=symbol)
        return [
            TradeRecord(
                timestamp=t["timestamp"],
                symbol=t["symbol"],
                buy_price=Decimal(str(t["buy_price"])),
                sell_price=Decimal(str(t["sell_price"])),
                amount=Decimal(str(t["amount"])),
                pnl=Decimal(str(t["pnl"])),
                fee=Decimal(str(t["fee"])),
            )
            for t in raw_trades
        ]

    async def _record_equity_snapshot(self, force: bool = False) -> None:
        """Persist current equity and realized PnL snapshot."""
        if self.storage is None:
            return
        now = time.time()
        if (
            not force
            and (now - self._last_snapshot_time)
            < self.settings.EQUITY_SNAPSHOT_INTERVAL_SECONDS
        ):
            return
        try:
            total_equity = await self.get_total_equity()
            balances = await self.exchange.fetch_balances()
            free_usdt = balances.get(
                self.settings.QUOTE_CURRENCY,
                Balance(currency=self.settings.QUOTE_CURRENCY),
            ).free
            total_pnl = self._get_total_realized_pnl()
            snapshot = EquitySnapshot(
                timestamp=datetime.now(UTC).isoformat(),
                total_equity_usd=total_equity,
                realized_pnl=total_pnl,
                free_usdt=free_usdt,
            )
            self.storage.save_equity_snapshot(snapshot)
            self._last_snapshot_time = now
        except Exception as exc:
            logger.warning("Failed to record equity snapshot: %s", exc)

    async def get_analytics_summary(self) -> PortfolioAnalytics:
        """Produce consolidated analytics and graph visualization data."""
        total_equity = await self.get_total_equity()
        total_realized_pnl = self._get_total_realized_pnl()

        # 1. Capital Allocations Breakdown (Donut Chart)

        labels: list[str] = []
        values: list[Decimal] = []
        percentages: list[Decimal] = []
        colors: list[str] = []

        total_allocated = Decimal("0.00")
        for alloc in self.allocations:
            if alloc.is_active and alloc.allocated_usd > Decimal("0.00"):
                labels.append(alloc.symbol)
                values.append(alloc.allocated_usd)
                total_allocated += alloc.allocated_usd
                pct = (
                    quantize_down(
                        (alloc.allocated_usd / total_equity) * Decimal("100"),
                        Decimal("0.1"),
                    )
                    if total_equity > Decimal("0.00")
                    else Decimal("0.0")
                )
                percentages.append(pct)
                colors.append(ASSET_COLORS.get(alloc.symbol, "#3b82f6"))

        # Cash buffer
        unallocated_usdt = max(Decimal("0.00"), total_equity - total_allocated)
        if unallocated_usdt > Decimal("0.00") or not labels:
            labels.append("USDT (Cash)")
            values.append(unallocated_usdt)
            pct = (
                quantize_down(
                    (unallocated_usdt / total_equity) * Decimal("100"),
                    Decimal("0.1"),
                )
                if total_equity > Decimal("0.00")
                else Decimal("100.0")
            )
            percentages.append(pct)
            colors.append(ASSET_COLORS["USDT (Cash)"])

        # 2. Historical Equity and Cumulative PnL Curve
        eq_timestamps: list[str] = []
        eq_values: list[Decimal] = []
        pnl_values: list[Decimal] = []

        if self.storage is not None:
            snapshots = self.storage.load_equity_history(limit=50)
            if snapshots:
                for snap in snapshots:
                    eq_timestamps.append(snap.timestamp)
                    eq_values.append(snap.total_equity_usd)
                    pnl_values.append(snap.realized_pnl)
            else:
                trades = self.storage.load_trade_history()
                if trades:
                    cum_pnl = Decimal("0.00")
                    for tr in trades:
                        cum_pnl += Decimal(tr["pnl"])
                        ts_str = tr["timestamp"]
                        time_part = ts_str[-8:] if len(ts_str) >= 8 else ts_str
                        eq_timestamps.append(time_part)
                        eq_values.append(total_equity + cum_pnl)
                        pnl_values.append(cum_pnl)

        if not eq_timestamps:
            now_str = datetime.now(UTC).strftime("%H:%M:%S")
            eq_timestamps = [now_str]
            eq_values = [total_equity]
            pnl_values = [total_realized_pnl]

        # 3. Grid Ladder Data per active coin
        ladders: list[GridLadderData] = []
        for sym, strat in self.active_strategies.items():
            try:
                ticker = await self.exchange.fetch_ticker(sym)
                cur_price = ticker.last
            except Exception:
                cur_price = strat.capital

            buy_orders = sorted(
                [
                    o.price
                    for o in strat.active_orders.values()
                    if o.side == OrderSide.BUY and o.status == OrderStatus.OPEN
                ],
                reverse=True,
            )
            sell_orders = sorted(
                [
                    o.price
                    for o in strat.active_orders.values()
                    if o.side == OrderSide.SELL
                    and o.status == OrderStatus.OPEN
                ]
            )

            low_b = min(
                [lvl.buy_price for lvl in strat.grid_levels],
                default=cur_price * Decimal("0.95"),
            )
            high_b = max(
                [lvl.sell_price for lvl in strat.grid_levels],
                default=cur_price * Decimal("1.05"),
            )

            dist_buy: Decimal | None = None
            if buy_orders and cur_price > Decimal("0.0"):
                diff = buy_orders[0] - cur_price
                dist_buy = ((diff / cur_price) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )

            dist_sell: Decimal | None = None
            if sell_orders and cur_price > Decimal("0.0"):
                diff = sell_orders[0] - cur_price
                dist_sell = ((diff / cur_price) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )

            ladders.append(
                GridLadderData(
                    symbol=sym,
                    current_price=cur_price,
                    lower_bound=low_b,
                    upper_bound=high_b,
                    buy_orders=buy_orders,
                    sell_orders=sell_orders,
                    next_buy_distance_pct=dist_buy,
                    next_sell_distance_pct=dist_sell,
                )
            )

        return PortfolioAnalytics(
            total_equity_usd=total_equity,
            realized_pnl=total_realized_pnl,
            unallocated_usdt=unallocated_usdt,
            allocation_labels=labels,
            allocation_values=values,
            allocation_percentages=percentages,
            allocation_colors=colors,
            equity_timestamps=eq_timestamps,
            equity_values=eq_values,
            cumulative_pnl_values=pnl_values,
            grid_ladders=ladders,
        )
