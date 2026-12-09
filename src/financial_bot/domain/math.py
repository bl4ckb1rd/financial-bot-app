"""Deterministic financial mathematical helpers with strict Decimal checks."""

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from financial_bot.domain.models import GridLevel


class FinancialMathError(ValueError):
    """Raised when financial invariant validation fails."""


def quantize_down(value: Decimal, step_size: Decimal) -> Decimal:
    """Round value down to the nearest step size."""
    if step_size <= Decimal("0"):
        raise FinancialMathError("step_size must be strictly positive")
    if value < Decimal("0"):
        raise FinancialMathError("value cannot be negative")

    quantized = value.quantize(step_size, rounding=ROUND_DOWN)
    if quantized > value:  # pragma: no cover
        raise FinancialMathError("quantize_down resulted in a larger value")

    units = quantized / step_size
    if units != units.to_integral_value():
        raise FinancialMathError(
            "quantized value is not an exact step multiple"
        )

    return quantized


def quantize_price(price: Decimal, tick_size: Decimal) -> Decimal:
    """Quantize price to the exchange tick size using standard half-up."""
    if tick_size <= Decimal("0"):
        raise FinancialMathError("tick_size must be strictly positive")
    if price <= Decimal("0"):
        raise FinancialMathError("price must be strictly positive")

    quantized = price.quantize(tick_size, rounding=ROUND_HALF_UP)
    if quantized <= Decimal("0"):  # pragma: no cover
        raise FinancialMathError("quantized price must be strictly positive")

    units = quantized / tick_size
    if units != units.to_integral_value():
        raise FinancialMathError(
            "quantized price is not an exact tick multiple"
        )

    return quantized


def validate_order_sizing(
    price: Decimal,
    amount: Decimal,
    min_notional: Decimal,
    step_size: Decimal,
    tick_size: Decimal,
) -> bool:
    """Verify that price and amount satisfy exchange precision and notional."""
    if price <= Decimal("0") or amount <= Decimal("0"):
        return False
    if min_notional <= Decimal("0"):
        return False

    q_price = quantize_price(price, tick_size)
    q_amount = quantize_down(amount, step_size)

    if q_price != price or q_amount != amount:
        return False

    notional = price * amount
    return notional >= min_notional


def calculate_grid_levels(
    lower_price: Decimal,
    upper_price: Decimal,
    num_grids: int,
    capital: Decimal,
    min_notional: Decimal,
    step_size: Decimal,
    tick_size: Decimal,
    min_spread_pct: Decimal = Decimal("0.004"),
) -> list[GridLevel]:
    """Calculate deterministic grid trading levels with safety checks."""
    if upper_price <= lower_price:
        raise FinancialMathError(
            "upper_price must be greater than lower_price"
        )
    if lower_price <= Decimal("0"):
        raise FinancialMathError("lower_price must be strictly positive")
    if num_grids < 2:
        raise FinancialMathError("num_grids must be at least 2")
    if capital <= Decimal("0"):
        raise FinancialMathError("capital must be strictly positive")

    spread = (upper_price - lower_price) / Decimal(str(num_grids))
    if (spread / lower_price) < min_spread_pct:
        raise FinancialMathError(
            f"Calculated spread {spread / lower_price:.4f} is below "
            f"minimum profitable threshold {min_spread_pct:.4f}"
        )
    capital_per_grid = capital / Decimal(str(num_grids))

    levels: list[GridLevel] = []
    total_allocated = Decimal("0")

    for i in range(num_grids):
        buy_price = quantize_price(
            lower_price + spread * Decimal(str(i)), tick_size
        )
        sell_price = quantize_price(buy_price + spread, tick_size)

        if sell_price <= buy_price:  # pragma: no cover
            raise FinancialMathError(
                f"sell_price ({sell_price}) <= buy_price ({buy_price}) "
                f"at grid {i}"
            )

        raw_qty = capital_per_grid / buy_price
        qty = quantize_down(raw_qty, step_size)

        notional = buy_price * qty
        if notional < min_notional:
            raise FinancialMathError(
                f"Grid level {i} notional ({notional}) < min_notional "
                f"({min_notional})"
            )

        total_allocated += notional
        levels.append(
            GridLevel(
                index=i,
                buy_price=buy_price,
                sell_price=sell_price,
                qty=qty,
                active_order_id=None,
            )
        )

    if total_allocated > capital:
        raise FinancialMathError(
            f"Total allocated capital {total_allocated} exceeds {capital}"
        )

    return levels


def calculate_pnl(
    buy_price: Decimal,
    sell_price: Decimal,
    amount: Decimal,
    fee_rate: Decimal = Decimal("0.001"),
) -> tuple[Decimal, Decimal]:
    """Calculate realized net PnL and total fees with cross-check."""
    if buy_price <= Decimal("0") or sell_price <= Decimal("0"):
        raise FinancialMathError("prices must be strictly positive")
    if amount <= Decimal("0"):
        raise FinancialMathError("amount must be strictly positive")
    if fee_rate < Decimal("0"):
        raise FinancialMathError("fee_rate cannot be negative")

    gross_pnl = (sell_price - buy_price) * amount
    buy_fee = buy_price * amount * fee_rate
    sell_fee = sell_price * amount * fee_rate
    total_fee = buy_fee + sell_fee
    net_pnl = gross_pnl - total_fee

    # Independent cross-check
    total_spent = buy_price * amount + buy_fee
    total_received = sell_price * amount - sell_fee
    expected_pnl = total_received - total_spent

    if net_pnl != expected_pnl:  # pragma: no cover
        raise FinancialMathError(
            "PnL independent cross-check assertion failed"
        )

    return net_pnl, total_fee


def calculate_dynamic_grid_bounds(
    current_price: Decimal,
    spread_pct: Decimal = Decimal("0.05"),
    tick_size: Decimal = Decimal("0.01"),
) -> tuple[Decimal, Decimal]:
    """Compute relative lower and upper grid bounds around market price."""
    if current_price <= Decimal("0"):
        raise FinancialMathError("current_price must be strictly positive")
    if spread_pct <= Decimal("0") or spread_pct >= Decimal("1.0"):
        raise FinancialMathError("spread_pct must be between 0 and 1.0")

    lower_raw = current_price * (Decimal("1.0") - spread_pct)
    upper_raw = current_price * (Decimal("1.0") + spread_pct)

    lower_price = quantize_price(lower_raw, tick_size)
    upper_price = quantize_price(upper_raw, tick_size)

    if lower_price >= upper_price:
        raise FinancialMathError(
            f"lower_price ({lower_price}) >= upper_price ({upper_price})"
        )

    return lower_price, upper_price


def compute_asset_allocations(
    total_equity: Decimal,
    symbols: list[str],
    manual_amounts: dict[str, Decimal] | None = None,
    manual_percentages: dict[str, Decimal] | None = None,
    ranked_candidates: list[str] | None = None,
    min_allocation_usd: Decimal = Decimal("25.00"),
    max_active_coins: int = 2,
    mode: str = "hybrid",
) -> dict[str, Decimal]:
    """Deterministic allocation of capital across manual and ranked coins."""
    if total_equity <= Decimal("0"):
        return {s: Decimal("0.00") for s in symbols}

    allocations: dict[str, Decimal] = {s: Decimal("0.00") for s in symbols}
    manual_amounts = manual_amounts or {}
    manual_percentages = manual_percentages or {}
    remaining = total_equity

    # 1. Process manual allocations first
    if mode in ("manual", "hybrid"):
        for sym in symbols:
            amt = Decimal("0.00")
            if sym in manual_amounts and manual_amounts[sym] > Decimal("0"):
                amt = manual_amounts[sym]
            elif sym in manual_percentages and manual_percentages[
                sym
            ] > Decimal("0"):
                pct = manual_percentages[sym]
                amt = (total_equity * pct).quantize(
                    Decimal("0.01"), rounding=ROUND_DOWN
                )

            if amt > Decimal("0"):
                assign = min(amt, remaining)
                allocations[sym] = assign.quantize(
                    Decimal("0.01"), rounding=ROUND_DOWN
                )
                remaining -= allocations[sym]

    # 2. Process autonomous/ranked allocations for remaining capital
    if mode in ("autonomous", "hybrid") and remaining >= min_allocation_usd:
        candidates = ranked_candidates or symbols
        # Choose candidates not already manually allocated
        available_slots = max(
            0,
            max_active_coins - sum(1 for a in allocations.values() if a > 0),
        )
        unallocated_candidates = [
            s for s in candidates if allocations.get(s, Decimal("0")) == 0
        ][:available_slots]

        if unallocated_candidates:
            slice_usd = (
                remaining / Decimal(str(len(unallocated_candidates)))
            ).quantize(Decimal("0.01"), rounding=ROUND_DOWN)

            if slice_usd >= min_allocation_usd:
                for cand in unallocated_candidates:
                    if remaining >= slice_usd:
                        allocations[cand] = slice_usd
                        remaining -= slice_usd

    return allocations


def calculate_ma_regime_exposure(
    closes: list[Decimal],
    windows: tuple[int, ...] = (50, 150, 200),
) -> Decimal:
    """Compute Grok's 3-MA exposure multiplier (0.0000 to 1.0000).

    Splits capital exposure into `len(windows)` equal tranches; each tranche is
    deployed while the latest daily close exceeds that window's simple moving
    average. Returns Decimal("1.0000") fail-open when historical bars are fewer
    than `max(windows)` or `windows` is empty.
    """
    if not windows:
        return Decimal("1.0000")
    valid_windows = tuple(w for w in windows if w > 0)
    if not valid_windows:
        return Decimal("1.0000")
    max_window = max(valid_windows)
    if len(closes) < max_window:
        return Decimal("1.0000")

    current_close = closes[-1]
    if current_close <= Decimal("0"):
        return Decimal("0.0000")

    active_slices = 0
    for window in valid_windows:
        sma = sum(closes[-window:], Decimal("0")) / Decimal(str(window))
        if current_close > sma:
            active_slices += 1

    fraction = Decimal(str(active_slices)) / Decimal(str(len(valid_windows)))
    return fraction.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
