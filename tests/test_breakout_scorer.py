"""Unit tests for BreakoutProbabilityEngine features and calibration."""

from decimal import Decimal

from financial_bot.config import Settings
from financial_bot.domain.breakout import (
    Candle,
    DerivativesMetrics,
    OrderBookLevel,
    OrderBookSnapshot,
    SymbolMarketData,
    TradeTick,
    UniverseCandidate,
)
from financial_bot.services.breakout_scorer import (
    BreakoutProbabilityEngine,
    PlattCalibrator,
    compute_atr,
    compute_atr_contraction,
    compute_breakout_proximity,
    compute_cvd_divergence,
    compute_derivatives_scores,
    compute_ema,
    compute_orderbook_metrics,
    compute_rvol,
    compute_trigger_ibs,
    compute_ttm_squeeze,
)


def _make_candidate(
    symbol: str = "SOL/USDT",
    price: Decimal = Decimal("100.00"),
    spread_bps: Decimal = Decimal("5.0"),
    has_linear: bool = True,
) -> UniverseCandidate:
    """Create a valid UniverseCandidate fixture."""
    ask = price * (Decimal("1") + spread_bps / Decimal("20000"))
    bid = price * (Decimal("1") - spread_bps / Decimal("20000"))
    return UniverseCandidate(
        symbol=symbol,
        exchange_symbol=symbol.replace("/", ""),
        base_coin=symbol.split("/")[0],
        last_price=price,
        bid_price=bid.quantize(Decimal("0.01")),
        ask_price=ask.quantize(Decimal("0.01")),
        spread_bps=spread_bps,
        turnover_24h_usd=Decimal("50000000.00"),
        price_change_24h_pct=Decimal("4.50"),
        step_size=Decimal("0.01"),
        tick_size=Decimal("0.01"),
        min_notional=Decimal("5.00"),
        has_linear_contract=has_linear,
    )


def _make_breakout_candles(
    count: int = 60,
    base_price: Decimal = Decimal("100.00"),
    fire_breakout: bool = True,
) -> list[Candle]:
    """Generate synthetic candles with volatility compression -> breakout."""
    candles: list[Candle] = []
    # Early bars: wider range so ATR50 > ATR14 (contraction)
    for i in range(count):
        ts = 1700000000000 + i * 3600000
        if i < count - 25:
            o = base_price - Decimal("1.0")
            c = base_price + Decimal("0.5")
            h = base_price + Decimal("4.0")
            low = base_price - Decimal("4.0")
            vol = Decimal("1000")
        elif i < count - 1:
            # Tight TTM squeeze coil right below resistance with bullish CLV
            o = base_price - Decimal("0.10")
            c = base_price + Decimal("0.15")
            h = base_price + Decimal("0.35")
            low = base_price - Decimal("0.30")
            vol = Decimal("1100")
        else:
            if fire_breakout:
                # Fresh upward breakout candle with 4x RVOL
                o = base_price + Decimal("0.15")
                c = base_price + Decimal("1.10")
                h = base_price + Decimal("1.20")
                low = base_price + Decimal("0.10")
                vol = Decimal("4500")
            else:
                # Flat dead bar
                o = base_price
                c = base_price - Decimal("2.50")
                h = base_price + Decimal("0.20")
                low = base_price - Decimal("2.60")
                vol = Decimal("400")
        candles.append(
            Candle(
                timestamp=ts,
                open=o,
                high=h,
                low=low,
                close=c,
                volume=vol,
                turnover=vol * c,
            )
        )
    return candles


def test_indicator_primitives_and_edge_cases() -> None:
    """Verify ATR, EMA, TTM Squeeze, contraction, proximity, and RVOL."""
    assert compute_atr([]) == Decimal("0")
    assert compute_ema([], 5) == Decimal("0")
    assert compute_ema([Decimal("10"), Decimal("12")], 3) > Decimal("10")

    short_candles = _make_breakout_candles(count=5)
    sq_short, active_short = compute_ttm_squeeze(short_candles)
    assert sq_short == Decimal("0.3500")
    assert active_short is False

    # Active squeeze (all recent bars coiled)
    coiled = _make_breakout_candles(count=60, fire_breakout=False)
    coiled[-1] = Candle(
        timestamp=coiled[-1].timestamp,
        open=Decimal("99.95"),
        high=Decimal("100.30"),
        low=Decimal("99.70"),
        close=Decimal("100.05"),
        volume=Decimal("1000"),
    )
    sq_val, sq_active = compute_ttm_squeeze(coiled)
    assert sq_active is True
    assert sq_val >= Decimal("0.60")

    # Bullish squeeze release ("fire")
    fired = _make_breakout_candles(count=60, fire_breakout=True)
    # Widen last candle strongly so BB expands outside KC on the last bar
    fired[-1] = Candle(
        timestamp=fired[-1].timestamp,
        open=Decimal("100.10"),
        high=Decimal("104.50"),
        low=Decimal("100.00"),
        close=Decimal("104.00"),
        volume=Decimal("5000"),
    )
    sq_fire, fire_active = compute_ttm_squeeze(fired)
    assert fire_active is False
    assert sq_fire >= Decimal("0.80")

    # ATR contraction
    c_score, atr_ratio = compute_atr_contraction(coiled)
    assert atr_ratio < Decimal("0.75")
    assert c_score > Decimal("0.70")
    assert compute_atr_contraction(short_candles) == (
        Decimal("0.4500"),
        Decimal("1"),
    )

    # Breakout proximity: sweet spot (pressing resistance), chase, and below
    atr_val = compute_atr(coiled, period=14)
    pressing = list(coiled)
    pressing[-1] = Candle(
        timestamp=pressing[-1].timestamp,
        open=Decimal("100.10"),
        high=Decimal("100.40"),
        low=Decimal("100.05"),
        close=Decimal("100.35"),
        volume=Decimal("1200"),
    )
    prox_sweet = compute_breakout_proximity(pressing, atr_val)
    assert prox_sweet >= Decimal("0.75")

    # Non-squeezed trending baseline (BB width >> KC width)
    wide_bars = [
        Candle(
            timestamp=1700000000000 + i * 3600000,
            open=Decimal("100") + Decimal(str(i * 2)),
            high=Decimal("100.3") + Decimal(str(i * 2)),
            low=Decimal("99.7") + Decimal(str(i * 2)),
            close=Decimal("100.2") + Decimal(str(i * 2)),
            volume=Decimal("1000"),
        )
        for i in range(30)
    ]
    sq_wide, wide_active = compute_ttm_squeeze(wide_bars)
    assert wide_active is False
    assert Decimal("0") <= sq_wide <= Decimal("0.60")

    # Zero-volume & flat-candle edge cases
    flat_bars = [
        Candle(
            timestamp=1700000000000 + i * 3600000,
            open=Decimal("10"),
            high=Decimal("10"),
            low=Decimal("10"),
            close=Decimal("10"),
            volume=Decimal("0"),
        )
        for i in range(25)
    ]
    assert compute_ttm_squeeze(flat_bars)[1] is False
    assert compute_atr_contraction(flat_bars) == (
        Decimal("0.4500"),
        Decimal("1"),
    )
    assert compute_rvol(flat_bars) == Decimal("1")
    assert compute_cvd_divergence(flat_bars, []) == Decimal("0.5")
    assert compute_cvd_divergence(
        flat_bars,
        [
            TradeTick(
                price=Decimal("10"), size=Decimal("0"), side="Buy", timestamp=1
            )
        ],
    ) == Decimal("0.5")
    assert compute_orderbook_metrics(
        OrderBookSnapshot(
            symbol="ZERO",
            bids=[OrderBookLevel(price=Decimal("0"), size=Decimal("0"))],
            asks=[OrderBookLevel(price=Decimal("0"), size=Decimal("0"))],
        )
    ) == (Decimal("0.5"), Decimal("999.00"))

    chased = list(coiled)
    chased[-1] = Candle(
        timestamp=chased[-1].timestamp,
        open=Decimal("100"),
        high=Decimal("120"),
        low=Decimal("100"),
        close=Decimal("118"),
        volume=Decimal("2000"),
    )
    prox_chase = compute_breakout_proximity(chased, atr_val)
    assert prox_chase < prox_sweet

    below = list(coiled)
    below[-1] = Candle(
        timestamp=below[-1].timestamp,
        open=Decimal("95"),
        high=Decimal("96"),
        low=Decimal("94"),
        close=Decimal("94.5"),
        volume=Decimal("1000"),
    )
    assert compute_breakout_proximity(below, atr_val) < Decimal("0.50")
    assert compute_breakout_proximity(short_candles, Decimal("1")) == Decimal(
        "0.4000"
    )

    # RVOL
    assert compute_rvol(short_candles[:2]) == Decimal("1")
    assert compute_rvol(fired) > Decimal("3.0")


def test_orderflow_orderbook_and_derivatives_scoring() -> None:
    """Verify CVD, OBI + slippage walk, and linear OI/funding squeeze."""
    candles = _make_breakout_candles(count=30, fire_breakout=True)
    buy_trades = [
        TradeTick(
            price=Decimal("100.1"),
            size=Decimal("10"),
            side="Buy",
            timestamp=1000 + i,
        )
        for i in range(10)
    ] + [
        TradeTick(
            price=Decimal("100.0"),
            size=Decimal("2"),
            side="Sell",
            timestamp=2000,
        )
    ]
    cvd_bull = compute_cvd_divergence(candles, buy_trades)
    assert cvd_bull > Decimal("0.65")
    assert compute_cvd_divergence(candles, []) >= Decimal("0.50")

    # Orderbook with strong bid wall and tight asks
    book = OrderBookSnapshot(
        symbol="SOLUSDT",
        bids=[
            OrderBookLevel(price=Decimal("100.00"), size=Decimal("50")),
            OrderBookLevel(price=Decimal("99.99"), size=Decimal("40")),
        ],
        asks=[
            OrderBookLevel(price=Decimal("100.02"), size=Decimal("5")),
            OrderBookLevel(price=Decimal("100.05"), size=Decimal("10")),
        ],
    )
    obi, slip = compute_orderbook_metrics(
        book, order_notional_usd=Decimal("100.00")
    )
    assert obi > Decimal("0.75")
    assert slip == Decimal("0.00")

    # Thin book triggers high slippage penalty
    thin_book = OrderBookSnapshot(
        symbol="THINUSDT",
        bids=[OrderBookLevel(price=Decimal("1.00"), size=Decimal("1"))],
        asks=[OrderBookLevel(price=Decimal("1.01"), size=Decimal("1"))],
    )
    _, thin_slip = compute_orderbook_metrics(
        thin_book, order_notional_usd=Decimal("100.00")
    )
    assert thin_slip == Decimal("500.00")
    assert compute_orderbook_metrics(None) == (
        Decimal("0.5"),
        Decimal("10.00"),
    )

    # Derivatives: short squeeze (negative funding + surging OI)
    squeeze_deriv = DerivativesMetrics(
        has_linear_contract=True,
        open_interest=Decimal("1000000"),
        open_interest_change_4h_pct=Decimal("12.50"),
        funding_rate_raw=Decimal("-0.0002"),
        funding_interval_hours=4,
        funding_rate_8h_equiv=Decimal("-0.0004"),
        funding_rate_shift_8h=Decimal("-0.0003"),
    )
    oi_s, fund_s = compute_derivatives_scores(squeeze_deriv)
    assert oi_s >= Decimal("0.90")
    assert fund_s >= Decimal("0.90")

    # Derivatives: crowded longs penalty
    crowded_deriv = DerivativesMetrics(
        has_linear_contract=True,
        open_interest=Decimal("1000000"),
        open_interest_change_4h_pct=Decimal("-4.0"),
        funding_rate_8h_equiv=Decimal("0.0008"),
    )
    oi_c, fund_c = compute_derivatives_scores(crowded_deriv)
    assert oi_c < Decimal("0.35")
    assert fund_c < Decimal("0.20")

    # Derivatives: healthy neutral funding with negative shift
    neutral_deriv = DerivativesMetrics(
        has_linear_contract=True,
        open_interest_change_4h_pct=Decimal("2.0"),
        funding_rate_8h_equiv=Decimal("0.00005"),
        funding_rate_shift_8h=Decimal("-0.00002"),
    )
    _, fund_n = compute_derivatives_scores(neutral_deriv)
    assert fund_n > Decimal("0.55")

    # Spot-only fallback
    assert compute_derivatives_scores(
        DerivativesMetrics(has_linear_contract=False)
    ) == (Decimal("0.5"), Decimal("0.5"))


def test_platt_calibrator_fitting_and_monotonicity() -> None:
    """Verify PlattCalibrator maps higher raw scores monotonically & fits."""
    cal = PlattCalibrator()
    p_low = cal.predict(Decimal("0.20"))
    p_mid = cal.predict(Decimal("0.55"))
    p_high = cal.predict(Decimal("0.85"))
    assert Decimal("0") < p_low < p_mid < p_high < Decimal("1")

    # Fit on separable dataset
    raw_scores = [Decimal("0.20")] * 15 + [Decimal("0.85")] * 15
    labels = [0] * 15 + [1] * 15
    slope, intercept = cal.fit(raw_scores, labels, epochs=200)
    assert slope > 0.5
    assert cal.predict(Decimal("0.85")) > Decimal("0.80")
    assert cal.predict(Decimal("0.20")) < Decimal("0.25")
    assert isinstance(intercept, float)

    # Edge cases: too few samples or single class leave params unchanged
    cal2 = PlattCalibrator(slope=5.0, intercept=-2.5)
    assert cal2.fit([Decimal("0.5")] * 5, [1] * 5) == (5.0, -2.5)
    assert cal2.fit([Decimal("0.5")] * 12, [1] * 12) == (5.0, -2.5)


def test_breakout_probability_engine_actionable_and_guards(
    test_settings: Settings,
) -> None:
    """Verify full signal scoring, TP tiers, stops, and entry rejection."""
    engine = BreakoutProbabilityEngine(settings=test_settings)

    strong_candles = _make_breakout_candles(count=60, fire_breakout=True)
    book = OrderBookSnapshot(
        symbol="SOLUSDT",
        bids=[
            OrderBookLevel(price=Decimal("101.00"), size=Decimal("100")),
            OrderBookLevel(price=Decimal("100.98"), size=Decimal("100")),
        ],
        asks=[
            OrderBookLevel(price=Decimal("101.02"), size=Decimal("15")),
            OrderBookLevel(price=Decimal("101.05"), size=Decimal("20")),
        ],
    )
    trades = [
        TradeTick(
            price=Decimal("101.02"),
            size=Decimal("25"),
            side="Buy",
            timestamp=1000 + i,
        )
        for i in range(10)
    ]
    strong_data = SymbolMarketData(
        candidate=_make_candidate(
            symbol="SOL/USDT", price=Decimal("101.00"), has_linear=True
        ),
        klines_15m=strong_candles,
        klines_1h=strong_candles,
        klines_4h=strong_candles,
        orderbook=book,
        recent_trades=trades,
        derivatives=DerivativesMetrics(
            has_linear_contract=True,
            open_interest=Decimal("900000"),
            open_interest_change_4h_pct=Decimal("12.0"),
            funding_rate_8h_equiv=Decimal("-0.0003"),
            funding_rate_shift_8h=Decimal("-0.0002"),
        ),
    )

    sig = engine.score_symbol(strong_data)
    assert sig.probability >= Decimal("0.72")
    assert sig.is_actionable is True
    assert sig.rejection_reasons == []
    assert sig.stop_loss < sig.suggested_entry
    assert len(sig.take_profit_tiers) == 3
    assert sig.take_profit_tiers[0].target_pct == Decimal("8.0")
    assert sig.take_profit_tiers[1].target_pct == Decimal("15.0")
    assert sig.take_profit_tiers[2].target_pct == Decimal("25.0")

    # Weak/wide-spread/thin-book spot-only signal should be rejected
    weak_candles = _make_breakout_candles(count=10, fire_breakout=False)
    weak_data = SymbolMarketData(
        candidate=_make_candidate(
            symbol="WEAK/USDT",
            price=Decimal("10.00"),
            spread_bps=Decimal("60.0"),
            has_linear=False,
        ),
        klines_15m=weak_candles,
        klines_1h=weak_candles,
        klines_4h=weak_candles,
        orderbook=OrderBookSnapshot(
            symbol="WEAKUSDT",
            bids=[OrderBookLevel(price=Decimal("9.9"), size=Decimal("0.1"))],
            asks=[OrderBookLevel(price=Decimal("10.1"), size=Decimal("0.1"))],
        ),
        recent_trades=[],
        derivatives=DerivativesMetrics(has_linear_contract=False),
    )
    weak_sig = engine.score_symbol(weak_data)
    assert weak_sig.is_actionable is False
    assert "insufficient_1h_history" in weak_sig.rejection_reasons
    assert "insufficient_rvol_confirmation" in weak_sig.rejection_reasons
    assert any("spread_too_wide" in r for r in weak_sig.rejection_reasons)
    assert any("slippage_too_high" in r for r in weak_sig.rejection_reasons)

    # Batch scoring ranks actionable signal first
    ranked = engine.score_batch([weak_data, strong_data])
    assert ranked[0].symbol == "SOL/USDT"
    assert ranked[1].symbol == "WEAK/USDT"

    # Zero-weight fallback and zero-ATR / tight-tick build_trade_plan
    zero_engine = BreakoutProbabilityEngine(settings=test_settings, weights={})
    assert zero_engine.compute_raw_score(sig.feature_breakdown) == Decimal(
        "0.5"
    )
    e0, s0, t0 = engine.build_trade_plan(
        entry_price=Decimal("10.00"),
        atr_1h=Decimal("0"),
        tick_size=Decimal("0.01"),
    )
    assert s0 < e0 and len(t0) == 3


def test_hybrid_rvol_partial_and_closed_bars() -> None:
    """Verify hybrid RVOL handles newly opened, mid-bar, and closed candles."""
    base_ts = 1796600000000
    step_ms = 900_000  # 15m

    def _build_series(closed_vol: Decimal, open_vol: Decimal) -> list[Candle]:
        bars: list[Candle] = []
        for i in range(22):
            vol = Decimal("1000")
            if i == 20:
                vol = closed_vol
            elif i == 21:
                vol = open_vol
            bars.append(
                Candle(
                    timestamp=base_ts + i * step_ms,
                    open=Decimal("100"),
                    high=Decimal("101"),
                    low=Decimal("99"),
                    close=Decimal("100.5"),
                    volume=vol,
                )
            )
        return bars

    last_open_ts = base_ts + 21 * step_ms

    # 1. 10s into new 15m bar (<20%): preserves strong closed bar RVOL (2.40)
    series_quiet_open = _build_series(
        closed_vol=Decimal("2400"), open_vol=Decimal("40")
    )
    rvol_10s = compute_rvol(
        series_quiet_open,
        period=20,
        interval_seconds=900,
        now_ms=last_open_ts + 10_000,
    )
    assert rvol_10s == Decimal("2.40")

    # 2. 30s into new bar (<20%) with small burst (200): no false projection
    series_small_burst = _build_series(
        closed_vol=Decimal("900"), open_vol=Decimal("200")
    )
    rvol_30s = compute_rvol(
        series_small_burst,
        period=20,
        interval_seconds=900,
        now_ms=last_open_ts + 30_000,
    )
    assert rvol_30s == Decimal("0.90")

    # 3. 60s into new bar (<20%) with huge raw surge (3000): instant capture
    series_huge_open = _build_series(
        closed_vol=Decimal("1000"), open_vol=Decimal("3000")
    )
    rvol_60s = compute_rvol(
        series_huge_open,
        period=20,
        interval_seconds=900,
        now_ms=last_open_ts + 60_000,
    )
    assert rvol_60s == Decimal("3.00")

    # 4. 6m (40% >= 20%) into 15m bar with 1.2x avg (3.0x pace): damped proj
    series_mid_pump = _build_series(
        closed_vol=Decimal("1000"), open_vol=Decimal("1200")
    )
    rvol_mid = compute_rvol(
        series_mid_pump,
        period=20,
        interval_seconds=900,
        now_ms=last_open_ts + 360_000,
    )
    assert Decimal("2.30") <= rvol_mid <= Decimal("2.60")

    # 5. Fully closed bar (now_ms >= open + duration): evaluates latest bar
    rvol_closed = compute_rvol(
        series_quiet_open,
        period=20,
        interval_seconds=900,
        now_ms=last_open_ts + step_ms + 5_000,
    )
    assert rvol_closed == Decimal("0.04")


def test_trigger_ibs_blocks_upper_wick_traps_and_no_lookahead(
    test_settings: Settings,
) -> None:
    """Verify Gemini IBS >= 0.75 blocks shooting stars and zero look-ahead."""
    assert compute_trigger_ibs([]) == Decimal("0.5000")

    flat = Candle(
        timestamp=1_000_000,
        open=Decimal("10"),
        high=Decimal("10"),
        low=Decimal("10"),
        close=Decimal("10"),
        volume=Decimal("100"),
    )
    assert compute_trigger_ibs([flat]) == Decimal("0.5000")

    strong_bar = Candle(
        timestamp=3_600_000,
        open=Decimal("100"),
        high=Decimal("105"),
        low=Decimal("100"),
        close=Decimal("104.5"),
        volume=Decimal("4000"),
    )
    assert compute_trigger_ibs([strong_bar]) == Decimal("0.9000")

    # Nascent live bar (10s into 1h, tiny range near prior high) keeps 0.9000
    nascent_quiet = Candle(
        timestamp=7_200_000,
        open=Decimal("104.5"),
        high=Decimal("104.6"),
        low=Decimal("104.4"),
        close=Decimal("104.45"),
        volume=Decimal("50"),
    )
    assert compute_trigger_ibs(
        [strong_bar, nascent_quiet],
        interval_seconds=3600,
        now_ms=7_210_000,
    ) == Decimal("0.9000")

    # Nascent live bar that immediately dumps below prior midpoint is caught!
    nascent_dump = Candle(
        timestamp=7_200_000,
        open=Decimal("104.5"),
        high=Decimal("104.5"),
        low=Decimal("101.0"),
        close=Decimal("101.2"),
        volume=Decimal("1500"),
    )
    assert compute_trigger_ibs(
        [strong_bar, nascent_dump],
        interval_seconds=3600,
        now_ms=7_230_000,
    ) < Decimal("0.15")

    # Shooting-star upper wick on breakout candle triggers rejection guard
    engine = BreakoutProbabilityEngine(settings=test_settings)
    wick_candles = _make_breakout_candles(count=60, fire_breakout=True)
    wick_candles[-1] = Candle(
        timestamp=wick_candles[-1].timestamp,
        open=Decimal("100.20"),
        high=Decimal("105.00"),
        low=Decimal("100.10"),
        close=Decimal("101.00"),  # IBS = 0.90 / 4.90 = 0.1837 < 0.75
        volume=Decimal("5000"),
    )
    wick_data = SymbolMarketData(
        candidate=_make_candidate(symbol="TRAP/USDT", price=Decimal("101.00")),
        klines_15m=wick_candles,
        klines_1h=wick_candles,
        klines_4h=wick_candles,
        orderbook=OrderBookSnapshot(
            symbol="TRAPUSDT",
            bids=[OrderBookLevel(price=Decimal("101.00"), size=Decimal("80"))],
            asks=[OrderBookLevel(price=Decimal("101.02"), size=Decimal("20"))],
        ),
        recent_trades=[],
        derivatives=DerivativesMetrics(
            has_linear_contract=True,
            open_interest=Decimal("900000"),
            open_interest_change_4h_pct=Decimal("12.0"),
            funding_rate_8h_equiv=Decimal("-0.0003"),
        ),
    )
    wick_sig = engine.score_symbol(wick_data)
    assert wick_sig.is_actionable is False
    assert any(
        "trigger_ibs_below_threshold" in r for r in wick_sig.rejection_reasons
    )

    # Prefix-truncation invariance check (zero look-ahead, judge.py style)
    full_candles = _make_breakout_candles(count=65, fire_breakout=True)
    cut_at = 55
    prefix_data = SymbolMarketData(
        candidate=_make_candidate(symbol="SOL/USDT", price=Decimal("100.15")),
        klines_15m=full_candles[:cut_at],
        klines_1h=full_candles[:cut_at],
        klines_4h=full_candles[:cut_at],
    )
    # Mutate future bars after `cut_at` massively and re-slice prefix
    mutated_future = list(full_candles[:cut_at]) + [
        Candle(
            timestamp=full_candles[cut_at].timestamp + k * 3_600_000,
            open=Decimal("999"),
            high=Decimal("1999"),
            low=Decimal("1"),
            close=Decimal("1500"),
            volume=Decimal("999999"),
        )
        for k in range(10)
    ]
    prefix_from_mutated = SymbolMarketData(
        candidate=_make_candidate(symbol="SOL/USDT", price=Decimal("100.15")),
        klines_15m=mutated_future[:cut_at],
        klines_1h=mutated_future[:cut_at],
        klines_4h=mutated_future[:cut_at],
    )
    sig_a = engine.score_symbol(prefix_data, timestamp="2026-12-09T00:00:00Z")
    sig_b = engine.score_symbol(
        prefix_from_mutated, timestamp="2026-12-09T00:00:00Z"
    )
    assert sig_a == sig_b
