"""Grid trading strategy service with risk guard and persistence."""

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from financial_bot.config import Settings
from financial_bot.domain.math import (
    calculate_grid_levels,
    calculate_pnl,
    quantize_down,
    quantize_price,
    validate_order_sizing,
)
from financial_bot.domain.models import (
    AuditLogEntry,
    Balance,
    BotState,
    GridLevel,
    Order,
    OrderSide,
    OrderStatus,
    OrderType,
    RiskLevel,
    SentimentClassification,
    SentimentResult,
    Ticker,
)
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.sentiment import SentimentService
from financial_bot.services.storage import StorageService

logger = logging.getLogger(__name__)


class StrategyError(RuntimeError):
    """Raised when an unrecoverable strategy error occurs."""


class GridStrategyService:
    """Manages grid orders, risk guards, persistence, and PnL tracking."""

    def __init__(
        self,
        settings: Settings,
        exchange: ExchangeService,
        sentiment_service: SentimentService,
        storage: StorageService | None = None,
        symbol: str | None = None,
        capital: Decimal | None = None,
        grid_num_levels: int | None = None,
        grid_spread_pct: Decimal | None = None,
    ) -> None:
        self.settings = settings
        self.exchange = exchange
        self.sentiment_service = sentiment_service
        self.storage = storage
        self.symbol = symbol or settings.SYMBOL
        self.capital = capital or settings.STARTING_BALANCE_USD
        self.grid_num_levels = grid_num_levels or settings.GRID_NUM_LEVELS
        self.grid_spread_pct = (
            grid_spread_pct or settings.DYNAMIC_GRID_SPREAD_PCT
        )

        rules = self.exchange.get_symbol_rules(self.symbol)
        self.step_size: Decimal = rules["step_size"]
        self.tick_size: Decimal = rules["tick_size"]
        self.min_notional: Decimal = rules["min_notional"]

        self.is_running: bool = False
        self.wind_down: bool = False
        self.realized_pnl: Decimal = Decimal("0.0")
        self.grid_levels: list[GridLevel] = []
        self.active_orders: dict[str, Order] = {}
        self.trade_history: list[dict[str, Any]] = []
        self._last_ticker: Ticker | None = None
        self._last_heartbeat: str = datetime.now(UTC).isoformat()

        if self.storage is not None:
            self._restore_from_storage()

    def _restore_from_storage(self) -> None:
        """Restore bot state and grid levels from persistent storage."""
        if self.storage is None:
            return
        self.realized_pnl = self.storage.get_total_realized_pnl(self.symbol)
        self.grid_levels = self.storage.load_grid_levels(self.symbol)
        self.active_orders = self.storage.load_active_orders(self.symbol)
        self.trade_history = self.storage.load_trade_history()
        logger.info(
            "Restored: %d levels, %d orders, PnL=%s for %s",
            len(self.grid_levels),
            len(self.active_orders),
            self.realized_pnl,
            self.symbol,
        )

    async def start(self) -> None:
        """Start or resume the grid trading strategy."""
        # Always register restored active orders into paper engine on reboot
        if self.settings.DRY_RUN and self.active_orders:
            for order in self.active_orders.values():
                if order.status == OrderStatus.OPEN:
                    self.exchange._paper_orders[order.id] = order

        if self.is_running and len(self.active_orders) > 0:
            return
        logger.info("Starting grid trading strategy for %s", self.symbol)
        self.is_running = True
        ticker = await self.exchange.fetch_ticker(self.symbol)
        self._last_ticker = ticker

        if self.grid_levels and self.active_orders:
            logger.info("Resuming active grid strategy after reboot")
            await self._reconcile_on_start()
            if self.storage is not None:
                self.storage.record_audit(
                    AuditLogEntry(
                        timestamp=datetime.now(UTC).isoformat(),
                        action="REBOOT_RECOVERY",
                        inputs={"symbol": self.symbol},
                        metrics={"active_orders": len(self.active_orders)},
                        execution_status="SUCCESS",
                    )
                )
        else:
            if (
                not self.settings.DRY_RUN
                and await self._adopt_live_open_orders()
            ):
                return
            await self.setup_grid(ticker.last)

    async def _reconcile_on_start(self) -> None:
        """Reconcile active orders against exchange upon reboot."""
        if self.settings.DRY_RUN:
            for order in self.active_orders.values():
                self.exchange._paper_orders[order.id] = order
            return

        open_orders = await self.exchange.fetch_open_orders(self.symbol)
        open_ids = {o.id for o in open_orders}

        for order_id, order in list(self.active_orders.items()):
            if order_id not in open_ids:
                logger.info(
                    "Order %s was filled while offline. Rebalancing.",
                    order_id,
                )
                order.status = OrderStatus.CLOSED
                order.filled = order.amount
                order.remaining = Decimal("0.0")
                await self._handle_order_fill(order)

    async def pause(self) -> None:
        """Pause strategy for process restart without canceling open orders."""
        logger.info(
            "Pausing strategy for %s for restart (orders preserved)",
            self.symbol,
        )
        self.is_running = False

    async def stop(self) -> None:
        """Emergency stop: cancel all open orders and halt strategy."""
        logger.warning(
            "Emergency stop triggered! Canceling all orders for %s",
            self.symbol,
        )
        self.is_running = False

        for order_id in list(self.active_orders.keys()):
            try:
                await self.exchange.cancel_order(order_id, self.symbol)
            except Exception as exc:
                logger.error(
                    "Error canceling order %s during emergency stop: %s",
                    order_id,
                    exc,
                )

        if self.storage is not None:
            self.storage.record_audit(
                AuditLogEntry(
                    timestamp=datetime.now(UTC).isoformat(),
                    action="EMERGENCY_STOP",
                    inputs={"symbol": self.symbol},
                    metrics={"canceled_count": len(self.active_orders)},
                    execution_status="SUCCESS",
                )
            )
            self.storage.clear_active_orders(self.symbol)

        self.active_orders.clear()
        for level in self.grid_levels:
            level.active_order_id = None

        if self.storage is not None:
            self.storage.save_grid_levels(self.grid_levels, self.symbol)

    async def cancel_open_buy_orders(self) -> int:
        """Cancel open BUY orders while preserving open SELL orders."""
        canceled_ids: list[str] = []
        for order_id, order in list(self.active_orders.items()):
            if order.side != OrderSide.BUY:
                continue
            try:
                await self.exchange.cancel_order(order_id, self.symbol)
            except Exception as exc:
                logger.error(
                    "Error canceling BUY order %s for %s: %s",
                    order_id,
                    self.symbol,
                    exc,
                )
            del self.active_orders[order_id]
            canceled_ids.append(order_id)
            if self.storage is not None:
                self.storage.delete_order(order_id)

        if canceled_ids:
            canceled_set = set(canceled_ids)
            for lvl in self.grid_levels:
                if lvl.active_order_id in canceled_set:
                    lvl.active_order_id = None
            if self.storage is not None:
                self.storage.save_grid_levels(self.grid_levels, self.symbol)
                self.storage.record_audit(
                    AuditLogEntry(
                        timestamp=datetime.now(UTC).isoformat(),
                        action="ROTATION_CANCEL_BUYS",
                        inputs={"symbol": self.symbol},
                        metrics={"canceled_count": len(canceled_ids)},
                        execution_status="SUCCESS",
                    )
                )
        return len(canceled_ids)

    def _get_buy_size_multiplier(self, sentiment: SentimentResult) -> Decimal:
        """Return buy order size multiplier from sentiment and confidence."""
        if sentiment.sentiment != SentimentClassification.BEARISH:
            return Decimal("1.0")
        if (
            sentiment.risk_level == RiskLevel.HIGH
            and sentiment.confidence >= Decimal("0.75")
            and sentiment.score <= Decimal("-0.50")
        ):
            return Decimal("0.0")
        if sentiment.risk_level in (RiskLevel.HIGH, RiskLevel.MEDIUM):
            return Decimal("0.50")
        return Decimal("1.0")

    def _scale_buy_amount(
        self, price: Decimal, amount: Decimal, multiplier: Decimal
    ) -> Decimal | None:
        """Scale buy quantity by multiplier, respecting step and notional."""
        if multiplier <= Decimal("0"):
            return None
        if multiplier >= Decimal("1.0"):
            return amount
        scaled = quantize_down(amount * multiplier, self.step_size)
        if scaled > Decimal("0") and (price * scaled) >= self.min_notional:
            return scaled
        if (price * amount) >= self.min_notional:
            return amount
        return None

    async def setup_grid(self, current_price: Decimal) -> None:
        """Calculate and deploy grid orders around current price."""
        spread = max(Decimal("0.015"), self.grid_spread_pct)
        try:
            stats = await self.exchange.fetch_market_stats(self.symbol)
            vol_pct = (
                stats.get("volatility_24h_pct", Decimal("0"))
                if isinstance(stats, dict)
                else Decimal("0")
            )
            if isinstance(vol_pct, Decimal) and vol_pct > Decimal("0"):
                raw_spread = (vol_pct / Decimal("100")) * Decimal("0.75")
                max_spread = max(Decimal("0.06"), self.grid_spread_pct)
                spread = max(Decimal("0.02"), min(max_spread, raw_spread))
        except Exception as exc:
            logger.debug(
                "Volatility stats unavailable for %s: %s", self.symbol, exc
            )

        lower = quantize_price(
            current_price * (Decimal("1.0") - spread), self.tick_size
        )
        upper = quantize_price(
            current_price * (Decimal("1.0") + spread), self.tick_size
        )

        effective_grids = self.grid_num_levels
        min_required_per_grid = self.min_notional * Decimal("1.25")
        if self.capital > Decimal("0"):
            max_grids = int(self.capital // min_required_per_grid)
            if max_grids < 2:
                effective_grids = 2
            else:
                effective_grids = min(self.grid_num_levels, max_grids)

        min_spread_pct = Decimal("0.004")
        while effective_grids > 2:
            grid_step = (upper - lower) / Decimal(str(effective_grids))
            if (grid_step / lower) >= min_spread_pct:
                break
            effective_grids -= 1

        self.grid_levels = calculate_grid_levels(
            lower_price=lower,
            upper_price=upper,
            num_grids=effective_grids,
            capital=self.capital,
            min_notional=self.min_notional,
            step_size=self.step_size,
            tick_size=self.tick_size,
        )
        for lvl in self.grid_levels:
            lvl.symbol = self.symbol

        sentiment = await self.sentiment_service.get_latest_sentiment()
        await self._place_initial_grid_orders(current_price, sentiment)

        if self.storage is not None:
            self.storage.save_grid_levels(self.grid_levels, self.symbol)

    async def _seed_base_inventory_for_grid(
        self,
        base: str,
        quote: str,
        current_price: Decimal,
        buy_multiplier: Decimal,
        balances: dict[str, Balance],
    ) -> dict[str, Balance]:
        """Seed base asset via market buy so upper SELL levels are placed."""
        base_bal = balances.get(base, Balance(currency=base))
        quote_bal = balances.get(quote, Balance(currency=quote))
        required_base = sum(
            (
                lvl.qty
                for lvl in self.grid_levels
                if lvl.buy_price >= current_price
                and lvl.sell_price > current_price
            ),
            Decimal("0.0"),
        )
        if required_base <= base_bal.free:
            return balances

        deficit = quantize_down(required_base - base_bal.free, self.step_size)
        seed_notional = deficit * current_price
        if deficit <= Decimal("0") or seed_notional < self.min_notional:
            return balances

        buy_reserve = Decimal("0.0")
        for lvl in self.grid_levels:
            if lvl.buy_price < current_price:
                scaled_qty = self._scale_buy_amount(
                    lvl.buy_price, lvl.qty, buy_multiplier
                )
                if scaled_qty is not None:
                    buy_reserve += lvl.buy_price * scaled_qty

        if quote_bal.free < buy_reserve + seed_notional:
            return balances

        try:
            seed_order = await self.exchange.create_order(
                symbol=self.symbol,
                side=OrderSide.BUY,
                order_type=OrderType.MARKET,
                amount=deficit,
                price=current_price,
            )
            logger.info(
                "Balanced grid init: bought %s %s @ ~%s (order %s)",
                deficit,
                base,
                current_price,
                seed_order.id,
            )
            if self.storage is not None:
                self.storage.record_audit(
                    AuditLogEntry(
                        timestamp=datetime.now(UTC).isoformat(),
                        action="BALANCED_GRID_SEED_BUY",
                        inputs={
                            "symbol": self.symbol,
                            "amount": str(deficit),
                            "price": str(current_price),
                        },
                        metrics={"notional": str(seed_notional)},
                        execution_status="SUCCESS",
                        order_id=seed_order.id,
                    )
                )
            return await self.exchange.fetch_balances()
        except Exception as exc:
            logger.warning(
                "Balanced grid seed buy skipped for %s: %s", self.symbol, exc
            )
            return balances

    async def _place_initial_grid_orders(
        self, current_price: Decimal, sentiment: SentimentResult
    ) -> None:
        """Place initial buy orders below market and sell orders above."""
        if "/" in self.symbol:
            base, quote = self.symbol.split("/")
        else:
            base = self.settings.BASE_CURRENCY
            quote = self.settings.QUOTE_CURRENCY

        balances = await self.exchange.fetch_balances()
        buy_multiplier = (
            Decimal("0.0")
            if self.wind_down
            else self._get_buy_size_multiplier(sentiment)
        )
        allow_buys = buy_multiplier > Decimal("0")

        if self.settings.ENABLE_BALANCED_GRID_INIT and allow_buys:
            balances = await self._seed_base_inventory_for_grid(
                base=base,
                quote=quote,
                current_price=current_price,
                buy_multiplier=buy_multiplier,
                balances=balances,
            )

        base_bal = balances.get(base, Balance(currency=base))
        quote_bal = balances.get(quote, Balance(currency=quote))

        for level in self.grid_levels:
            if level.buy_price < current_price:
                if not allow_buys:
                    logger.info(
                        "Risk guard: skipping buy order at %s (BEARISH/HIGH)",
                        level.buy_price,
                    )
                    continue

                buy_qty = self._scale_buy_amount(
                    level.buy_price, level.qty, buy_multiplier
                )
                if buy_qty is None:
                    continue

                cost = level.buy_price * buy_qty
                if quote_bal.free >= cost:
                    order = await self._dispatch_order(
                        side=OrderSide.BUY,
                        price=level.buy_price,
                        amount=buy_qty,
                    )
                    if order:
                        level.active_order_id = order.id
                        quote_bal.free -= cost
            elif level.sell_price > current_price:
                if base_bal.free >= level.qty:
                    order = await self._dispatch_order(
                        side=OrderSide.SELL,
                        price=level.sell_price,
                        amount=level.qty,
                    )
                    if order:
                        level.active_order_id = order.id
                        base_bal.free -= level.qty

    async def _dispatch_order(
        self,
        side: OrderSide,
        price: Decimal,
        amount: Decimal,
    ) -> Order | None:
        """Independently verify sizing and dispatch order to exchange."""
        is_valid = validate_order_sizing(
            price=price,
            amount=amount,
            min_notional=self.min_notional,
            step_size=self.step_size,
            tick_size=self.tick_size,
        )
        if not is_valid:
            logger.error(
                "Order rejected by pre-dispatch verification: "
                "price=%s, amount=%s, min_notional=%s",
                price,
                amount,
                self.min_notional,
            )
            return None

        order = await self.exchange.create_order(
            symbol=self.symbol,
            side=side,
            order_type=OrderType.LIMIT,
            amount=amount,
            price=price,
        )
        self.active_orders[order.id] = order

        if self.storage is not None:
            self.storage.save_order(order)
            self.storage.record_audit(
                AuditLogEntry(
                    timestamp=datetime.now(UTC).isoformat(),
                    action="ORDER_DISPATCH",
                    inputs={
                        "symbol": self.symbol,
                        "side": side.value,
                        "price": str(price),
                        "amount": str(amount),
                    },
                    metrics={"notional": str(price * amount)},
                    execution_status="SUCCESS",
                    order_id=order.id,
                )
            )

        logger.info(
            "Dispatched %s order %s for %s @ %s",
            side.value,
            order.id,
            amount,
            price,
        )
        return order

    async def tick(self) -> None:
        """Run a single cycle of the trading engine."""
        self._last_heartbeat = datetime.now(UTC).isoformat()
        if not self.is_running:
            return

        ticker = await self.exchange.fetch_ticker(self.symbol)
        self._last_ticker = ticker

        # 1. Match and process order fills first
        if self.settings.DRY_RUN:
            filled_orders = self.exchange.match_paper_orders(
                ticker.last, symbol=self.symbol
            )
            for filled in filled_orders:
                await self._handle_order_fill(filled)
        else:
            open_orders = await self.exchange.fetch_open_orders(self.symbol)
            open_ids = {o.id for o in open_orders}
            if not self.active_orders and open_orders:
                await self._adopt_live_open_orders(open_orders=open_orders)
            for order_id, order in list(self.active_orders.items()):
                if order_id not in open_ids:
                    fetched = await self.exchange.fetch_order(
                        order_id, self.symbol
                    )
                    if (
                        isinstance(fetched, Order)
                        and fetched.status == OrderStatus.CANCELED
                    ):
                        logger.info(
                            "Order %s %s on exchange; removing.",
                            order_id,
                            fetched.status.value,
                        )
                        del self.active_orders[order_id]
                        if self.storage is not None:
                            self.storage.delete_order(order_id)
                        for lvl in self.grid_levels:
                            if lvl.active_order_id == order_id:
                                lvl.active_order_id = None
                        continue

                    order.status = OrderStatus.CLOSED
                    order.filled = (
                        fetched.filled
                        if isinstance(fetched, Order)
                        and fetched.filled > Decimal("0")
                        else order.amount
                    )
                    order.remaining = Decimal("0.0")
                    await self._handle_order_fill(order)

        # 2. Self-healing: deploy grid if strategy is idle with 0 orders
        if (
            not self.wind_down
            and not self.active_orders
            and self.capital > Decimal("0")
        ):
            if not self.settings.DRY_RUN:
                if await self._adopt_live_open_orders():
                    return
            sentiment = await self.sentiment_service.get_latest_sentiment()
            allow_buys = self._get_buy_size_multiplier(sentiment) > Decimal(
                "0"
            )
            base = (
                self.symbol.split("/")[0]
                if "/" in self.symbol
                else self.settings.BASE_CURRENCY
            )
            balances = await self.exchange.fetch_balances()
            base_bal = balances.get(base, Balance(currency=base))
            if allow_buys or base_bal.free > Decimal("0"):
                logger.info(
                    "Self-healing: deploying idle grid for %s @ %s",
                    self.symbol,
                    ticker.last,
                )
                await self.setup_grid(ticker.last)
                return

        # 3. Dynamic re-centering: detect price breakout outside grid range
        if (
            not self.wind_down
            and self.grid_levels
            and self.capital > Decimal("0")
            and len(self.active_orders) > 0
        ):
            low_b = min(lvl.buy_price for lvl in self.grid_levels)
            high_b = max(lvl.sell_price for lvl in self.grid_levels)
            drift_pct = self.settings.GRID_RECENTER_DRIFT_PCT
            drift_below = ticker.last < low_b * (Decimal("1.0") - drift_pct)
            drift_above = ticker.last > high_b * (Decimal("1.0") + drift_pct)
            has_open_sells = any(
                o.side == OrderSide.SELL for o in self.active_orders.values()
            )
            if drift_above or (drift_below and not has_open_sells):
                logger.info(
                    "Price drift breakout for %s (price %s vs grid [%s, %s])",
                    self.symbol,
                    ticker.last,
                    low_b,
                    high_b,
                )
                for oid in list(self.active_orders.keys()):
                    try:
                        await self.exchange.cancel_order(oid, self.symbol)
                    except Exception:
                        pass
                self.active_orders.clear()
                for lvl in self.grid_levels:
                    lvl.active_order_id = None
                if self.storage is not None:
                    self.storage.clear_active_orders(self.symbol)
                await self.setup_grid(ticker.last)
                return

    async def _handle_order_fill(self, order: Order) -> None:
        """Handle execution of filled order and rebalance paired grid level."""
        logger.info(
            "Order %s filled: %s %s @ %s",
            order.id,
            order.side,
            order.amount,
            order.price,
        )
        if order.id in self.active_orders:
            del self.active_orders[order.id]

        if self.storage is not None:
            self.storage.delete_order(order.id)

        target_level: GridLevel | None = None
        for level in self.grid_levels:
            if level.active_order_id == order.id:
                target_level = level
                level.active_order_id = None
                break

        sentiment = await self.sentiment_service.get_latest_sentiment()

        if order.side == OrderSide.BUY:
            sell_price = (
                target_level.sell_price
                if target_level
                else quantize_price(
                    order.price * Decimal("1.01"), self.tick_size
                )
            )
            new_sell = await self._dispatch_order(
                side=OrderSide.SELL,
                price=sell_price,
                amount=order.amount,
            )
            if new_sell and target_level:
                target_level.active_order_id = new_sell.id

        elif order.side == OrderSide.SELL:
            buy_price = (
                target_level.buy_price
                if target_level
                else quantize_price(
                    order.price * Decimal("0.99"), self.tick_size
                )
            )
            pnl, fee = calculate_pnl(
                buy_price=buy_price,
                sell_price=order.price,
                amount=order.amount,
                fee_rate=self.settings.FEE_RATE,
            )
            self.realized_pnl += pnl
            trade_record = {
                "timestamp": datetime.now(UTC).isoformat(),
                "symbol": self.symbol,
                "buy_price": str(buy_price),
                "sell_price": str(order.price),
                "amount": str(order.amount),
                "pnl": str(pnl),
                "fee": str(fee),
            }
            self.trade_history.append(trade_record)
            if self.storage is not None:
                self.storage.record_trade(trade_record)

            if not self.wind_down:
                buy_multiplier = self._get_buy_size_multiplier(sentiment)
                buy_amount = self._scale_buy_amount(
                    buy_price, order.amount, buy_multiplier
                )
                if buy_amount is not None:
                    new_buy = await self._dispatch_order(
                        side=OrderSide.BUY,
                        price=buy_price,
                        amount=buy_amount,
                    )
                    if new_buy and target_level:
                        target_level.active_order_id = new_buy.id

        if self.storage is not None:
            self.storage.save_grid_levels(self.grid_levels, self.symbol)
            self.storage.record_audit(
                AuditLogEntry(
                    timestamp=datetime.now(UTC).isoformat(),
                    action="ORDER_FILL",
                    inputs={
                        "order_id": order.id,
                        "side": order.side.value,
                        "price": str(order.price),
                        "amount": str(order.amount),
                    },
                    metrics={"realized_pnl": str(self.realized_pnl)},
                    execution_status="SUCCESS",
                    order_id=order.id,
                )
            )

    async def get_state(self) -> BotState:
        """Return snapshot of current bot state."""
        balances = await self.exchange.fetch_balances()
        if "/" in self.symbol:
            base, quote = self.symbol.split("/")
        else:
            base = self.settings.BASE_CURRENCY
            quote = self.settings.QUOTE_CURRENCY

        quote_bal = balances.get(quote, Balance(currency=quote))
        base_bal = balances.get(base, Balance(currency=base))

        last_price = (
            self._last_ticker.last
            if self._last_ticker is not None
            else Decimal("0.0")
        )
        total_equity = quote_bal.total + (base_bal.total * last_price)

        state = BotState(
            is_running=self.is_running,
            dry_run=self.settings.DRY_RUN,
            symbol=self.symbol,
            total_equity_usd=quantize_down(
                total_equity, self.settings.TICK_SIZE
            ),
            realized_pnl=self.realized_pnl,
            open_orders_count=len(self.active_orders),
            last_heartbeat=self._last_heartbeat,
            active_symbols=[self.symbol],
        )

        if self.storage is not None:
            self.storage.save_state(state)

        return state

    async def _adopt_live_open_orders(
        self, open_orders: list[Order] | None = None
    ) -> bool:
        """Adopt existing exchange open orders when local state is empty."""
        if self.settings.DRY_RUN:
            return False

        orders = (
            open_orders
            if open_orders is not None
            else await self.exchange.fetch_open_orders(self.symbol)
        )
        if not orders:
            return False

        spread = max(Decimal("0.015"), self.grid_spread_pct)
        step_pct = max(
            Decimal("0.015"),
            spread / Decimal(str(max(1, self.grid_num_levels))),
        )
        for order in orders:
            self.active_orders[order.id] = order
            if self.storage is not None:
                self.storage.save_order(order)

            matched = any(
                lvl.active_order_id == order.id for lvl in self.grid_levels
            )
            if not matched:
                buy_p = (
                    order.price
                    if order.side == OrderSide.BUY
                    else quantize_price(
                        order.price / (Decimal("1.0") + step_pct),
                        self.tick_size,
                    )
                )
                sell_p = (
                    order.price
                    if order.side == OrderSide.SELL
                    else quantize_price(
                        order.price * (Decimal("1.0") + step_pct),
                        self.tick_size,
                    )
                )
                self.grid_levels.append(
                    GridLevel(
                        index=len(self.grid_levels),
                        symbol=self.symbol,
                        buy_price=buy_p,
                        sell_price=sell_p,
                        qty=order.amount,
                        active_order_id=order.id,
                    )
                )

        if self.storage is not None:
            self.storage.save_grid_levels(self.grid_levels, self.symbol)

        logger.info(
            "Adopted %d existing live open order(s) for %s",
            len(orders),
            self.symbol,
        )
        return True
