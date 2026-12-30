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
    PASS_CREDENTIALS_IN_DRY_RUN: bool = Field(
        default=False,
        description="Pass exchange API credentials even when DRY_RUN is True",
    )
    SANDBOX_MODE: bool = Field(
        default=True,
        description="CCXT exchange sandbox mode flag",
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
