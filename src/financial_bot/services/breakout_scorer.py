"""Multi-factor Altcoin Breakout Probability Scoring & Calibration Engine."""

import math
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from financial_bot.config import Settings
from financial_bot.domain.breakout import (
    BreakoutSignal,
    Candle,
    DerivativesMetrics,
    FeatureBreakdown,
    OrderBookSnapshot,
    SymbolMarketData,
    TakeProfitTier,
    TradeTick,
)
from financial_bot.domain.math import quantize_price

DEC_ZERO = Decimal("0")
DEC_ONE = Decimal("1")
DEC_HALF = Decimal("0.5")
SCORE_QUANT = Decimal("0.0001")

DEFAULT_FEATURE_WEIGHTS: dict[str, Decimal] = {
    "squeeze_score": Decimal("0.20"),
    "atr_contraction": Decimal("0.10"),
    "breakout_proximity": Decimal("0.14"),
    "rvol_score": Decimal("0.20"),
    "cvd_divergence": Decimal("0.14"),
    "orderbook_imbalance": Decimal("0.06"),
    "oi_surge_score": Decimal("0.10"),
    "funding_squeeze_score": Decimal("0.06"),
}

DEFAULT_TP_TIERS: tuple[tuple[Decimal, Decimal], ...] = (
    (Decimal("0.08"), Decimal("0.35")),
    (Decimal("0.15"), Decimal("0.35")),
    (Decimal("0.25"), Decimal("0.30")),
)


def _clamp01(val: Decimal) -> Decimal:
    """Clamp Decimal into [0, 1] and quantize to 4 decimal places."""
    if val <= DEC_ZERO:
        return Decimal("0.0000")
    if val >= DEC_ONE:
        return Decimal("1.0000")
    return val.quantize(SCORE_QUANT, rounding=ROUND_HALF_UP)


def compute_atr(candles: list[Candle], period: int = 14) -> Decimal:
    """Compute Average True Range over the last `period` bars."""
    if len(candles) < 2:
        return DEC_ZERO
    true_ranges: list[Decimal] = []
    start = max(1, len(candles) - period)
    for idx in range(start, len(candles)):
        cur = candles[idx]
        prev_close = candles[idx - 1].close
        tr = max(
            cur.high - cur.low,
            abs(cur.high - prev_close),
            abs(cur.low - prev_close),
        )
        true_ranges.append(tr)
    if not true_ranges:
        return DEC_ZERO
    return sum(true_ranges, DEC_ZERO) / Decimal(str(len(true_ranges)))


def compute_ema(values: list[Decimal], period: int) -> Decimal:
    """Compute exponential moving average over a series of Decimals."""
    if not values:
        return DEC_ZERO
    k = Decimal("2") / Decimal(str(period + 1))
    one_minus_k = DEC_ONE - k
    ema = values[0]
    for v in values[1:]:
        ema = v * k + ema * one_minus_k
    return ema


def compute_ttm_squeeze(
    candles: list[Candle],
    period: int = 20,
    bb_mult: Decimal = Decimal("2.0"),
    kc_mult: Decimal = Decimal("1.5"),
) -> tuple[Decimal, bool]:
    """Compute TTM Squeeze compression & release score in [0, 1].

    Returns (score, is_currently_squeezed). Rewards deep compression
    (Bollinger Bands inside Keltner Channel) and fresh upward release
    immediately after a squeeze window.
    """
    if len(candles) < period + 2:
        return Decimal("0.3500"), False

    def _window_state(window: list[Candle]) -> tuple[bool, Decimal]:
        closes = [c.close for c in window]
        n = Decimal(str(len(closes)))
        mean = sum(closes, DEC_ZERO) / n
        variance = sum((c - mean) ** 2 for c in closes) / n
        std = Decimal(str(math.sqrt(float(variance))))
        bb_width = Decimal("2") * bb_mult * std

        atr = compute_atr(window, period=len(window) - 1)
        kc_width = Decimal("2") * kc_mult * atr
        if kc_width <= DEC_ZERO:
            return False, DEC_ZERO
        in_sq = bb_width < kc_width
        ratio = DEC_ONE - (bb_width / kc_width)
        return in_sq, ratio

    # Inspect last 6 bars for squeeze persistence and fresh fire
    recent_states: list[tuple[bool, Decimal]] = []
    lookback = min(6, len(candles) - period)
    for offset in range(lookback, 0, -1):
        end_idx = len(candles) - offset + 1
        win = candles[end_idx - period : end_idx]
        recent_states.append(_window_state(win))

    cur_in_sq, cur_ratio = recent_states[-1]
    prev_squeezed_bars = sum(1 for sq, _ in recent_states[:-1] if sq)
    last_bar = candles[-1]
    bullish_release = (
        (not cur_in_sq)
        and prev_squeezed_bars >= 2
        and last_bar.close > last_bar.open
    )

    if bullish_release:
        # Fresh bullish squeeze release scores highest
        score = Decimal("0.82") + Decimal("0.04") * Decimal(
            str(min(prev_squeezed_bars, 4))
        )
        return _clamp01(score), False

    if cur_in_sq:
        # Active compression: stronger ratio + more bars compressed -> higher
        compression_bonus = max(DEC_ZERO, min(Decimal("0.45"), cur_ratio))
        duration_bonus = Decimal("0.05") * Decimal(
            str(min(prev_squeezed_bars + 1, 5))
        )
        return _clamp01(
            Decimal("0.45") + compression_bonus + duration_bonus
        ), True

    # Mild non-squeezed baseline based on relative BB/KC tightness
    tightness = max(
        Decimal("-0.35"), min(Decimal("0.20"), cur_ratio * Decimal("0.5"))
    )
    return _clamp01(Decimal("0.35") + tightness), False


def compute_atr_contraction(
    candles_1h: list[Candle],
) -> tuple[Decimal, Decimal]:
    """Compare short-term ATR(14) vs baseline ATR(50) on 1h candles."""
    if len(candles_1h) < 16:
        return Decimal("0.4500"), DEC_ONE
    atr_short = compute_atr(candles_1h, period=14)
    long_period = min(50, len(candles_1h) - 1)
    atr_long = compute_atr(candles_1h, period=long_period)
    if atr_long <= DEC_ZERO:
        return Decimal("0.4500"), DEC_ONE

    ratio = (atr_short / atr_long).quantize(
        SCORE_QUANT, rounding=ROUND_HALF_UP
    )
    # ratio = 0.55 -> score ~ 0.95; ratio = 1.0 -> 0.50; ratio >= 1.5 -> 0.0
    score = DEC_ONE - ((ratio - Decimal("0.50")) / Decimal("1.00"))
    return _clamp01(score), ratio


def compute_breakout_proximity(
    candles_1h: list[Candle],
    atr_1h: Decimal,
    lookback: int = 20,
) -> Decimal:
    """Measure price proximity to prior 20-bar Donchian high."""
    if len(candles_1h) < lookback + 1 or atr_1h <= DEC_ZERO:
        return Decimal("0.4000")

    prior_high = max(c.high for c in candles_1h[-(lookback + 1) : -1])
    cur_close = candles_1h[-1].close
    dist_atr = (cur_close - prior_high) / atr_1h

    # Sweet spot: pressing resistance [-0.4, +1.4] ATR above prior high
    if Decimal("-0.4") <= dist_atr <= Decimal("1.4"):
        # Peak around +0.4 ATR breakout
        centered = Decimal("1.0") - (
            abs(dist_atr - Decimal("0.4")) / Decimal("2.2")
        )
        return _clamp01(centered)
    if dist_atr > Decimal("1.4"):
        # Penalize overextended parabolic chases
        decay = Decimal("0.65") - (dist_atr - Decimal("1.4")) * Decimal("0.22")
        return _clamp01(decay)
    # Below resistance: gradual falloff
    below_score = Decimal("0.60") + (dist_atr + Decimal("0.4")) * Decimal(
        "0.20"
    )
    return _clamp01(below_score)


def compute_rvol(
    candles: list[Candle],
    period: int = 20,
    interval_seconds: int | None = None,
    now_ms: int | None = None,
    min_elapsed_fraction: Decimal = Decimal("0.20"),
) -> Decimal:
    """Compute hybrid Relative Volume resilient to newly opened partial bars.

    When `interval_seconds` is provided and `candles[-1]` is still open
    (`0 <= now_ms - candles[-1].timestamp < interval_seconds * 1000`), returns
    `max(rvol_closed, rvol_current)` where:
    - `rvol_closed` is the last fully closed bar (`candles[-2]`) vs its prior
      `period` closed bars.
    - `rvol_current` uses the raw in-progress RVOL immediately (catching sudden
      volume explosions) plus a damped time-paced projection once at least
      `min_elapsed_fraction` (default 20%) of the candle has elapsed.

    For closed historical candles (e.g. backtesting) or when `interval_seconds`
    is omitted, evaluates `candles[-1]` directly against its prior `period`.
    """
    if len(candles) < 3:
        return DEC_ONE

    def _bar_rvol(bar_idx: int) -> Decimal:
        start = max(0, bar_idx - period)
        hist = candles[start:bar_idx]
        if not hist:
            return DEC_ONE
        avg_v = sum((c.volume for c in hist), DEC_ZERO) / Decimal(
            str(len(hist))
        )
        if avg_v <= DEC_ZERO:
            return DEC_ONE
        return candles[bar_idx].volume / avg_v

    is_partial = False
    elapsed_frac = DEC_ONE
    if interval_seconds is not None and interval_seconds > 0:
        ref_ms = (
            now_ms
            if now_ms is not None
            else int(datetime.now(UTC).timestamp() * 1000)
        )
        duration_ms = interval_seconds * 1000
        elapsed_ms = ref_ms - candles[-1].timestamp
        if 0 <= elapsed_ms < duration_ms:
            is_partial = True
            elapsed_frac = Decimal(str(elapsed_ms)) / Decimal(str(duration_ms))

    if not is_partial:
        return _bar_rvol(len(candles) - 1).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    rvol_closed = _bar_rvol(len(candles) - 2)
    rvol_cur_raw = _bar_rvol(len(candles) - 1)
    rvol_cur = rvol_cur_raw

    if elapsed_frac >= min_elapsed_fraction:
        projected = rvol_cur_raw / elapsed_frac
        # Shrinkage weight converges toward 1.0 as candle nears close,
        # dampening early-bar projection noise without capping raw surges.
        prior_damp = Decimal("0.15")
        weight = elapsed_frac / (elapsed_frac + prior_damp)
        damped_proj = weight * projected + (DEC_ONE - weight) * DEC_ONE
        rvol_cur = max(rvol_cur_raw, damped_proj)

    return max(rvol_closed, rvol_cur).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def compute_trigger_ibs(
    candles: list[Candle],
    interval_seconds: int | None = None,
    now_ms: int | None = None,
    min_elapsed_fraction: Decimal = Decimal("0.20"),
) -> Decimal:
    """Compute Internal Bar Strength (close - low) / (high - low) in [0, 1].

    Blocks upper-wick bull traps (shooting stars) by measuring how close to
    the bar high the trigger candle closed. When a new live bar has elapsed
    less than `min_elapsed_fraction` and has neither formed half the prior
    range nor dropped into the prior lower half, evaluates `candles[-2]` to
    avoid 1-tick rollover noise.
    """
    if not candles:
        return Decimal("0.5000")

    def _bar_ibs(bar: Candle) -> Decimal:
        rng = bar.high - bar.low
        if rng <= DEC_ZERO:
            return Decimal("0.5000")
        return _clamp01((bar.close - bar.low) / rng)

    if (
        len(candles) >= 2
        and interval_seconds is not None
        and interval_seconds > 0
    ):
        ref_ms = (
            now_ms
            if now_ms is not None
            else int(datetime.now(UTC).timestamp() * 1000)
        )
        duration_ms = interval_seconds * 1000
        elapsed_ms = ref_ms - candles[-1].timestamp
        if 0 <= elapsed_ms < duration_ms:
            elapsed_frac = Decimal(str(elapsed_ms)) / Decimal(str(duration_ms))
            if elapsed_frac < min_elapsed_fraction:
                cur = candles[-1]
                prev = candles[-2]
                cur_rng = cur.high - cur.low
                prev_rng = prev.high - prev.low
                prev_mid = (prev.high + prev.low) / Decimal("2")
                meaningful_move = (
                    prev_rng > DEC_ZERO
                    and cur_rng >= Decimal("0.50") * prev_rng
                ) or cur.close < prev_mid
                if not meaningful_move:
                    return _bar_ibs(prev)

    return _bar_ibs(candles[-1])


def _rvol_to_score(rvol_15m: Decimal, rvol_1h: Decimal) -> Decimal:
    """Map 15m and 1h RVOL into a smooth log-saturated score in [0, 1]."""
    peak_rvol = max(rvol_15m, rvol_1h)
    blended = rvol_15m * Decimal("0.55") + rvol_1h * Decimal("0.45")
    effective = max(blended, peak_rvol * Decimal("0.85"))
    if effective <= Decimal("0.5"):
        return Decimal("0.0500")
    # log1p mapping: 1.0 -> ~0.25, 2.5 -> ~0.72, 4.0+ -> ~0.95+
    val = math.log1p(float(effective - Decimal("0.5"))) / math.log1p(4.0)
    return _clamp01(Decimal(str(val)))


def compute_cvd_divergence(
    candles_1h: list[Candle],
    recent_trades: list[TradeTick],
) -> Decimal:
    """Estimate spot buying accumulation via CLV kline CVD + recent trades."""
    clv_score = DEC_HALF
    if len(candles_1h) >= 6:
        window = candles_1h[-12:]
        signed_vol = DEC_ZERO
        total_vol = DEC_ZERO
        for bar in window:
            bar_range = bar.high - bar.low
            if bar_range > DEC_ZERO:
                clv = ((bar.close - bar.low) - (bar.high - bar.close)) / (
                    bar_range
                )
            else:
                clv = DEC_ZERO
            signed_vol += bar.volume * clv
            total_vol += bar.volume
        if total_vol > DEC_ZERO:
            clv_ratio = signed_vol / total_vol  # in [-1, 1]
            # Divergence bonus when price stayed flat while CVD accumulated
            first_c = window[0].close
            last_c = window[-1].close
            price_chg = (
                (last_c - first_c) / first_c
                if first_c > DEC_ZERO
                else DEC_ZERO
            )
            div_bonus = (
                Decimal("0.12")
                if clv_ratio > Decimal("0.15")
                and Decimal("-0.02") <= price_chg <= Decimal("0.04")
                else DEC_ZERO
            )
            clv_score = _clamp01(
                DEC_HALF + clv_ratio * Decimal("0.45") + div_bonus
            )

    if not recent_trades:
        return clv_score

    buy_vol = sum(
        (t.size for t in recent_trades if t.side.lower() == "buy"), DEC_ZERO
    )
    sell_vol = sum(
        (t.size for t in recent_trades if t.side.lower() != "buy"), DEC_ZERO
    )
    tot_t = buy_vol + sell_vol
    if tot_t <= DEC_ZERO:
        return clv_score
    taker_ratio = (buy_vol - sell_vol) / tot_t  # [-1, 1]
    taker_score = _clamp01(DEC_HALF + taker_ratio * Decimal("0.50"))
    return _clamp01(
        clv_score * Decimal("0.60") + taker_score * Decimal("0.40")
    )


def compute_orderbook_metrics(
    orderbook: OrderBookSnapshot | None,
    order_notional_usd: Decimal = Decimal("50.00"),
) -> tuple[Decimal, Decimal]:
    """Compute top-N weighted bid/ask imbalance [0,1] and slippage in bps."""
    if orderbook is None or not orderbook.bids or not orderbook.asks:
        return DEC_HALF, Decimal("10.00")

    bid_weighted = DEC_ZERO
    ask_weighted = DEC_ZERO
    depth = min(10, len(orderbook.bids), len(orderbook.asks))
    for idx in range(depth):
        weight = DEC_ONE / Decimal(str(idx + 1))
        bid_weighted += weight * orderbook.bids[idx].size
        ask_weighted += weight * orderbook.asks[idx].size

    tot_w = bid_weighted + ask_weighted
    if tot_w > DEC_ZERO:
        obi = (bid_weighted - ask_weighted) / tot_w  # [-1, 1]
        obi_score = _clamp01(DEC_HALF + obi * Decimal("0.50"))
    else:
        obi_score = DEC_HALF

    # Simulate buying `order_notional_usd` across ask ladder
    best_ask = orderbook.asks[0].price
    if best_ask <= DEC_ZERO:
        return obi_score, Decimal("999.00")

    rem_usd = order_notional_usd
    filled_qty = DEC_ZERO
    spent_usd = DEC_ZERO
    for lvl in orderbook.asks:
        if rem_usd <= DEC_ZERO:
            break
        lvl_notional = lvl.price * lvl.size
        take_usd = min(rem_usd, lvl_notional)
        if lvl.price > DEC_ZERO:
            filled_qty += take_usd / lvl.price
            spent_usd += take_usd
            rem_usd -= take_usd

    if rem_usd > DEC_ZERO or filled_qty <= DEC_ZERO:
        # Orderbook too thin to absorb order
        return obi_score, Decimal("500.00")

    vwap = spent_usd / filled_qty
    slippage_bps = ((vwap - best_ask) / best_ask) * Decimal("10000")
    slippage_bps = max(DEC_ZERO, slippage_bps).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return obi_score, slippage_bps


def compute_derivatives_scores(
    derivatives: DerivativesMetrics,
) -> tuple[Decimal, Decimal]:
    """Score linear OI surge and dynamic-TWAP normalized funding squeeze."""
    if not derivatives.has_linear_contract:
        return DEC_HALF, DEC_HALF

    # 1. OI Surge: +0% -> 0.45, +8% -> 0.85, +15%+ -> 1.0, -5% -> 0.15
    oi_chg = derivatives.open_interest_change_4h_pct
    oi_raw = Decimal("0.45") + (oi_chg / Decimal("20.0"))
    oi_score = _clamp01(oi_raw)

    # 2. Funding Squeeze Bias (8h-normalized rate):
    # Negative funding (-0.0001 to -0.0008) + rising OI = prime short squeeze
    # Extreme positive (> +0.0005 per 8h) = crowded longs penalty
    f8 = derivatives.funding_rate_8h_equiv
    if f8 < Decimal("-0.00005"):
        # Short-squeeze territory
        squeeze_boost = min(Decimal("0.45"), abs(f8) * Decimal("1200"))
        oi_confirm = Decimal("0.10") if oi_chg > Decimal("2.0") else DEC_ZERO
        fund_score = _clamp01(Decimal("0.55") + squeeze_boost + oi_confirm)
    elif f8 <= Decimal("0.00025"):
        # Healthy neutral-to-mildly-positive funding
        shift_bonus = (
            Decimal("0.08")
            if derivatives.funding_rate_shift_8h < DEC_ZERO
            else DEC_ZERO
        )
        fund_score = _clamp01(Decimal("0.55") + shift_bonus)
    else:
        # Overheated long positioning penalty
        excess = (f8 - Decimal("0.00025")) * Decimal("800")
        fund_score = _clamp01(Decimal("0.45") - excess)

    return oi_score, fund_score


class PlattCalibrator:
    """Calibrated logistic probability model mapping raw scores to [0, 1]."""

    def __init__(
        self,
        slope: float = 6.5,
        intercept: float = -3.65,
    ) -> None:
        self.slope = slope
        self.intercept = intercept

    def predict(self, raw_score: Decimal) -> Decimal:
        """Apply calibrated sigmoid P = 1 / (1 + exp(-(a * s + b)))."""
        z = self.slope * float(raw_score) + self.intercept
        # Numerically stable sigmoid
        if z >= 0:
            prob = 1.0 / (1.0 + math.exp(-z))
        else:
            ez = math.exp(z)
            prob = ez / (1.0 + ez)
        return _clamp01(Decimal(str(prob)))

    def fit(
        self,
        raw_scores: list[Decimal],
        labels: list[int],
        lr: float = 0.25,
        l2_reg: float = 0.01,
        epochs: int = 400,
    ) -> tuple[float, float]:
        """Fit Platt scaling (slope, intercept) via L2 logistic regression."""
        if len(raw_scores) < 10 or len(raw_scores) != len(labels):
            return self.slope, self.intercept

        xs = [float(s) for s in raw_scores]
        ys = [1.0 if y > 0 else 0.0 for y in labels]
        n = float(len(xs))

        # Target smoothing (Platt 1999) prevents infinite weights
        n_pos = sum(ys)
        n_neg = n - n_pos
        if n_pos == 0.0 or n_neg == 0.0:
            return self.slope, self.intercept

        t_pos = (n_pos + 1.0) / (n_pos + 2.0)
        t_neg = 1.0 / (n_neg + 2.0)
        targets = [t_pos if y > 0.5 else t_neg for y in ys]

        a = self.slope
        b = self.intercept
        for _ in range(epochs):
            grad_a = 0.0
            grad_b = 0.0
            for x, t in zip(xs, targets, strict=True):
                z = max(-30.0, min(30.0, a * x + b))
                p = 1.0 / (1.0 + math.exp(-z))
                diff = p - t
                grad_a += diff * x
                grad_b += diff
            grad_a = grad_a / n + l2_reg * (a - 6.5)
            grad_b = grad_b / n + l2_reg * (b + 3.65)
            a -= lr * grad_a
            b -= lr * grad_b

        self.slope = max(0.5, a)
        self.intercept = b
        return self.slope, self.intercept


class BreakoutProbabilityEngine:
    """Computes calibrated altcoin breakout probabilities and trade levels."""

    def __init__(
        self,
        settings: Settings,
        weights: dict[str, Decimal] | None = None,
        calibrator: PlattCalibrator | None = None,
    ) -> None:
        self.settings = settings
        self.weights = (
            dict(weights)
            if weights is not None
            else dict(DEFAULT_FEATURE_WEIGHTS)
        )
        self.calibrator = calibrator or PlattCalibrator()

    def extract_features(
        self,
        data: SymbolMarketData,
        now_ms: int | None = None,
    ) -> tuple[FeatureBreakdown, Decimal]:
        """Compute full feature breakdown and expected slippage bps."""
        sq_15m, sq_act_15m = compute_ttm_squeeze(data.klines_15m)
        sq_1h, sq_act_1h = compute_ttm_squeeze(data.klines_1h)
        sq_4h, sq_act_4h = compute_ttm_squeeze(data.klines_4h)
        squeeze_score = _clamp01(
            sq_15m * Decimal("0.25")
            + sq_1h * Decimal("0.40")
            + sq_4h * Decimal("0.35")
        )

        atr_1h = compute_atr(data.klines_1h, period=14)
        atr_contraction, atr_ratio = compute_atr_contraction(data.klines_1h)
        breakout_prox = compute_breakout_proximity(data.klines_1h, atr_1h)

        rvol_15m = compute_rvol(
            data.klines_15m,
            period=20,
            interval_seconds=900,
            now_ms=now_ms,
        )
        rvol_1h = compute_rvol(
            data.klines_1h,
            period=20,
            interval_seconds=3600,
            now_ms=now_ms,
        )
        rvol_score = _rvol_to_score(rvol_15m, rvol_1h)
        ibs_15m = compute_trigger_ibs(
            data.klines_15m,
            interval_seconds=900,
            now_ms=now_ms,
        )
        ibs_1h = compute_trigger_ibs(
            data.klines_1h,
            interval_seconds=3600,
            now_ms=now_ms,
        )

        cvd_score = compute_cvd_divergence(data.klines_1h, data.recent_trades)
        obi_score, slippage_bps = compute_orderbook_metrics(
            data.orderbook,
            order_notional_usd=self.settings.BREAKOUT_MAX_SINGLE_POSITION_USD,
        )
        oi_score, fund_score = compute_derivatives_scores(data.derivatives)

        breakdown = FeatureBreakdown(
            squeeze_score=squeeze_score,
            atr_contraction=atr_contraction,
            breakout_proximity=breakout_prox,
            rvol_score=rvol_score,
            cvd_divergence=cvd_score,
            orderbook_imbalance=obi_score,
            oi_surge_score=oi_score,
            funding_squeeze_score=fund_score,
            rvol_15m=rvol_15m,
            rvol_1h=rvol_1h,
            ibs_15m=ibs_15m,
            ibs_1h=ibs_1h,
            atr_1h=atr_1h,
            atr_ratio=atr_ratio,
            squeeze_active_15m=sq_act_15m,
            squeeze_active_1h=sq_act_1h,
            squeeze_active_4h=sq_act_4h,
            oi_change_4h_pct=data.derivatives.open_interest_change_4h_pct,
            funding_rate_8h_equiv=data.derivatives.funding_rate_8h_equiv,
            has_derivatives=data.derivatives.has_linear_contract,
        )
        return breakdown, slippage_bps

    def compute_raw_score(self, breakdown: FeatureBreakdown) -> Decimal:
        """Compute weighted composite raw score in [0, 1]."""
        feature_map: dict[str, Decimal] = {
            "squeeze_score": breakdown.squeeze_score,
            "atr_contraction": breakdown.atr_contraction,
            "breakout_proximity": breakdown.breakout_proximity,
            "rvol_score": breakdown.rvol_score,
            "cvd_divergence": breakdown.cvd_divergence,
            "orderbook_imbalance": breakdown.orderbook_imbalance,
            "oi_surge_score": breakdown.oi_surge_score,
            "funding_squeeze_score": breakdown.funding_squeeze_score,
        }

        if not breakdown.has_derivatives:
            active_keys = [
                k
                for k in feature_map
                if k not in ("oi_surge_score", "funding_squeeze_score")
            ]
        else:
            active_keys = list(feature_map.keys())

        total_weight = sum(
            (self.weights.get(k, DEC_ZERO) for k in active_keys), DEC_ZERO
        )
        if total_weight <= DEC_ZERO:
            return DEC_HALF

        weighted_sum = sum(
            (
                feature_map[k] * self.weights.get(k, DEC_ZERO)
                for k in active_keys
            ),
            DEC_ZERO,
        )
        return _clamp01(weighted_sum / total_weight)

    def build_trade_plan(
        self,
        entry_price: Decimal,
        atr_1h: Decimal,
        tick_size: Decimal,
    ) -> tuple[Decimal, Decimal, list[TakeProfitTier]]:
        """Construct quantized entry, ATR stop-loss, and tiered TPs."""
        q_entry = quantize_price(entry_price, tick_size)

        # ATR-based stop bounded between 1.5% and 4.5% below entry
        min_stop = q_entry * Decimal("0.955")
        max_stop = q_entry * Decimal("0.985")
        if atr_1h > DEC_ZERO:
            atr_stop = q_entry - Decimal("2.0") * atr_1h
        else:
            atr_stop = q_entry * Decimal("0.965")
        clamped_stop = max(min_stop, min(max_stop, atr_stop))
        q_stop = quantize_price(clamped_stop, tick_size)
        if q_stop >= q_entry:
            q_stop = quantize_price(q_entry * Decimal("0.97"), tick_size)

        tiers: list[TakeProfitTier] = []
        for idx, (target_pct, frac) in enumerate(DEFAULT_TP_TIERS, start=1):
            raw_tp = q_entry * (DEC_ONE + target_pct)
            q_tp = quantize_price(raw_tp, tick_size)
            tiers.append(
                TakeProfitTier(
                    tier=idx,
                    target_pct=(target_pct * Decimal("100")).quantize(
                        Decimal("0.1")
                    ),
                    target_price=q_tp,
                    sell_fraction=frac,
                    filled=False,
                )
            )
        return q_entry, q_stop, tiers

    def score_symbol(
        self,
        data: SymbolMarketData,
        probability_threshold: Decimal | None = None,
        timestamp: str | None = None,
    ) -> BreakoutSignal:
        """Produce a calibrated BreakoutSignal with entry guards & TP plan."""
        ts = timestamp or datetime.now(UTC).isoformat()
        threshold = (
            probability_threshold
            if probability_threshold is not None
            else self.settings.BREAKOUT_PROBABILITY_THRESHOLD
        )

        breakdown, slippage_bps = self.extract_features(data)
        raw_score = self.compute_raw_score(breakdown)
        probability = self.calibrator.predict(raw_score)

        cand = data.candidate
        base_entry = (
            cand.ask_price if cand.ask_price > DEC_ZERO else cand.last_price
        )
        entry_price, stop_loss, tp_tiers = self.build_trade_plan(
            entry_price=base_entry,
            atr_1h=breakdown.atr_1h,
            tick_size=cand.tick_size,
        )

        rejections: list[str] = []
        if len(data.klines_1h) < 22:
            rejections.append("insufficient_1h_history")
        if probability < threshold:
            rejections.append(
                f"probability_below_threshold({probability}<{threshold})"
            )
        if breakdown.rvol_15m < Decimal(
            "1.80"
        ) and breakdown.rvol_1h < Decimal("2.00"):
            rejections.append("insufficient_rvol_confirmation")
        min_ibs = self.settings.BREAKOUT_MIN_TRIGGER_IBS
        if breakdown.ibs_1h < min_ibs:
            rejections.append(
                f"trigger_ibs_below_threshold({breakdown.ibs_1h}<{min_ibs})"
            )
        if cand.spread_bps > self.settings.BREAKOUT_MAX_SPREAD_BPS:
            rejections.append(f"spread_too_wide({cand.spread_bps}bps)")
        if slippage_bps > self.settings.BREAKOUT_MAX_SLIPPAGE_BPS:
            rejections.append(f"slippage_too_high({slippage_bps}bps)")

        return BreakoutSignal(
            timestamp=ts,
            symbol=cand.symbol,
            probability=probability,
            raw_score=raw_score,
            feature_breakdown=breakdown,
            suggested_entry=entry_price,
            stop_loss=stop_loss,
            take_profit_tiers=tp_tiers,
            atr_1h=breakdown.atr_1h,
            spread_bps=cand.spread_bps,
            expected_slippage_bps=slippage_bps,
            turnover_24h_usd=cand.turnover_24h_usd,
            is_actionable=len(rejections) == 0,
            rejection_reasons=rejections,
        )

    def score_batch(
        self,
        market_data_list: list[SymbolMarketData],
        probability_threshold: Decimal | None = None,
    ) -> list[BreakoutSignal]:
        """Score a batch of symbols and rank descending by probability."""
        signals = [
            self.score_symbol(
                item, probability_threshold=probability_threshold
            )
            for item in market_data_list
        ]
        signals.sort(
            key=lambda s: (s.is_actionable, s.probability, s.raw_score),
            reverse=True,
        )
        return signals
