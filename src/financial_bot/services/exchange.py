"""CCXT asynchronous exchange service wrapper with dry-run paper trading."""

import asyncio
import logging
import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import ccxt.async_support as ccxt

from financial_bot.config import Settings
from financial_bot.domain.math import quantize_down
from financial_bot.domain.models import (
    Balance,
    Order,
    OrderSide,
    OrderStatus,
    OrderType,
    Ticker,
)

logger = logging.getLogger(__name__)

_ORDER_STATUS_MAP: dict[str, OrderStatus] = {
    "open": OrderStatus.OPEN,
    "closed": OrderStatus.CLOSED,
    "canceled": OrderStatus.CANCELED,
    "cancelled": OrderStatus.CANCELED,
    "rejected": OrderStatus.CANCELED,
    "expired": OrderStatus.CANCELED,
}


def _to_decimal(value: Any, default: Decimal) -> Decimal:
    """Safely coerce an exchange payload field to Decimal."""
    if value is None or value == "":
        return default
    return Decimal(str(value))


def _parse_order_status(
    value: Any, default: OrderStatus = OrderStatus.OPEN
) -> OrderStatus:
    """Map an exchange order status string (or None) to OrderStatus."""
    if not value:
        return default
    return _ORDER_STATUS_MAP.get(str(value).lower(), default)


class SecurityViolationError(PermissionError):
    """Raised when an unauthorized or forbidden action is attempted."""


class ExchangeServiceError(RuntimeError):
    """Raised when exchange communication encounters an unrecoverable error."""


DEFAULT_MARKET_RULES: dict[str, dict[str, Decimal]] = {
    "BTC/USDT": {
        "step_size": Decimal("0.00001"),
        "tick_size": Decimal("0.01"),
        "min_notional": Decimal("5.00"),
    },
    "ETH/USDT": {
        "step_size": Decimal("0.0001"),
        "tick_size": Decimal("0.01"),
        "min_notional": Decimal("5.00"),
    },
    "SOL/USDT": {
        "step_size": Decimal("0.001"),
        "tick_size": Decimal("0.01"),
        "min_notional": Decimal("5.00"),
    },
    "LTC/USDT": {
        "step_size": Decimal("0.001"),
        "tick_size": Decimal("0.01"),
        "min_notional": Decimal("5.00"),
    },
    "BNB/USDT": {
        "step_size": Decimal("0.001"),
        "tick_size": Decimal("0.01"),
        "min_notional": Decimal("5.00"),
    },
    "XRP/USDT": {
        "step_size": Decimal("0.1"),
        "tick_size": Decimal("0.0001"),
        "min_notional": Decimal("5.00"),
    },
}


class ExchangeService:
    """Asynchronous exchange service supporting CCXT live and paper trading."""

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self.settings = settings
        self._dry_run = settings.DRY_RUN
        self._client = client

        # Paper trading balances
        self._paper_balances: dict[str, Balance] = {
            self.settings.QUOTE_CURRENCY: Balance(
                currency=self.settings.QUOTE_CURRENCY,
                free=self.settings.STARTING_BALANCE_USD / Decimal("2"),
                used=Decimal("0.0"),
                total=self.settings.STARTING_BALANCE_USD / Decimal("2"),
            ),
            self.settings.BASE_CURRENCY: Balance(
                currency=self.settings.BASE_CURRENCY,
                free=Decimal("0.0"),
                used=Decimal("0.0"),
                total=Decimal("0.0"),
            ),
        }
        self._paper_orders: dict[str, Order] = {}
        self._last_ticker: Ticker | None = None
        self._enable_legacy_paper_base_init: bool = True
        self._custom_symbol_rules: dict[str, dict[str, Decimal]] = {}

    def register_symbol_rules(
        self,
        symbol: str,
        step_size: Decimal,
        tick_size: Decimal,
        min_notional: Decimal,
    ) -> None:
        """Cache exchange precision rules for dynamically discovered pairs."""
        self._custom_symbol_rules[symbol] = {
            "step_size": step_size,
            "tick_size": tick_size,
            "min_notional": min_notional,
        }

    def reset_paper_wallet(
        self, budget: Decimal, quote_currency: str = "USDT"
    ) -> None:
        """Reset paper wallet balances and clear open paper orders."""
        self._paper_orders.clear()
        self._enable_legacy_paper_base_init = False
        self._paper_balances = {
            quote_currency: Balance(
                currency=quote_currency,
                free=budget,
                used=Decimal("0.0"),
                total=budget,
            )
        }

    def get_symbol_rules(self, symbol: str) -> dict[str, Decimal]:
        """Return precision rules and min_notional for symbol."""
        if symbol in self._custom_symbol_rules:
            return self._custom_symbol_rules[symbol].copy()
        if symbol in DEFAULT_MARKET_RULES:
            return DEFAULT_MARKET_RULES[symbol].copy()

        if (
            self._client is not None
            and hasattr(self._client, "markets")
            and self._client.markets
        ):
            market = self._client.markets.get(symbol)
            if market:
                prec = market.get("precision", {})
                limits = market.get("limits", {})
                amt_prec = prec.get("amount")
                price_prec = prec.get("price")
                cost_min = limits.get("cost", {}).get("min")

                step_size = self.settings.STEP_SIZE
                if isinstance(amt_prec, int) and amt_prec > 0:
                    step_size = Decimal("10") ** (-amt_prec)
                elif amt_prec is not None and Decimal(str(amt_prec)) > 0:
                    step_size = Decimal(str(amt_prec))

                tick_size = self.settings.TICK_SIZE
                if isinstance(price_prec, int) and price_prec > 0:
                    tick_size = Decimal("10") ** (-price_prec)
                elif price_prec is not None and Decimal(str(price_prec)) > 0:
                    tick_size = Decimal(str(price_prec))

                min_notional = (
                    Decimal(str(cost_min))
                    if cost_min is not None
                    else self.settings.MIN_NOTIONAL
                )
                return {
                    "step_size": step_size,
                    "tick_size": tick_size,
                    "min_notional": min_notional,
                }

        return {
            "step_size": self.settings.STEP_SIZE,
            "tick_size": self.settings.TICK_SIZE,
            "min_notional": self.settings.MIN_NOTIONAL,
        }

    def _ensure_paper_balance(self, currency: str) -> None:
        """Ensure currency balance record exists in paper wallet."""
        if currency not in self._paper_balances:
            self._paper_balances[currency] = Balance(
                currency=currency,
                free=Decimal("0.0"),
                used=Decimal("0.0"),
                total=Decimal("0.0"),
            )

    def _get_client(self) -> Any:
        if self._client is None:
            exchange_id = (self.settings.EXCHANGE or "bybit").lower()
            if not hasattr(ccxt, exchange_id):
                raise ExchangeServiceError(
                    f"Unsupported exchange '{exchange_id}'. Valid options: "
                    f"bybit, binance, etc."
                )
            exchange_class = getattr(ccxt, exchange_id)
            config: dict[str, Any] = {
                "enableRateLimit": True,
                "options": {
                    "defaultType": "spot",
                },
            }
            # Pass credentials in live mode or when enabled for dry-run
            if self.settings.API_KEY and (
                not self.settings.DRY_RUN
                or self.settings.PASS_CREDENTIALS_IN_DRY_RUN
            ):
                config["apiKey"] = self.settings.API_KEY
                config["secret"] = self.settings.API_SECRET
            if self.settings.SOCKS5_PROXY:
                config["socksProxy"] = self.settings.SOCKS5_PROXY
                logger.info(
                    "Using SOCKS5 proxy for exchange: %s",
                    self.settings.SOCKS5_PROXY,
                )
            self._client = exchange_class(config)
            if self.settings.SANDBOX_MODE:
                self._client.set_sandbox_mode(True)
        return self._client

    async def close(self) -> None:
        """Close exchange client connection."""
        if self._client is not None:
            await self._client.close()
            self._client = None

    async def withdraw(self, *args: Any, **kwargs: Any) -> None:
        """Enforce strict security: withdrawals are permanently prohibited."""
        logger.critical(
            "SECURITY ALERT: Attempted withdrawal call blocked strictly."
        )
        raise SecurityViolationError(
            "Withdrawals are strictly forbidden and blocked by security policy"
        )

    async def fetch_ticker(self, symbol: str | None = None) -> Ticker:
        """Fetch current market ticker."""
        sym = symbol or self.settings.SYMBOL
        client = self._get_client()

        for attempt in range(3):
            try:
                raw = await client.fetch_ticker(sym)
                last_price = Decimal(str(raw["last"]))
                bid_price = Decimal(str(raw.get("bid") or raw["last"]))
                ask_price = Decimal(str(raw.get("ask") or raw["last"]))
                ts = int(raw.get("timestamp") or 0)
                ticker = Ticker(
                    symbol=sym,
                    bid=bid_price,
                    ask=ask_price,
                    last=last_price,
                    timestamp=ts,
                )
                self._last_ticker = ticker
                self._initialize_paper_base_balance_if_needed(last_price, sym)
                return ticker
            except ccxt.RateLimitExceeded:
                wait_time = 0.5 * (2**attempt)
                logger.warning(
                    "Rate limit exceeded (429). Retrying in %.2fs", wait_time
                )
                await asyncio.sleep(wait_time)
            except Exception as exc:
                if attempt == 2:
                    if self._dry_run and self._last_ticker is not None:
                        logger.warning(
                            "Network failure, fallback to cached ticker: %s",
                            exc,
                        )
                        return self._last_ticker
                    raise ExchangeServiceError(
                        f"Failed to fetch ticker for {sym}: {exc}"
                    ) from exc
                await asyncio.sleep(0.2)

        raise ExchangeServiceError(f"Failed to fetch ticker for {sym}")

    def _initialize_paper_base_balance_if_needed(
        self, price: Decimal, symbol: str | None = None
    ) -> None:
        """Initialize paper base currency allocation if balance is zero."""
        if not self._enable_legacy_paper_base_init:
            return
        sym = symbol or self.settings.SYMBOL
        base = sym.split("/")[0] if "/" in sym else self.settings.BASE_CURRENCY
        self._ensure_paper_balance(base)
        base_bal = self._paper_balances[base]
        if base_bal.total == Decimal("0.0") and price > Decimal("0.0"):
            rules = self.get_symbol_rules(sym)
            half_quote = self.settings.STARTING_BALANCE_USD / Decimal("2")
            base_amount = quantize_down(half_quote / price, rules["step_size"])
            self._paper_balances[base] = Balance(
                currency=base,
                free=base_amount,
                used=Decimal("0.0"),
                total=base_amount,
            )

    async def fetch_balances(
        self, force_real: bool = False
    ) -> dict[str, Balance]:
        """Fetch free and used balances for all wallet assets."""
        if self._dry_run and not force_real:
            return {k: v.model_copy() for k, v in self._paper_balances.items()}

        client = self._get_client()
        try:
            try:
                raw = await client.fetch_balance()
            except Exception as bal_exc:
                if (
                    self.settings.EXCHANGE or ""
                ).lower() == "bybit" and "10005" in str(bal_exc):
                    raw = await self._fetch_bybit_unified_coins_balance(client)
                else:
                    raise
            result: dict[str, Balance] = {}
            total_map = (
                raw.get("total", {})
                if isinstance(raw.get("total"), dict)
                else {}
            )
            free_map = (
                raw.get("free", {})
                if isinstance(raw.get("free"), dict)
                else {}
            )
            used_map = (
                raw.get("used", {})
                if isinstance(raw.get("used"), dict)
                else {}
            )
            dict_assets = {
                k
                for k, v in raw.items()
                if isinstance(v, dict) and ("free" in v or "total" in v)
            }
            all_assets = (
                set(total_map.keys())
                | set(free_map.keys())
                | dict_assets
                | {self.settings.BASE_CURRENCY, self.settings.QUOTE_CURRENCY}
            )
            for asset in all_assets:
                asset_data = (
                    raw.get(asset, {})
                    if isinstance(raw.get(asset), dict)
                    else {}
                )
                free_raw = asset_data.get("free")
                if free_raw is None:
                    free_raw = free_map.get(asset, "0.0")
                used_raw = asset_data.get("used")
                if used_raw is None:
                    used_raw = used_map.get(asset, "0.0")
                total_raw = asset_data.get("total")
                if total_raw is None:
                    total_raw = total_map.get(asset, "0.0")

                free = Decimal(str(free_raw or "0.0"))
                used = Decimal(str(used_raw or "0.0"))
                total = Decimal(str(total_raw or "0.0"))
                if total > Decimal("0.0") or asset in (
                    self.settings.BASE_CURRENCY,
                    self.settings.QUOTE_CURRENCY,
                ):
                    result[asset] = Balance(
                        currency=asset,
                        free=free,
                        used=used,
                        total=total,
                    )
            return result
        except Exception as exc:
            if self._dry_run:
                logger.warning(
                    "Failed to fetch balances from exchange (%s). "
                    "Falling back to paper balances in dry-run mode.",
                    exc,
                )
                return {
                    k: v.model_copy() for k, v in self._paper_balances.items()
                }
            raise ExchangeServiceError(
                f"Failed to fetch balances: {exc}"
            ) from exc

    async def _fetch_bybit_unified_coins_balance(
        self, client: Any
    ) -> dict[str, dict[str, str]]:
        """Fallback to Bybit V5 query-account-coins-balance for UTA keys."""
        coins: list[str] = []
        seen: set[str] = set()
        for sym in self.settings.SUPPORTED_SYMBOLS:
            base = sym.split("/")[0].strip()
            if base and base not in seen:
                seen.add(base)
                coins.append(base)
        for extra in (
            self.settings.BASE_CURRENCY,
            self.settings.QUOTE_CURRENCY,
        ):
            if extra and extra not in seen:
                seen.add(extra)
                coins.append(extra)

        total_map: dict[str, str] = {}
        free_map: dict[str, str] = {}
        used_map: dict[str, str] = {}

        for i in range(0, len(coins), 10):
            batch = ",".join(coins[i : i + 10])
            resp = (
                await client.privateGetV5AssetTransferQueryAccountCoinsBalance(
                    {"accountType": "UNIFIED", "coin": batch}
                )
            )
            for item in resp.get("result", {}).get("balance", []):
                coin = str(item.get("coin", "")).strip()
                if not coin:
                    continue
                total = Decimal(str(item.get("walletBalance") or "0.0"))
                free = Decimal(str(item.get("transferBalance") or "0.0"))
                used = max(Decimal("0.0"), total - free)
                total_map[coin] = str(total)
                free_map[coin] = str(free)
                used_map[coin] = str(used)

        return {"total": total_map, "free": free_map, "used": used_map}

    async def discover_tradeable_balance_assets(
        self, quote_currency: str = "USDT"
    ) -> list[str]:
        """Discover active trading pairs for all non-zero wallet assets."""
        balances = await self.fetch_balances()
        discovered: list[str] = []
        for asset, bal in balances.items():
            if asset.upper() == quote_currency.upper():
                continue
            if bal.total <= Decimal("0.0"):
                continue
            pair = f"{asset.upper()}/{quote_currency.upper()}"
            if pair in DEFAULT_MARKET_RULES:
                discovered.append(pair)
            elif (
                self._client is not None
                and hasattr(self._client, "markets")
                and self._client.markets
            ):
                if pair in self._client.markets:
                    discovered.append(pair)
            else:
                discovered.append(pair)
        return sorted(list(set(discovered)))

    async def create_order(
        self,
        symbol: str,
        side: OrderSide,
        order_type: OrderType,
        amount: Decimal,
        price: Decimal,
    ) -> Order:
        """Create and submit a spot limit or market order."""
        if self._dry_run:
            return self._execute_paper_order(
                symbol, side, order_type, amount, price
            )

        client = self._get_client()
        try:
            raw = await client.create_order(
                symbol=symbol,
                type=order_type.value,
                side=side.value,
                amount=float(amount),
                price=float(price) if order_type == OrderType.LIMIT else None,
            )
            return Order(
                id=str(raw["id"]),
                symbol=symbol,
                side=side,
                order_type=order_type,
                price=price,
                amount=amount,
                status=_parse_order_status(
                    raw.get("status"), default=OrderStatus.OPEN
                ),
                filled=_to_decimal(raw.get("filled"), Decimal("0.0")),
                remaining=_to_decimal(raw.get("remaining"), amount),
                cost=_to_decimal(raw.get("cost"), Decimal("0.0")),
                fee=Decimal("0.0"),
            )
        except Exception as exc:
            raise ExchangeServiceError(
                f"Failed to create order: {exc}"
            ) from exc

    def _execute_paper_order(
        self,
        symbol: str,
        side: OrderSide,
        order_type: OrderType,
        amount: Decimal,
        price: Decimal,
    ) -> Order:
        """Deterministic in-memory order placement for paper trading."""
        if "/" in symbol:
            base, quote = symbol.split("/")
        else:
            base = self.settings.BASE_CURRENCY
            quote = self.settings.QUOTE_CURRENCY

        self._ensure_paper_balance(base)
        self._ensure_paper_balance(quote)

        rules = self.get_symbol_rules(symbol)
        fee_rate = self.settings.FEE_RATE
        order_id = f"paper-{uuid.uuid4().hex[:8]}"

        if side == OrderSide.BUY:
            required_quote = price * amount
            if self._paper_balances[quote].free < required_quote:
                raise ExchangeServiceError(
                    f"Insufficient {quote} balance: "
                    f"have {self._paper_balances[quote].free}, "
                    f"need {required_quote}"
                )
            if order_type == OrderType.MARKET:
                fee = quantize_down(amount * fee_rate, rules["step_size"])
                received_base = amount - fee
                self._paper_balances[quote].free -= required_quote
                self._paper_balances[quote].total -= required_quote
                self._paper_balances[base].free += received_base
                self._paper_balances[base].total += received_base
                order = Order(
                    id=order_id,
                    symbol=symbol,
                    side=side,
                    order_type=order_type,
                    price=price,
                    amount=amount,
                    status=OrderStatus.CLOSED,
                    filled=amount,
                    remaining=Decimal("0.0"),
                    cost=required_quote,
                    fee=fee,
                )
                self._paper_orders[order_id] = order
                return order

            self._paper_balances[quote].free -= required_quote
            self._paper_balances[quote].used += required_quote
        else:
            if self._paper_balances[base].free < amount:
                raise ExchangeServiceError(
                    f"Insufficient {base} balance: "
                    f"have {self._paper_balances[base].free}, "
                    f"need {amount}"
                )
            if order_type == OrderType.MARKET:
                cost = price * amount
                fee = quantize_down(cost * fee_rate, rules["tick_size"])
                received_quote = cost - fee
                self._paper_balances[base].free -= amount
                self._paper_balances[base].total -= amount
                self._paper_balances[quote].free += received_quote
                self._paper_balances[quote].total += received_quote
                order = Order(
                    id=order_id,
                    symbol=symbol,
                    side=side,
                    order_type=order_type,
                    price=price,
                    amount=amount,
                    status=OrderStatus.CLOSED,
                    filled=amount,
                    remaining=Decimal("0.0"),
                    cost=cost,
                    fee=fee,
                )
                self._paper_orders[order_id] = order
                return order

            self._paper_balances[base].free -= amount
            self._paper_balances[base].used += amount

        order = Order(
            id=order_id,
            symbol=symbol,
            side=side,
            order_type=order_type,
            price=price,
            amount=amount,
            status=OrderStatus.OPEN,
            filled=Decimal("0.0"),
            remaining=amount,
            cost=Decimal("0.0"),
            fee=Decimal("0.0"),
        )
        self._paper_orders[order_id] = order
        return order

    async def cancel_order(self, order_id: str, symbol: str) -> Order:
        """Cancel an open spot order."""
        if self._dry_run:
            if order_id not in self._paper_orders:
                raise ExchangeServiceError(f"Order {order_id} not found")
            order = self._paper_orders[order_id]
            if order.status != OrderStatus.OPEN:
                return order

            if "/" in symbol:
                base, quote = symbol.split("/")
            else:
                base = self.settings.BASE_CURRENCY
                quote = self.settings.QUOTE_CURRENCY

            self._ensure_paper_balance(base)
            self._ensure_paper_balance(quote)

            if order.side == OrderSide.BUY:
                refund = order.price * (order.amount - order.filled)
                self._paper_balances[quote].used -= refund
                self._paper_balances[quote].free += refund
            else:
                refund = order.amount - order.filled
                self._paper_balances[base].used -= refund
                self._paper_balances[base].free += refund

            order.status = OrderStatus.CANCELED
            return order

        client = self._get_client()
        try:
            raw = await client.cancel_order(order_id, symbol)
            raw_side = raw.get("side")
            raw_type = raw.get("type")
            return Order(
                id=str(raw.get("id") or order_id),
                symbol=symbol,
                side=(
                    OrderSide(str(raw_side).lower())
                    if raw_side
                    else OrderSide.BUY
                ),
                order_type=(
                    OrderType(str(raw_type).lower())
                    if raw_type
                    else OrderType.LIMIT
                ),
                price=_to_decimal(raw.get("price"), Decimal("0.0")),
                amount=_to_decimal(raw.get("amount"), Decimal("0.0")),
                status=OrderStatus.CANCELED,
                filled=_to_decimal(raw.get("filled"), Decimal("0.0")),
                remaining=_to_decimal(raw.get("remaining"), Decimal("0.0")),
                cost=_to_decimal(raw.get("cost"), Decimal("0.0")),
                fee=Decimal("0.0"),
            )
        except Exception as exc:
            raise ExchangeServiceError(
                f"Failed to cancel order {order_id}: {exc}"
            ) from exc

    async def fetch_open_orders(
        self, symbol: str | None = None
    ) -> list[Order]:
        """Fetch list of active open orders."""
        if self._dry_run:
            if symbol is None:
                return [
                    o
                    for o in self._paper_orders.values()
                    if o.status == OrderStatus.OPEN
                ]
            return [
                o
                for o in self._paper_orders.values()
                if o.symbol == symbol and o.status == OrderStatus.OPEN
            ]

        client = self._get_client()
        try:
            if symbol is not None:
                raw_orders = await client.fetch_open_orders(symbol)
            else:
                raw_orders = await client.fetch_open_orders()

            orders: list[Order] = []
            for raw in raw_orders:
                raw_amount = _to_decimal(raw.get("amount"), Decimal("0.0"))
                raw_side = raw.get("side")
                raw_type = raw.get("type")
                orders.append(
                    Order(
                        id=str(raw["id"]),
                        symbol=str(
                            raw.get("symbol") or symbol or self.settings.SYMBOL
                        ),
                        side=(
                            OrderSide(str(raw_side).lower())
                            if raw_side
                            else OrderSide.BUY
                        ),
                        order_type=(
                            OrderType(str(raw_type).lower())
                            if raw_type
                            else OrderType.LIMIT
                        ),
                        price=_to_decimal(raw.get("price"), Decimal("0.0")),
                        amount=raw_amount,
                        status=_parse_order_status(
                            raw.get("status"), default=OrderStatus.OPEN
                        ),
                        filled=_to_decimal(raw.get("filled"), Decimal("0.0")),
                        remaining=_to_decimal(
                            raw.get("remaining"), raw_amount
                        ),
                        cost=_to_decimal(raw.get("cost"), Decimal("0.0")),
                        fee=Decimal("0.0"),
                    )
                )
            return orders
        except Exception as exc:
            raise ExchangeServiceError(
                f"Failed to fetch open orders: {exc}"
            ) from exc

    async def fetch_order(self, order_id: str, symbol: str) -> Order | None:
        """Fetch a single order's latest state from the exchange."""
        if self._dry_run:
            return self._paper_orders.get(order_id)

        client = self._get_client()
        try:
            raw = await client.fetch_order(order_id, symbol)
            status = _parse_order_status(
                raw.get("status"), default=OrderStatus.OPEN
            )
            avg_or_price = raw.get("average") or raw.get("price")
            amount = _to_decimal(raw.get("amount"), Decimal("0.0"))
            fee_obj = raw.get("fee")
            fee_cost = (
                _to_decimal(fee_obj.get("cost"), Decimal("0.0"))
                if isinstance(fee_obj, dict)
                else Decimal("0.0")
            )
            raw_side = raw.get("side")
            raw_type = raw.get("type")
            return Order(
                id=str(raw["id"]),
                symbol=str(raw.get("symbol") or symbol),
                side=(
                    OrderSide(str(raw_side).lower())
                    if raw_side
                    else OrderSide.BUY
                ),
                order_type=(
                    OrderType(str(raw_type).lower())
                    if raw_type
                    else OrderType.LIMIT
                ),
                price=_to_decimal(avg_or_price, Decimal("0.0")),
                amount=amount,
                status=status,
                filled=_to_decimal(raw.get("filled"), Decimal("0.0")),
                remaining=_to_decimal(raw.get("remaining"), amount),
                cost=_to_decimal(raw.get("cost"), Decimal("0.0")),
                fee=fee_cost,
            )
        except Exception as exc:
            logger.warning(
                "Could not fetch order %s for %s: %s",
                order_id,
                symbol,
                exc,
            )
            return None

    def match_paper_orders(
        self, current_price: Decimal, symbol: str | None = None
    ) -> list[Order]:
        """Simulate order matching for dry-run trading based on price."""
        if not self._dry_run:
            return []

        filled_orders: list[Order] = []
        fee_rate = self.settings.FEE_RATE

        for order in list(self._paper_orders.values()):
            if order.status != OrderStatus.OPEN:
                continue
            if symbol is not None and order.symbol != symbol:
                continue

            if "/" in order.symbol:
                base, quote = order.symbol.split("/")
            else:
                base = self.settings.BASE_CURRENCY
                quote = self.settings.QUOTE_CURRENCY

            self._ensure_paper_balance(base)
            self._ensure_paper_balance(quote)

            rules = self.get_symbol_rules(order.symbol)

            # Buy order fills if current price <= order price
            if order.side == OrderSide.BUY and current_price <= order.price:
                cost = order.price * order.amount
                fee = quantize_down(
                    order.amount * fee_rate, rules["step_size"]
                )
                received_base = order.amount - fee

                self._paper_balances[quote].used -= cost
                self._paper_balances[quote].total -= cost
                self._paper_balances[base].free += received_base
                self._paper_balances[base].total += received_base

                order.status = OrderStatus.CLOSED
                order.filled = order.amount
                order.remaining = Decimal("0.0")
                order.cost = cost
                order.fee = fee
                filled_orders.append(order)

            # Sell order fills if current price >= order price
            elif order.side == OrderSide.SELL and current_price >= order.price:
                cost = order.price * order.amount
                fee = quantize_down(cost * fee_rate, rules["tick_size"])
                received_quote = cost - fee

                self._paper_balances[base].used -= order.amount
                self._paper_balances[base].total -= order.amount
                self._paper_balances[quote].free += received_quote
                self._paper_balances[quote].total += received_quote

                order.status = OrderStatus.CLOSED
                order.filled = order.amount
                order.remaining = Decimal("0.0")
                order.cost = cost
                order.fee = fee
                filled_orders.append(order)

        return filled_orders

    async def fetch_market_stats(self, symbol: str) -> dict[str, Decimal]:
        """Fetch 24h market stats for coin ranking and intelligence."""
        client = self._get_client()
        try:
            raw = await client.fetch_ticker(symbol)
            last = Decimal(str(raw.get("last") or "1.0"))
            high = Decimal(str(raw.get("high") or str(last * Decimal("1.02"))))
            low = Decimal(str(raw.get("low") or str(last * Decimal("0.98"))))
            pct_raw = Decimal(str(raw.get("percentage") or "0.0"))
            vol_raw = Decimal(
                str(
                    raw.get("quoteVolume") or raw.get("baseVolume") or "100000"
                )
            )

            volatility = Decimal("0.0")
            if low > Decimal("0"):
                volatility = ((high - low) / low * Decimal("100.0")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )

            return {
                "last_price": last,
                "volume_24h_usd": vol_raw.quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
                "price_change_24h_pct": pct_raw.quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
                "volatility_24h_pct": volatility,
            }
        except Exception as exc:
            logger.warning("Could not fetch stats for %s: %s", symbol, exc)
            return {
                "last_price": Decimal("0.0"),
                "volume_24h_usd": Decimal("0.00"),
                "price_change_24h_pct": Decimal("0.00"),
                "volatility_24h_pct": Decimal("0.00"),
            }

    async def fetch_daily_closes(
        self, symbol: str = "BTC/USDT", limit: int = 205
    ) -> list[Decimal]:
        """Fetch daily closes ordered oldest -> newest for MA regime."""
        client = self._get_client()
        try:
            raw = await client.fetch_ohlcv(symbol, timeframe="1d", limit=limit)
            if not isinstance(raw, list):
                return []
            ordered = sorted(
                (
                    row
                    for row in raw
                    if isinstance(row, (list, tuple)) and len(row) >= 5
                ),
                key=lambda r: int(r[0]),
            )
            closes: list[Decimal] = []
            for row in ordered:
                val = Decimal(str(row[4]))
                if val > Decimal("0"):
                    closes.append(val)
            return closes
        except Exception as exc:
            logger.warning(
                "Could not fetch daily closes for %s: %s", symbol, exc
            )
            return []
