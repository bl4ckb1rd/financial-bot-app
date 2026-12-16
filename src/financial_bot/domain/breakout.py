"""Domain models for the Altcoin Breakout Scanner & Probability Engine."""

from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class TradingMode(StrEnum):
    """Execution safety mode enforced across breakout trading."""

    PAPER = "paper"
    TESTNET = "testnet"
    LIVE = "live"


class Candle(BaseModel):
    """OHLCV candlestick bar using strict Decimal values."""

    model_config = ConfigDict(extra="forbid")

    timestamp: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    turnover: Decimal = Field(default=Decimal("0"))


class OrderBookLevel(BaseModel):
    """Single price level on the orderbook."""

    model_config = ConfigDict(extra="forbid")

    price: Decimal
    size: Decimal


class OrderBookSnapshot(BaseModel):
    """Top-N orderbook depth snapshot."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    bids: list[OrderBookLevel] = Field(default_factory=list)
    asks: list[OrderBookLevel] = Field(default_factory=list)
    timestamp: int = 0


class TradeTick(BaseModel):
    """Public spot trade print used for taker volume delta."""

    model_config = ConfigDict(extra="forbid")

    price: Decimal
    size: Decimal
    side: str
    timestamp: int


class DerivativesMetrics(BaseModel):
    """Linear perpetual positioning metrics for a spot altcoin."""

    model_config = ConfigDict(extra="forbid")

    has_linear_contract: bool = False
    open_interest: Decimal = Field(default=Decimal("0"))
    open_interest_change_4h_pct: Decimal = Field(default=Decimal("0"))
    funding_rate_raw: Decimal = Field(default=Decimal("0"))
    funding_interval_hours: int = Field(default=8, ge=1)
    funding_rate_8h_equiv: Decimal = Field(default=Decimal("0"))
    funding_rate_shift_8h: Decimal = Field(default=Decimal("0"))


class UniverseCandidate(BaseModel):
    """Filtered Bybit USDT spot pair eligible for deep breakout scoring."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    exchange_symbol: str
    base_coin: str
    quote_coin: str = "USDT"
    last_price: Decimal
    bid_price: Decimal
    ask_price: Decimal
    spread_bps: Decimal
    turnover_24h_usd: Decimal
    price_change_24h_pct: Decimal
    step_size: Decimal
    tick_size: Decimal
    min_notional: Decimal
    has_linear_contract: bool = False


class SymbolMarketData(BaseModel):
    """Multi-timeframe market and microstructure snapshot for scoring."""

    model_config = ConfigDict(extra="forbid")

    candidate: UniverseCandidate
    klines_15m: list[Candle] = Field(default_factory=list)
    klines_1h: list[Candle] = Field(default_factory=list)
    klines_4h: list[Candle] = Field(default_factory=list)
    orderbook: OrderBookSnapshot | None = None
    recent_trades: list[TradeTick] = Field(default_factory=list)
    derivatives: DerivativesMetrics = Field(default_factory=DerivativesMetrics)


class FeatureBreakdown(BaseModel):
    """Normalized multi-factor breakout features and raw diagnostics."""

    model_config = ConfigDict(extra="forbid")

    squeeze_score: Decimal = Field(
        description="Multi-TF TTM Squeeze intensity & release score [0, 1]"
    )
    atr_contraction: Decimal = Field(
        description="ATR14/ATR50 contraction score [0, 1]"
    )
    breakout_proximity: Decimal = Field(
        description="Donchian 20-bar resistance proximity score [0, 1]"
    )
    rvol_score: Decimal = Field(
        description="Relative volume anomaly score [0, 1]"
    )
    cvd_divergence: Decimal = Field(
        description="Spot CVD accumulation & divergence score [0, 1]"
    )
    orderbook_imbalance: Decimal = Field(
        description="Top-N weighted orderbook bid/ask imbalance [0, 1]"
    )
    oi_surge_score: Decimal = Field(
        description="Linear Open Interest surge score [0, 1]"
    )
    funding_squeeze_score: Decimal = Field(
        description="Dynamic-TWAP funding squeeze bias score [0, 1]"
    )
    rvol_15m: Decimal = Field(default=Decimal("0"))
    rvol_1h: Decimal = Field(default=Decimal("0"))
    ibs_15m: Decimal = Field(default=Decimal("0.5000"))
    ibs_1h: Decimal = Field(default=Decimal("0.5000"))
    atr_1h: Decimal = Field(default=Decimal("0"))
    atr_ratio: Decimal = Field(default=Decimal("1"))
    squeeze_active_15m: bool = False
    squeeze_active_1h: bool = False
    squeeze_active_4h: bool = False
    oi_change_4h_pct: Decimal = Field(default=Decimal("0"))
    funding_rate_8h_equiv: Decimal = Field(default=Decimal("0"))
    has_derivatives: bool = False


class TakeProfitTier(BaseModel):
    """Tiered scale-out take-profit target."""

    model_config = ConfigDict(extra="forbid")

    tier: int
    target_pct: Decimal
    target_price: Decimal
    sell_fraction: Decimal
    filled: bool = False
    filled_at: str | None = None


class CatalystVerdict(StrEnum):
    """Stage-2 off-chart catalyst, social, and on-chain verdict."""

    BOOST = "boost"
    NEUTRAL = "neutral"
    VETO = "veto"


class CatalystAssessment(BaseModel):
    """Structured Stage-2 social, news, and on-chain intelligence result."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    verdict: CatalystVerdict
    catalyst_score: Decimal = Field(
        description="Normalized catalyst score in [-1.00, +1.00]"
    )
    probability_adjustment: Decimal = Field(
        description="Signed adjustment applied to Stage-1 math probability"
    )
    is_trending_coingecko: bool = False
    trending_rank: int | None = None
    trending_categories: list[str] = Field(default_factory=list)
    tvl_usd: Decimal = Field(default=Decimal("0"))
    tvl_change_1d_pct: Decimal = Field(default=Decimal("0"))
    tvl_change_7d_pct: Decimal = Field(default=Decimal("0"))
    protocol_category: str = ""
    bybit_announcements: list[str] = Field(default_factory=list)
    news_headlines: list[str] = Field(default_factory=list)
    community_threads: list[str] = Field(default_factory=list)
    source: str = "deterministic"
    reasoning: str = ""


class BreakoutSignal(BaseModel):
    """Calibrated breakout scoring output for a single altcoin."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str
    symbol: str
    probability: Decimal
    math_probability: Decimal | None = None
    raw_score: Decimal
    feature_breakdown: FeatureBreakdown
    catalyst: CatalystAssessment | None = None
    suggested_entry: Decimal
    stop_loss: Decimal
    take_profit_tiers: list[TakeProfitTier]
    atr_1h: Decimal
    spread_bps: Decimal
    expected_slippage_bps: Decimal
    turnover_24h_usd: Decimal
    is_actionable: bool
    size_multiplier: Decimal = Field(default=Decimal("1.00"))
    rejection_reasons: list[str] = Field(default_factory=list)


class BreakoutPositionStatus(StrEnum):
    """Lifecycle status of an automated breakout trade."""

    OPEN = "open"
    PARTIAL = "partial"
    CLOSED = "closed"


class BreakoutPosition(BaseModel):
    """Tracked breakout trade with tiered TPs and dynamic ATR trailing stop."""

    model_config = ConfigDict(extra="forbid")

    id: str
    symbol: str
    status: BreakoutPositionStatus = BreakoutPositionStatus.OPEN
    trading_mode: TradingMode = TradingMode.PAPER
    entry_price: Decimal
    initial_amount: Decimal
    remaining_amount: Decimal
    entry_notional_usd: Decimal
    probability: Decimal
    atr_at_entry: Decimal
    initial_stop_loss: Decimal
    trailing_stop_loss: Decimal
    highest_price: Decimal
    take_profit_tiers: list[TakeProfitTier] = Field(default_factory=list)
    realized_pnl_usd: Decimal = Field(default=Decimal("0.00"))
    fees_paid_usd: Decimal = Field(default=Decimal("0.00"))
    opened_at: str
    closed_at: str | None = None
    close_reason: str | None = None
    entry_order_id: str | None = None


class BreakoutRiskState(BaseModel):
    """Current status of breakout portfolio risk circuit breakers."""

    model_config = ConfigDict(extra="forbid")

    trading_mode: TradingMode
    dry_run: bool
    active_positions_count: int
    max_concurrent_positions: int
    daily_realized_pnl_usd: Decimal
    daily_drawdown_pct: Decimal
    max_daily_drawdown_pct: Decimal
    drawdown_halted: bool
    cooldowns_active: dict[str, str] = Field(default_factory=dict)


class BreakoutExecutionEvent(BaseModel):
    """Record of an automated breakout entry or exit action."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str
    symbol: str
    action: str
    price: Decimal
    amount: Decimal
    pnl_usd: Decimal = Field(default=Decimal("0.00"))
    reason: str
    order_id: str | None = None


class BreakoutScanSummary(BaseModel):
    """Summary of a full universe scan, scoring, and optional execution."""

    model_config = ConfigDict(extra="forbid")

    timestamp: str
    trading_mode: TradingMode
    universe_size: int
    scored_count: int
    actionable_count: int
    executed_entries: list[BreakoutExecutionEvent] = Field(
        default_factory=list
    )
    signals: list[BreakoutSignal] = Field(default_factory=list)


class BreakoutStatusResponse(BaseModel):
    """Unified telemetry snapshot for the breakout engine API."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    risk_state: BreakoutRiskState
    open_positions: list[BreakoutPosition] = Field(default_factory=list)
    recent_closed_positions: list[BreakoutPosition] = Field(
        default_factory=list
    )
    last_scan_timestamp: str | None = None
    last_signals_count: int = 0
