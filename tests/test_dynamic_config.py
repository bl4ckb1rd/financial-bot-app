"""Unit tests for DynamicConfig domain model."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from financial_bot.domain.dynamic_config import DynamicConfig


def test_dynamic_config_defaults() -> None:
    """Test default values of DynamicConfig."""
    cfg = DynamicConfig()
    assert cfg.max_capital_usd is None
    assert cfg.use_real_balance is True
    assert cfg.auto_discover_balance_assets is True
    assert "LTC/USDT" in cfg.custom_symbols
    assert cfg.max_active_coins == 2
    assert cfg.min_coin_allocation_usd == Decimal("25.00")
    assert cfg.grid_num_levels == 5
    assert cfg.dynamic_grid_spread_pct == Decimal("0.05")
    assert cfg.allocation_mode == "hybrid"
    assert cfg.poll_interval_seconds == 5


def test_dynamic_config_custom_values() -> None:
    """Test instantiating DynamicConfig with custom values."""
    cfg = DynamicConfig(
        max_capital_usd=Decimal("150.00"),
        use_real_balance=False,
        auto_discover_balance_assets=False,
        custom_symbols=["BTC/USDT", "ETH/USDT"],
        max_active_coins=3,
        min_coin_allocation_usd=Decimal("30.00"),
        grid_num_levels=8,
        dynamic_grid_spread_pct=Decimal("0.02"),
        allocation_mode="autonomous",
        poll_interval_seconds=10,
    )
    assert cfg.max_capital_usd == Decimal("150.00")
    assert cfg.use_real_balance is False
    assert cfg.auto_discover_balance_assets is False
    assert cfg.custom_symbols == ["BTC/USDT", "ETH/USDT"]
    assert cfg.max_active_coins == 3
    assert cfg.min_coin_allocation_usd == Decimal("30.00")
    assert cfg.grid_num_levels == 8
    assert cfg.dynamic_grid_spread_pct == Decimal("0.02")
    assert cfg.allocation_mode == "autonomous"
    assert cfg.poll_interval_seconds == 10


def test_dynamic_config_mode_validation() -> None:
    """Test that invalid allocation mode raises validation error."""
    with pytest.raises(ValidationError):
        DynamicConfig(allocation_mode="invalid_mode")


def test_dynamic_config_serialization() -> None:
    """Test JSON dump and parse round-trip."""
    cfg = DynamicConfig(max_capital_usd=Decimal("100.00"))
    dumped = cfg.model_dump_json()
    reloaded = DynamicConfig.model_validate_json(dumped)
    assert reloaded.max_capital_usd == Decimal("100.00")
    assert reloaded.grid_num_levels == 5
