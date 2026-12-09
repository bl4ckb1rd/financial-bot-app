"""Unit tests for financial math routines with strict Decimal precision."""

from decimal import Decimal
from unittest.mock import patch

import pytest

from financial_bot.domain.math import (
    FinancialMathError,
    calculate_dynamic_grid_bounds,
    calculate_grid_levels,
    calculate_ma_regime_exposure,
    calculate_pnl,
    compute_asset_allocations,
    quantize_down,
    quantize_price,
    validate_order_sizing,
)


def test_quantize_down_success() -> None:
    """Verify standard rounding down behavior."""
    val = Decimal("1.23456")
    step = Decimal("0.001")
    assert quantize_down(val, step) == Decimal("1.234")


def test_quantize_down_exact() -> None:
    """Verify value exactly on boundary."""
    val = Decimal("2.500")
    step = Decimal("0.01")
    assert quantize_down(val, step) == Decimal("2.50")


def test_quantize_down_invalid_inputs() -> None:
    """Verify error cases for quantize_down."""
    with pytest.raises(
        FinancialMathError, match="step_size must be strictly positive"
    ):
        quantize_down(Decimal("1.0"), Decimal("0.0"))

    with pytest.raises(
        FinancialMathError, match="step_size must be strictly positive"
    ):
        quantize_down(Decimal("1.0"), Decimal("-0.01"))

    with pytest.raises(FinancialMathError, match="value cannot be negative"):
        quantize_down(Decimal("-1.0"), Decimal("0.01"))


def test_quantize_down_not_step_multiple() -> None:
    """Verify exception when quantized value is not an exact step multiple."""
    with pytest.raises(FinancialMathError, match="not an exact step multiple"):
        # 0.003 divides 1.005 to 335, but 1.004 / 0.003 has remainder
        quantize_down(Decimal("1.004"), Decimal("0.003"))


def test_quantize_price_success() -> None:
    """Verify standard price half-up quantization."""
    price = Decimal("65.436")
    tick = Decimal("0.01")
    assert quantize_price(price, tick) == Decimal("65.44")

    price_down = Decimal("65.434")
    assert quantize_price(price_down, tick) == Decimal("65.43")


def test_quantize_price_invalid_inputs() -> None:
    """Verify error cases for quantize_price."""
    with pytest.raises(
        FinancialMathError, match="tick_size must be strictly positive"
    ):
        quantize_price(Decimal("10.0"), Decimal("0.0"))

    with pytest.raises(
        FinancialMathError, match="price must be strictly positive"
    ):
        quantize_price(Decimal("0.0"), Decimal("0.01"))

    with pytest.raises(
        FinancialMathError, match="price must be strictly positive"
    ):
        quantize_price(Decimal("-10.0"), Decimal("0.01"))


def test_quantize_price_not_tick_multiple() -> None:
    """Verify exception when quantized price is not an exact tick multiple."""
    with pytest.raises(FinancialMathError, match="not an exact tick multiple"):
        quantize_price(Decimal("10.04"), Decimal("0.03"))


def test_validate_order_sizing_valid() -> None:
    """Verify successful validation when all constraints match."""
    assert (
        validate_order_sizing(
            price=Decimal("70.00"),
            amount=Decimal("0.100"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )
        is True
    )


def test_validate_order_sizing_invalid_notional() -> None:
    """Verify rejection when notional value is below exchange minimum."""
    assert (
        validate_order_sizing(
            price=Decimal("70.00"),
            amount=Decimal("0.050"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )
        is False
    )


def test_validate_order_sizing_unquantized() -> None:
    """Verify rejection when price or amount does not conform to precision."""
    assert (
        validate_order_sizing(
            price=Decimal("70.005"),
            amount=Decimal("0.100"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )
        is False
    )

    assert (
        validate_order_sizing(
            price=Decimal("70.00"),
            amount=Decimal("0.1005"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )
        is False
    )


def test_validate_order_sizing_zero_or_negative() -> None:
    """Verify rejection for zero or negative values."""
    assert (
        validate_order_sizing(
            price=Decimal("0.00"),
            amount=Decimal("0.100"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )
        is False
    )

    assert (
        validate_order_sizing(
            price=Decimal("70.00"),
            amount=Decimal("0.00"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )
        is False
    )

    assert (
        validate_order_sizing(
            price=Decimal("70.00"),
            amount=Decimal("0.100"),
            min_notional=Decimal("0.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )
        is False
    )


def test_calculate_grid_levels_success() -> None:
    """Verify correct computation of grid levels."""
    levels = calculate_grid_levels(
        lower_price=Decimal("60.00"),
        upper_price=Decimal("80.00"),
        num_grids=4,
        capital=Decimal("100.00"),
        min_notional=Decimal("5.00"),
        step_size=Decimal("0.001"),
        tick_size=Decimal("0.01"),
    )
    assert len(levels) == 4
    for idx, lvl in enumerate(levels):
        assert lvl.index == idx
        assert lvl.buy_price < lvl.sell_price
        assert lvl.qty > Decimal("0")
        assert lvl.buy_price * lvl.qty >= Decimal("5.00")


def test_calculate_grid_levels_errors() -> None:
    """Verify error cases for grid level calculation."""
    with pytest.raises(
        FinancialMathError, match="upper_price must be greater"
    ):
        calculate_grid_levels(
            lower_price=Decimal("80.00"),
            upper_price=Decimal("60.00"),
            num_grids=4,
            capital=Decimal("100.00"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )

    with pytest.raises(
        FinancialMathError, match="lower_price must be strictly positive"
    ):
        calculate_grid_levels(
            lower_price=Decimal("0.00"),
            upper_price=Decimal("60.00"),
            num_grids=4,
            capital=Decimal("100.00"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )

    with pytest.raises(
        FinancialMathError, match="num_grids must be at least 2"
    ):
        calculate_grid_levels(
            lower_price=Decimal("60.00"),
            upper_price=Decimal("80.00"),
            num_grids=1,
            capital=Decimal("100.00"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )

    with pytest.raises(
        FinancialMathError, match="capital must be strictly positive"
    ):
        calculate_grid_levels(
            lower_price=Decimal("60.00"),
            upper_price=Decimal("80.00"),
            num_grids=4,
            capital=Decimal("0.00"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )

    with pytest.raises(FinancialMathError, match="notional .* < min_notional"):
        calculate_grid_levels(
            lower_price=Decimal("60.00"),
            upper_price=Decimal("80.00"),
            num_grids=10,
            capital=Decimal("20.00"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
        )

    with pytest.raises(FinancialMathError, match="below minimum profitable"):
        calculate_grid_levels(
            lower_price=Decimal("100.00"),
            upper_price=Decimal("100.10"),  # 0.1% spread is below 0.4% floor
            num_grids=2,
            capital=Decimal("100.00"),
            min_notional=Decimal("5.00"),
            step_size=Decimal("0.001"),
            tick_size=Decimal("0.01"),
            min_spread_pct=Decimal("0.004"),
        )


def test_calculate_grid_levels_total_exceeds_capital() -> None:
    """Verify assertion error when total allocated capital exceeds capital."""
    with patch(
        "financial_bot.domain.math.quantize_down",
        return_value=Decimal("50.0"),  # Artificially high qty
    ):
        with pytest.raises(FinancialMathError, match="exceeds"):
            calculate_grid_levels(
                lower_price=Decimal("60.00"),
                upper_price=Decimal("80.00"),
                num_grids=2,
                capital=Decimal("100.00"),
                min_notional=Decimal("5.00"),
                step_size=Decimal("0.001"),
                tick_size=Decimal("0.01"),
            )


def test_calculate_pnl_success() -> None:
    """Verify net PnL and fee accounting with cross-check."""
    buy_price = Decimal("60.00")
    sell_price = Decimal("70.00")
    amount = Decimal("1.0")
    fee_rate = Decimal("0.001")

    net_pnl, total_fee = calculate_pnl(buy_price, sell_price, amount, fee_rate)
    assert net_pnl == Decimal("9.87")
    assert total_fee == Decimal("0.13")


def test_calculate_pnl_loss() -> None:
    """Verify realized loss calculation."""
    buy_price = Decimal("70.00")
    sell_price = Decimal("65.00")
    amount = Decimal("2.0")
    fee_rate = Decimal("0.001")

    net_pnl, total_fee = calculate_pnl(buy_price, sell_price, amount, fee_rate)
    assert net_pnl == Decimal("-10.27")
    assert total_fee == Decimal("0.27")


def test_calculate_pnl_invalid_inputs() -> None:
    """Verify error cases for calculate_pnl."""
    with pytest.raises(
        FinancialMathError, match="prices must be strictly positive"
    ):
        calculate_pnl(Decimal("0.0"), Decimal("70.0"), Decimal("1.0"))

    with pytest.raises(
        FinancialMathError, match="prices must be strictly positive"
    ):
        calculate_pnl(Decimal("60.0"), Decimal("-1.0"), Decimal("1.0"))

    with pytest.raises(
        FinancialMathError, match="amount must be strictly positive"
    ):
        calculate_pnl(Decimal("60.0"), Decimal("70.0"), Decimal("0.0"))

    with pytest.raises(
        FinancialMathError, match="fee_rate cannot be negative"
    ):
        calculate_pnl(
            Decimal("60.0"), Decimal("70.0"), Decimal("1.0"), Decimal("-0.01")
        )


def test_calculate_dynamic_grid_bounds_success() -> None:
    """Verify dynamic relative grid bounds computation."""
    price = Decimal("65.00")
    spread = Decimal("0.05")
    tick = Decimal("0.01")
    lower, upper = calculate_dynamic_grid_bounds(price, spread, tick)
    assert lower == Decimal("61.75")
    assert upper == Decimal("68.25")
    assert lower < price < upper


def test_calculate_dynamic_grid_bounds_invalid_inputs() -> None:
    """Verify error checking for dynamic grid bounds."""
    with pytest.raises(
        FinancialMathError, match="current_price must be strictly positive"
    ):
        calculate_dynamic_grid_bounds(Decimal("0.00"))

    with pytest.raises(
        FinancialMathError, match="spread_pct must be between 0 and 1.0"
    ):
        calculate_dynamic_grid_bounds(Decimal("65.00"), Decimal("0.00"))

    with pytest.raises(
        FinancialMathError, match="spread_pct must be between 0 and 1.0"
    ):
        calculate_dynamic_grid_bounds(Decimal("65.00"), Decimal("1.00"))

    with pytest.raises(
        FinancialMathError, match="lower_price.*>= upper_price"
    ):
        calculate_dynamic_grid_bounds(
            Decimal("100.00"), Decimal("0.00000001"), Decimal("10.00")
        )


def test_compute_asset_allocations_zero_equity() -> None:
    """Verify zero allocation when equity is 0 or negative."""
    symbols = ["LTC/USDT", "BTC/USDT"]
    res = compute_asset_allocations(Decimal("0.00"), symbols)
    assert res == {"LTC/USDT": Decimal("0.00"), "BTC/USDT": Decimal("0.00")}


def test_compute_asset_allocations_manual_mode() -> None:
    """Verify explicit manual allocations in USD and percentage."""
    symbols = ["LTC/USDT", "BTC/USDT", "ETH/USDT"]
    manual_amounts = {"LTC/USDT": Decimal("60.00")}
    manual_percentages = {"BTC/USDT": Decimal("0.40")}

    res = compute_asset_allocations(
        total_equity=Decimal("100.00"),
        symbols=symbols,
        manual_amounts=manual_amounts,
        manual_percentages=manual_percentages,
        mode="manual",
    )
    assert res["LTC/USDT"] == Decimal("60.00")
    assert res["BTC/USDT"] == Decimal("40.00")
    assert res["ETH/USDT"] == Decimal("0.00")


def test_compute_asset_allocations_autonomous_mode() -> None:
    """Verify autonomous allocation divides capital among top ranked."""
    symbols = ["LTC/USDT", "BTC/USDT", "ETH/USDT", "SOL/USDT"]
    ranked = ["SOL/USDT", "BTC/USDT", "ETH/USDT", "LTC/USDT"]

    res = compute_asset_allocations(
        total_equity=Decimal("100.00"),
        symbols=symbols,
        ranked_candidates=ranked,
        min_allocation_usd=Decimal("25.00"),
        max_active_coins=2,
        mode="autonomous",
    )
    assert res["SOL/USDT"] == Decimal("50.00")
    assert res["BTC/USDT"] == Decimal("50.00")
    assert res["ETH/USDT"] == Decimal("0.00")
    assert res["LTC/USDT"] == Decimal("0.00")


def test_compute_asset_allocations_hybrid_mode() -> None:
    """Verify hybrid mode satisfies manual first, then divides remaining."""
    symbols = ["LTC/USDT", "BTC/USDT", "ETH/USDT"]
    manual_amounts = {"LTC/USDT": Decimal("50.00")}
    ranked = ["ETH/USDT", "BTC/USDT"]

    res = compute_asset_allocations(
        total_equity=Decimal("100.00"),
        symbols=symbols,
        manual_amounts=manual_amounts,
        ranked_candidates=ranked,
        min_allocation_usd=Decimal("25.00"),
        max_active_coins=2,
        mode="hybrid",
    )
    assert res["LTC/USDT"] == Decimal("50.00")
    assert res["ETH/USDT"] == Decimal("50.00")
    assert res["BTC/USDT"] == Decimal("0.00")


def test_compute_asset_allocations_below_min_slice() -> None:
    """Verify allocation skipped when remaining capital is below minimum."""
    symbols = ["LTC/USDT", "BTC/USDT"]
    ranked = ["LTC/USDT", "BTC/USDT"]

    res = compute_asset_allocations(
        total_equity=Decimal("20.00"),
        symbols=symbols,
        ranked_candidates=ranked,
        min_allocation_usd=Decimal("25.00"),
        max_active_coins=2,
        mode="autonomous",
    )
    assert res["LTC/USDT"] == Decimal("0.00")
    assert res["BTC/USDT"] == Decimal("0.00")


def test_calculate_ma_regime_exposure() -> None:
    """Verify Grok 50/150/200 MA tranche exposure calculation."""
    # Fail-open defaults when insufficient bars or empty windows
    assert calculate_ma_regime_exposure([]) == Decimal("1.0000")
    assert calculate_ma_regime_exposure([Decimal("100")] * 199) == Decimal(
        "1.0000"
    )
    assert calculate_ma_regime_exposure(
        [Decimal("100")] * 200, windows=()
    ) == Decimal("1.0000")
    assert calculate_ma_regime_exposure(
        [Decimal("100")] * 200, windows=(0, -5)
    ) == Decimal("1.0000")

    # 3/3 tranches active (steady uptrend: latest close above 50, 150, 200 SMA)
    uptrend = [Decimal(str(100 + i)) for i in range(205)]
    assert calculate_ma_regime_exposure(uptrend) == Decimal("1.0000")

    # 0/3 tranches active (steady downtrend: latest close below all 3 SMAs)
    downtrend = [Decimal(str(500 - i)) for i in range(205)]
    assert calculate_ma_regime_exposure(downtrend) == Decimal("0.0000")

    # 1/3 tranches active (above 50 SMA only, below 150 and 200 SMA)
    one_tranche = (
        [Decimal("300")] * 100
        + [Decimal("200")] * 55
        + [Decimal("100")] * 49
        + [Decimal("120")]
    )
    assert calculate_ma_regime_exposure(one_tranche) == Decimal("0.3333")

    # 2/3 tranches active (above 50 and 150 SMA, below 200 SMA)
    two_tranches = (
        [Decimal("600")] * 55 + [Decimal("100")] * 149 + [Decimal("180")]
    )
    assert calculate_ma_regime_exposure(two_tranches) == Decimal("0.6667")

    # Zero/negative close guards to 0%
    zero_close = [Decimal("100")] * 199 + [Decimal("0")]
    assert calculate_ma_regime_exposure(zero_close) == Decimal("0.0000")
