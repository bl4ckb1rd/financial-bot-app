"""Application configuration loaded from environment variables."""

from decimal import Decimal
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Trading bot configuration settings."""

    model_config = SettingsConfigDict(
        env_prefix="BOT_",
        env_file=".env",
        extra="ignore",
    )

    API_KEY: str = Field(default="", description="Exchange API key")
    API_SECRET: str = Field(default="", description="Exchange API secret")
    EXCHANGE: str = Field(
        default="bybit",
        description="Exchange name (e.g. bybit, binance)",
    )
    SYMBOL: str = Field(default="LTC/USDT", description="Default pair")
    BASE_CURRENCY: str = Field(default="LTC", description="Base asset")
    QUOTE_CURRENCY: str = Field(default="USDT", description="Quote asset")
    SOCKS5_PROXY: str = Field(
        default="",
        description="Optional SOCKS5 proxy URL for exchange requests (e.g. socks5://127.0.0.1:1080)",
    )

    SUPPORTED_SYMBOLS: list[str] = Field(
        default_factory=lambda: [
            "LTC/USDT",
            "BTC/USDT",
            "ETH/USDT",
            "SOL/USDT",
            "BNB/USDT",
            "XRP/USDT",
        ],
        description="Supported spot pairs for multi-crypto portfolio",
    )
    DEFAULT_ALLOCATION_MODE: str = Field(
        default="hybrid",
        description="Allocation mode: manual, autonomous, or hybrid",
    )
    MAX_ACTIVE_COINS: int = Field(
        default=2,
        description="Maximum concurrent active traded coins",
    )
    MIN_COIN_ALLOCATION_USD: Decimal = Field(
        default=Decimal("25.00"),
        description="Minimum USD capital required to deploy a coin grid",
    )
    DYNAMIC_GRID_SPREAD_PCT: Decimal = Field(
        default=Decimal("0.05"),
        description="Relative price spread (+/- %) for dynamic grid bounds",
    )
    ENABLE_BALANCED_GRID_INIT: bool = Field(
        default=True,
        description=(
            "Seed base inventory via market buy on grid startup so upper "
            "SELL levels are placed immediately"
        ),
    )
    GRID_RECENTER_DRIFT_PCT: Decimal = Field(
        default=Decimal("0.03"),
        description=(
            "Relative drift threshold outside grid bounds for dynamic "
            "re-centering (e.g. 0.03 = 3%)"
        ),
    )
    COIN_EVALUATION_INTERVAL_MINUTES: int = Field(
        default=15,
        description="Interval in minutes between autonomous AI rankings",
    )

    STARTING_BALANCE_USD: Decimal = Field(
        default=Decimal("100.00"),
        description="Starting initial USD balance",
    )
    DRY_RUN: bool = Field(
        default=True,
        description="Dry-run/paper-trading mode flag",
    )
    TRADING_MODE: str = Field(
        default="paper",
        description="Execution mode guardrail: paper, testnet, or live",
    )
    PASS_CREDENTIALS_IN_DRY_RUN: bool = Field(
        default=False,
        description="Pass exchange API credentials even when DRY_RUN is True",
    )
    SANDBOX_MODE: bool = Field(
        default=True,
        description="CCXT exchange sandbox mode flag",
    )

    # --- Altcoin Breakout Scanner & Probability Engine ---
    BREAKOUT_SCANNER_ENABLED: bool = Field(
        default=False,
        description="Enable periodic background altcoin breakout scanning",
    )
    BYBIT_PUBLIC_API_BASE_URL: str = Field(
        default="https://api.bybit.com",
        description="Bybit API v5 base URL for public market data",
    )
    BREAKOUT_SCAN_INTERVAL_SECONDS: int = Field(
        default=300,
        description="Seconds between automatic altcoin breakout scans",
    )
    BREAKOUT_CANDIDATE_LIMIT: int = Field(
        default=25,
        description="Max Stage-2 altcoin pairs fetched per scan cycle",
    )
    BREAKOUT_MIN_TURNOVER_24H_USD: Decimal = Field(
        default=Decimal("5000000.00"),
        description="Minimum 24h spot USDT turnover for universe inclusion",
    )
    BREAKOUT_MAX_SPREAD_BPS: Decimal = Field(
        default=Decimal("35.0"),
        description="Maximum top-of-book bid-ask spread in basis points",
    )
    BREAKOUT_MAX_SLIPPAGE_BPS: Decimal = Field(
        default=Decimal("40.0"),
        description="Maximum estimated entry slippage in basis points",
    )
    BREAKOUT_PROBABILITY_THRESHOLD: Decimal = Field(
        default=Decimal("0.72"),
        description="Minimum calibrated breakout probability to enter",
    )
    BREAKOUT_MIN_TRIGGER_IBS: Decimal = Field(
        default=Decimal("0.75"),
        description="Minimum trigger-candle IBS (close-low)/(high-low)",
    )
    BREAKOUT_CATALYST_ENABLED: bool = Field(
        default=True,
        description="Enable Stage-2 social, news, and on-chain catalyst gate",
    )
    BREAKOUT_STAGE1_MIN_PROBABILITY: Decimal = Field(
        default=Decimal("0.55"),
        description="Stage-1 math probability floor to trigger Stage-2 check",
    )
    BREAKOUT_MAX_CATALYST_BOOST: Decimal = Field(
        default=Decimal("0.12"),
        description="Max positive probability boost from Stage-2 catalyst",
    )
    BREAKOUT_CATALYST_MIN_BOOST_CONFIDENCE: Decimal = Field(
        default=Decimal("0.55"),
        description="Min Decisions API confidence [0, 1] required for boost",
    )
    BREAKOUT_CATALYST_MIN_BOOST_SCORE: Decimal = Field(
        default=Decimal("0.35"),
        description="Min normalized rubric score [-1, 1] required for boost",
    )
    BREAKOUT_REQUIRE_CATALYST_IN_BEAR: bool = Field(
        default=True,
        description="Require catalyst verdict=boost when BTC 3-MA regime=0%",
    )
    BREAKOUT_BEAR_BYPASS_MIN_PROBABILITY: Decimal = Field(
        default=Decimal("0.72"),
        description="Min non-vetoed probability allowed in BTC 0% bear regime",
    )
    BREAKOUT_BEAR_BYPASS_MIN_CATALYST_SCORE: Decimal = Field(
        default=Decimal("0.00"),
        description="Min catalyst score for neutral bear-regime bypass",
    )
    BREAKOUT_BEAR_BYPASS_SIZE_MULTIPLIER: Decimal = Field(
        default=Decimal("0.50"),
        description="Position size multiplier for neutral bear-regime entries",
    )
    GRID_MA_REGIME_ENABLED: bool = Field(
        default=True,
        description="Scale spot grid capital by 50/150/200 daily MA regime",
    )
    GRID_MA_REGIME_SYMBOL: str = Field(
        default="BTC/USDT",
        description="Benchmark pair used for 50/150/200 daily MA regime",
    )
    BREAKOUT_CAPITAL_ALLOCATION_USD: Decimal = Field(
        default=Decimal("100.00"),
        description="Dedicated capital budget for altcoin breakout trades",
    )
    BREAKOUT_MAX_SINGLE_POSITION_USD: Decimal = Field(
        default=Decimal("40.00"),
        description="Maximum USD notional per single breakout position",
    )
    BREAKOUT_RISK_PER_TRADE_PCT: Decimal = Field(
        default=Decimal("0.02"),
        description="Max fraction of breakout capital risked per trade",
    )
    BREAKOUT_MAX_CONCURRENT_POSITIONS: int = Field(
        default=3,
        description="Hard limit on concurrent open altcoin positions",
    )
    BREAKOUT_MAX_DAILY_DRAWDOWN_PCT: Decimal = Field(
        default=Decimal("0.05"),
        description="Hard daily drawdown circuit breaker (fraction)",
    )
    BREAKOUT_COOLDOWN_MINUTES: int = Field(
        default=240,
        description="Per-symbol cooldown in minutes after stop-out",
    )

    GRID_NUM_LEVELS: int = Field(
        default=5,
        description="Number of grid levels",
    )
    GRID_LOWER_PRICE: Decimal = Field(
        default=Decimal("60.00"),
        description="Default grid lower bound price",
    )
    GRID_UPPER_PRICE: Decimal = Field(
        default=Decimal("80.00"),
        description="Default grid upper bound price",
    )
    MIN_NOTIONAL: Decimal = Field(
        default=Decimal("5.00"),
        description="Minimum order notional value in quote currency",
    )
    STEP_SIZE: Decimal = Field(
        default=Decimal("0.001"),
        description="Exchange order quantity step size",
    )
    TICK_SIZE: Decimal = Field(
        default=Decimal("0.01"),
        description="Exchange order price tick size",
    )
    FEE_RATE: Decimal = Field(
        default=Decimal("0.001"),
        description="Exchange taker/maker fee rate (0.1%)",
    )

    NEWS_FEED_URL: str = Field(
        default="https://cointelegraph.com/rss",
        description="Primary macro crypto news feed endpoint",
    )
    RSS_FEEDS: list[str] = Field(
        default_factory=lambda: [
            "https://cointelegraph.com/rss",
            "https://cryptoslate.com/feed/",
            "https://decrypt.co/feed",
        ],
        description="List of free public crypto news RSS feed endpoints",
    )

    OPENAI_API_KEY: str = Field(
        default="",
        description="OpenAI API key for LLM evaluation",
    )
    LLM_PROVIDER: Literal["chat", "decisions"] = Field(
        default="chat",
        description=(
            "OpenAI backend: 'chat' (LangChain ChatOpenAI) or "
            "'decisions' (POST /v1/decisions with gpt-6-luna)"
        ),
    )
    CATALYST_LLM_PROVIDER: Literal["inherit", "chat", "decisions"] = Field(
        default="inherit",
        description=(
            "Stage-2 catalyst backend override: 'inherit' (uses LLM_PROVIDER),"
            " 'chat', or 'decisions'"
        ),
    )
    LLM_MODEL: str = Field(
        default="gpt-4o-mini",
        description="Language model for chat-based sentiment/asset scoring",
    )
    DECISIONS_API_BASE_URL: str = Field(
        default="https://api.openai.com/v1",
        description="Base URL for OpenAI Decisions API (POST /decisions)",
    )

    POLL_INTERVAL_SECONDS: int = Field(
        default=5,
        description="Trading engine poll interval in seconds",
    )
    SENTIMENT_INTERVAL_SECONDS: int = Field(
        default=300,
        description="Sentiment evaluation interval in seconds",
    )
    EQUITY_SNAPSHOT_INTERVAL_SECONDS: int = Field(
        default=300,
        description="Minimum seconds between periodic equity snapshot writes",
    )

    DB_PATH: str = Field(
        default="data/bot.db",
        description="SQLite database path for state persistence",
    )
    AUDIT_LOG_PATH: str = Field(
        default="logs/audit.jsonl",
        description="JSONL audit log file path",
    )


def get_settings() -> Settings:
    """Return application settings instance."""
    return Settings()
