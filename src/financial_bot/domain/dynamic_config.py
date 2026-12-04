"""Domain models for dynamic on-the-fly bot configuration."""

from decimal import Decimal

from pydantic import BaseModel, Field, field_validator


class DynamicConfig(BaseModel):
    """Dynamic configuration values modifiable at runtime via DB and UI."""

    max_capital_usd: Decimal | None = Field(
        default=None,
        description="Optional maximum capital budget cap in USD",
    )
    use_real_balance: bool = Field(
        default=True,
        description="Query real exchange balances vs fixed simulation",
    )
    auto_discover_balance_assets: bool = Field(
        default=True,
        description="Auto-detect and trade non-zero balance wallet coins",
    )
    custom_symbols: list[str] = Field(
        default_factory=lambda: [
            "LTC/USDT",
            "BTC/USDT",
            "ETH/USDT",
            "SOL/USDT",
            "BNB/USDT",
            "XRP/USDT",
        ],
        description="Custom candidate trading pairs",
    )
    max_active_coins: int = Field(
        default=2,
        ge=1,
        le=10,
        description="Maximum concurrent active traded coins",
    )
    min_coin_allocation_usd: Decimal = Field(
        default=Decimal("25.00"),
        ge=Decimal("5.00"),
        description="Minimum USD allocation per active coin",
    )
    grid_num_levels: int = Field(
        default=5,
        ge=2,
        le=20,
        description="Number of grid rungs",
    )
    dynamic_grid_spread_pct: Decimal = Field(
        default=Decimal("0.05"),
        ge=Decimal("0.015"),
        le=Decimal("0.50"),
        description="Relative price spread (+/- %) for dynamic grid",
    )
    allocation_mode: str = Field(
        default="hybrid",
        description="Capital allocation mode: manual, autonomous, or hybrid",
    )
    poll_interval_seconds: int = Field(
        default=5,
        ge=1,
        le=60,
        description="Trading engine poll interval in seconds",
    )

    @field_validator("allocation_mode")
    @classmethod
    def validate_mode(cls, v: str) -> str:
        """Validate allocation mode value."""
        valid = {"manual", "autonomous", "hybrid"}
        low = v.lower().strip()
        if low not in valid:
            raise ValueError(f"allocation_mode must be one of {valid}")
        return low
