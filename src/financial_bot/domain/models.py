"""Domain models and value objects for the trading bot."""

from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class OrderSide(StrEnum):
    """Trading order side."""

    BUY = "buy"
    SELL = "sell"


class OrderStatus(StrEnum):
    """Trading order lifecycle status."""

    OPEN = "open"
    CLOSED = "closed"
    CANCELED = "canceled"


class OrderType(StrEnum):
    """Trading order execution type."""

    LIMIT = "limit"
    MARKET = "market"


class SentimentClassification(StrEnum):
    """Macro crypto market sentiment classification."""

    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


class RiskLevel(StrEnum):
    """Macro risk evaluation level."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class Balance(BaseModel):
    """Account balance details for a specific asset."""

    model_config = ConfigDict(extra="forbid")

    currency: str
    free: Decimal = Field(default_factory=lambda: Decimal("0.0"))
    used: Decimal = Field(default_factory=lambda: Decimal("0.0"))
    total: Decimal = Field(default_factory=lambda: Decimal("0.0"))


class Ticker(BaseModel):
    """Market price ticker snapshot."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    bid: Decimal
    ask: Decimal
    last: Decimal
    timestamp: int


class MarketTickerSummary(BaseModel):
    """Aggregated market ticker with 24h performance metrics."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    bid: Decimal
    ask: Decimal
    last: Decimal
    price_change_24h_pct: Decimal = Field(default=Decimal("0.0"))
    volume_24h_usd: Decimal = Field(default=Decimal("0.0"))
    volatility_24h_pct: Decimal = Field(default=Decimal("0.0"))


class Order(BaseModel):
    """Spot order model."""

    model_config = ConfigDict(extra="forbid")

    id: str
    symbol: str
    side: OrderSide
    order_type: OrderType
    price: Decimal
    amount: Decimal
    status: OrderStatus
    filled: Decimal = Field(default_factory=lambda: Decimal("0.0"))
    remaining: Decimal = Field(default_factory=lambda: Decimal("0.0"))
    cost: Decimal = Field(default_factory=lambda: Decimal("0.0"))
    fee: Decimal = Field(default_factory=lambda: Decimal("0.0"))


class GridLevel(BaseModel):
    """Represents a discrete grid trading level."""

    model_config = ConfigDict(extra="forbid")

    index: int
    symbol: str = "LTC/USDT"
    buy_price: Decimal
    sell_price: Decimal
    qty: Decimal
    active_order_id: str | None = None


class SentimentResult(BaseModel):
    """Structured output for market news sentiment and risk guard."""

    model_config = ConfigDict(extra="forbid")

    sentiment: SentimentClassification
    risk_level: RiskLevel
    score: Decimal = Field(
        description="Sentiment score normalized between -1.00 and 1.00"
    )
    reasoning: str
    confidence: Decimal = Field(
        default=Decimal("1.00"),
        description="Normalized model confidence between 0.00 and 1.00",
    )


class AllocationMode(StrEnum):
    """Portfolio capital allocation strategy mode."""

    MANUAL = "manual"
    AUTONOMOUS = "autonomous"
    HYBRID = "hybrid"


class AllocationType(StrEnum):
    """Manual allocation unit type."""

    USD = "usd"
    PERCENTAGE = "percentage"


class AssetAllocation(BaseModel):
    """Capital allocation assignment for a trading asset."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    allocated_usd: Decimal = Field(default_factory=lambda: Decimal("0.0"))
    manual_amount: Decimal | None = None
    manual_percentage: Decimal | None = None
    is_manual: bool = False
    is_active: bool = True


class CoinEvaluation(BaseModel):
    """Evaluated technical and sentiment metrics for a crypto asset."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    score: Decimal
    sentiment: SentimentClassification
    volatility_24h_pct: Decimal
    volume_24h_usd: Decimal
    price_change_24h_pct: Decimal
    last_price: Decimal
    recommended_allocation_pct: Decimal
    reasoning: str


class CoinRankingResult(BaseModel):
    """Structured result of multi-asset intelligence and scoring."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str
    mode: AllocationMode
    rankings: list[CoinEvaluation]
    active_allocations: list[AssetAllocation]


class BotState(BaseModel):
    """Runtime status of the trading bot and portfolio."""

    model_config = ConfigDict(extra="forbid")

    is_running: bool
    dry_run: bool
    symbol: str
    total_equity_usd: Decimal
    realized_pnl: Decimal
    starting_capital_usd: Decimal = Field(
        default_factory=lambda: Decimal("0.00")
    )
    net_profit_usd: Decimal = Field(default_factory=lambda: Decimal("0.00"))
    roi_pct: Decimal = Field(default_factory=lambda: Decimal("0.00"))
    unrealized_pnl: Decimal = Field(default_factory=lambda: Decimal("0.00"))
    open_orders_count: int
    last_heartbeat: str
    active_symbols: list[str] = Field(default_factory=list)
    allocations: list[AssetAllocation] = Field(default_factory=list)
    ma_regime_exposure: Decimal = Field(
        default_factory=lambda: Decimal("1.0000")
    )


class TradeRecord(BaseModel):
    """Record of a completed grid trade round."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str
    symbol: str
    buy_price: Decimal
    sell_price: Decimal
    amount: Decimal
    pnl: Decimal
    fee: Decimal


class AuditLogEntry(BaseModel):
    """Structured audit log entry for operations and risk tracking."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str
    action: str
    inputs: dict[str, Any]
    metrics: dict[str, Any]
    execution_status: str
    order_id: str | None = None


class EquitySnapshot(BaseModel):
    """Timestamped snapshot of portfolio equity and PnL."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str
    total_equity_usd: Decimal
    realized_pnl: Decimal
    free_usdt: Decimal


class GridLadderData(BaseModel):
    """Grid order level depth and price proximity for a symbol."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    current_price: Decimal
    lower_bound: Decimal
    upper_bound: Decimal
    buy_orders: list[Decimal]
    sell_orders: list[Decimal]
    next_buy_distance_pct: Decimal | None = None
    next_sell_distance_pct: Decimal | None = None


class PortfolioAnalytics(BaseModel):
    """Consolidated analytics dataset for dashboard visualization."""

    model_config = ConfigDict(extra="forbid")

    total_equity_usd: Decimal
    realized_pnl: Decimal
    unallocated_usdt: Decimal
    allocation_labels: list[str]
    allocation_values: list[Decimal]
    allocation_percentages: list[Decimal]
    allocation_colors: list[str]
    equity_timestamps: list[str]
    equity_values: list[Decimal]
    cumulative_pnl_values: list[Decimal]
    grid_ladders: list[GridLadderData]
