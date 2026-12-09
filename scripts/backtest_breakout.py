#!/usr/bin/env python3
"""Historical Walk-Forward Backtest & Calibration for Altcoin Breakout Engine.

Fetches historical Bybit API v5 klines (1h) and linear perpetual Open Interest
/ Funding Rate series across a basket of liquid altcoins, evaluates strict
point-in-time breakout features (zero look-ahead), fits Platt probability
calibration on an in-sample split, and simulates full tiered Take-Profit
(+8%/+15%/+25%) + ATR trailing stop-loss execution out-of-sample.
"""

import argparse
import asyncio
import json
import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx

from financial_bot.config import Settings
from financial_bot.domain.breakout import (
    BreakoutSignal,
    Candle,
    DerivativesMetrics,
    SymbolMarketData,
    UniverseCandidate,
)
from financial_bot.services.breakout_scorer import (
    BreakoutProbabilityEngine,
    PlattCalibrator,
)

DEFAULT_SYMBOLS: list[str] = [
    "SOLUSDT",
    "SUIUSDT",
    "AVAXUSDT",
    "DOGEUSDT",
    "NEARUSDT",
    "LINKUSDT",
    "AAVEUSDT",
    "APTUSDT",
    "ARBUSDT",
    "OPUSDT",
    "WIFUSDT",
    "INJUSDT",
]

DEC_ZERO = Decimal("0")
DEC_ONE = Decimal("1")


@dataclass
class SamplePoint:
    """Point-in-time feature sample with forward path-dependent outcome."""

    symbol: str
    timestamp: int
    bar_index: int
    raw_score: Decimal
    rvol_1h: Decimal
    signal: BreakoutSignal
    hit_target_before_stop: int
    max_up_pct: Decimal
    forward_bars: list[Candle]


@dataclass
class SimulatedTrade:
    """Completed backtest trade record."""

    symbol: str
    entry_ts: int
    exit_ts: int
    entry_price: Decimal
    probability: Decimal
    pnl_usd: Decimal
    return_pct: Decimal
    exit_reason: str
    tp1_hit: bool = False


async def _fetch_paginated_klines(
    client: httpx.AsyncClient,
    symbol: str,
    interval: str = "60",
    total_bars: int = 500,
) -> list[Candle]:
    """Fetch up to `total_bars` historical spot candles from Bybit v5."""
    all_rows: dict[int, Candle] = {}
    end_ms: int | None = None
    remaining = total_bars

    while remaining > 0:
        batch = min(200, remaining)
        params: dict[str, Any] = {
            "category": "spot",
            "symbol": symbol,
            "interval": interval,
            "limit": batch,
        }
        if end_ms is not None:
            params["end"] = end_ms

        resp = await client.get("/v5/market/kline", params=params)
        resp.raise_for_status()
        payload = resp.json()
        if int(payload.get("retCode", -1)) != 0:
            break
        raw_list = payload.get("result", {}).get("list", [])
        if not raw_list:
            break

        oldest_ts: int | None = None
        for row in raw_list:
            ts = int(row[0])
            all_rows[ts] = Candle(
                timestamp=ts,
                open=Decimal(str(row[1])),
                high=Decimal(str(row[2])),
                low=Decimal(str(row[3])),
                close=Decimal(str(row[4])),
                volume=Decimal(str(row[5])),
                turnover=Decimal(str(row[6])) if len(row) > 6 else DEC_ZERO,
            )
            if oldest_ts is None or ts < oldest_ts:
                oldest_ts = ts

        if oldest_ts is None or len(raw_list) < batch:
            break
        end_ms = oldest_ts - 1
        remaining -= len(raw_list)
        await asyncio.sleep(0.05)

    return [all_rows[ts] for ts in sorted(all_rows.keys())]


async def _fetch_linear_oi_map(
    client: httpx.AsyncClient,
    symbol: str,
    limit: int = 200,
) -> dict[int, Decimal]:
    """Fetch historical 1h linear Open Interest keyed by timestamp."""
    try:
        resp = await client.get(
            "/v5/market/open-interest",
            params={
                "category": "linear",
                "symbol": symbol,
                "intervalTime": "1h",
                "limit": limit,
            },
        )
        resp.raise_for_status()
        payload = resp.json()
        if int(payload.get("retCode", -1)) != 0:
            return {}
        return {
            int(row["timestamp"]): Decimal(str(row["openInterest"]))
            for row in payload.get("result", {}).get("list", [])
        }
    except Exception:
        return {}


async def _fetch_funding_history(
    client: httpx.AsyncClient,
    symbol: str,
    limit: int = 100,
) -> list[tuple[int, Decimal]]:
    """Fetch historical linear funding settlements ordered oldest -> newest."""
    try:
        resp = await client.get(
            "/v5/market/funding/history",
            params={"category": "linear", "symbol": symbol, "limit": limit},
        )
        resp.raise_for_status()
        payload = resp.json()
        if int(payload.get("retCode", -1)) != 0:
            return []
        items = [
            (int(r["fundingRateTimestamp"]), Decimal(str(r["fundingRate"])))
            for r in payload.get("result", {}).get("list", [])
        ]
        items.sort(key=lambda x: x[0])
        return items
    except Exception:
        return []


def _aggregate_4h_candles(candles_1h: list[Candle]) -> list[Candle]:
    """Build point-in-time 4h bars strictly from prior 1h bars."""
    bars_4h: list[Candle] = []
    for i in range(0, len(candles_1h), 4):
        chunk = candles_1h[i : i + 4]
        if len(chunk) < 4:
            break
        bars_4h.append(
            Candle(
                timestamp=chunk[0].timestamp,
                open=chunk[0].open,
                high=max(c.high for c in chunk),
                low=min(c.low for c in chunk),
                close=chunk[-1].close,
                volume=sum((c.volume for c in chunk), DEC_ZERO),
                turnover=sum((c.turnover for c in chunk), DEC_ZERO),
            )
        )
    return bars_4h


def _lookup_derivatives_at(
    ts: int,
    oi_map: dict[int, Decimal],
    funding_hist: list[tuple[int, Decimal]],
) -> DerivativesMetrics:
    """Construct zero-look-ahead derivatives metrics at timestamp `ts`."""
    has_deriv = bool(oi_map or funding_hist)
    if not has_deriv:
        return DerivativesMetrics(has_linear_contract=False)

    oi_now = oi_map.get(ts, DEC_ZERO)
    oi_prev = oi_map.get(ts - 4 * 3600 * 1000, DEC_ZERO)
    oi_chg = DEC_ZERO
    if oi_now > DEC_ZERO and oi_prev > DEC_ZERO:
        oi_chg = ((oi_now - oi_prev) / oi_prev * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    past_fund = [rate for fts, rate in funding_hist if fts <= ts]
    f_now = past_fund[-1] if past_fund else DEC_ZERO
    f_shift = DEC_ZERO
    if len(past_fund) >= 4:
        avg_prev = sum(past_fund[-4:-1], DEC_ZERO) / Decimal("3")
        f_shift = (f_now - avg_prev).quantize(Decimal("0.00000001"))

    return DerivativesMetrics(
        has_linear_contract=True,
        open_interest=oi_now,
        open_interest_change_4h_pct=oi_chg,
        funding_rate_raw=f_now,
        funding_interval_hours=8,
        funding_rate_8h_equiv=f_now,
        funding_rate_shift_8h=f_shift,
    )


def _infer_tick_size(price: Decimal) -> Decimal:
    """Infer reasonable spot tick size for quantization."""
    if price >= Decimal("100"):
        return Decimal("0.01")
    if price >= Decimal("1"):
        return Decimal("0.001")
    if price >= Decimal("0.01"):
        return Decimal("0.0001")
    return Decimal("0.000001")


def _evaluate_outcome(
    entry: Decimal,
    stop_loss: Decimal,
    forward_bars: list[Candle],
    target_pct: Decimal = Decimal("0.08"),
) -> tuple[int, Decimal]:
    """Return (hit_target_before_stop, max_upside_pct) over horizon."""
    target_price = entry * (DEC_ONE + target_pct)
    max_high = entry
    hit = 0
    for bar in forward_bars:
        if bar.high > max_high:
            max_high = bar.high
        if bar.low <= stop_loss:
            break
        if bar.high >= target_price:
            hit = 1
            break
    max_up = ((max_high - entry) / entry * Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return hit, max_up


def simulate_trade_path(
    sample: SamplePoint,
    notional_usd: Decimal,
    fee_rate: Decimal = Decimal("0.001"),
    slippage_rate: Decimal = Decimal("0.001"),
) -> SimulatedTrade:
    """Simulate tiered TP (+8%, +15%, +25%) + ATR trailing stop on bars."""
    sig = sample.signal
    entry = sig.suggested_entry * (DEC_ONE + slippage_rate)
    qty_init = notional_usd / entry
    rem_qty = qty_init
    trail_stop = sig.stop_loss
    highest = entry
    atr = sig.atr_1h if sig.atr_1h > DEC_ZERO else entry * Decimal("0.02")
    tiers = [t.model_copy() for t in sig.take_profit_tiers]

    realized_pnl = DEC_ZERO
    exit_ts = sample.timestamp
    exit_reason = "horizon_close"

    for bar in sample.forward_bars:
        exit_ts = bar.timestamp
        # 1. Conservative intra-bar check: stop-loss checked against bar.low
        if bar.low <= trail_stop:
            exec_p = trail_stop * (DEC_ONE - slippage_rate)
            gross = (exec_p - entry) * rem_qty
            fees = (entry + exec_p) * rem_qty * fee_rate
            realized_pnl += gross - fees
            rem_qty = DEC_ZERO
            exit_reason = (
                "trailing_stop" if trail_stop > sig.stop_loss else "stop_loss"
            )
            break

        if bar.high > highest:
            highest = bar.high

        # 2. Tiered take-profits against bar.high
        for tier in tiers:
            if tier.filled or rem_qty <= DEC_ZERO:
                continue
            if bar.high >= tier.target_price:
                unfilled = sum(1 for t in tiers if not t.filled) - 1
                slice_qty = (
                    rem_qty
                    if unfilled == 0
                    else min(rem_qty, qty_init * tier.sell_fraction)
                )
                exec_p = tier.target_price * (DEC_ONE - slippage_rate)
                gross = (exec_p - entry) * slice_qty
                fees = (entry + exec_p) * slice_qty * fee_rate
                realized_pnl += gross - fees
                rem_qty -= slice_qty
                tier.filled = True
                exit_reason = f"tp_tier_{tier.tier}"
                if tier.tier == 1:
                    trail_stop = max(trail_stop, entry * Decimal("1.003"))

        if rem_qty <= DEC_ZERO:
            break

        # 3. ATR trailing stop ratchet
        any_tp = any(t.filled for t in tiers)
        if any_tp or highest >= entry + Decimal("1.5") * atr:
            mult = Decimal("1.5") if any_tp else Decimal("2.0")
            trail_stop = max(trail_stop, highest - mult * atr)

    # Close any residual runner at end of 24h-48h simulation window
    if rem_qty > DEC_ZERO and sample.forward_bars:
        close_p = sample.forward_bars[-1].close * (DEC_ONE - slippage_rate)
        gross = (close_p - entry) * rem_qty
        fees = (entry + close_p) * rem_qty * fee_rate
        realized_pnl += gross - fees

    ret_pct = (
        (realized_pnl / notional_usd) * Decimal("100")
        if notional_usd > DEC_ZERO
        else DEC_ZERO
    )
    return SimulatedTrade(
        symbol=sample.symbol,
        entry_ts=sample.timestamp,
        exit_ts=exit_ts,
        entry_price=entry,
        probability=sig.probability,
        pnl_usd=realized_pnl.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        return_pct=ret_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        exit_reason=exit_reason,
        tp1_hit=tiers[0].filled if tiers else False,
    )


def compute_brier_score(probs: list[Decimal], labels: list[int]) -> float:
    """Compute mean squared probability error (lower is better)."""
    if not probs:
        return 0.0
    total = sum(
        (float(p) - float(y)) ** 2 for p, y in zip(probs, labels, strict=True)
    )
    return round(total / len(probs), 5)


def run_portfolio_simulation(
    samples: list[SamplePoint],
    calibrator: PlattCalibrator,
    threshold: Decimal,
    min_trigger_ibs: Decimal = Decimal("0.75"),
    starting_capital: Decimal = Decimal("1000.00"),
    max_concurrent: int = 3,
    cooldown_hours: int = 4,
) -> dict[str, Any]:
    """Simulate chronological out-of-sample breakout portfolio at threshold."""
    ordered = sorted(samples, key=lambda s: s.timestamp)
    equity = starting_capital
    peak_equity = starting_capital
    max_dd_pct = Decimal("0.00")

    active_until: dict[str, int] = {}
    cooldown_until: dict[str, int] = {}
    trades: list[SimulatedTrade] = []

    for smp in ordered:
        ts = smp.timestamp
        # Expire closed positions
        active_until = {k: v for k, v in active_until.items() if v > ts}
        if smp.symbol in active_until:
            continue
        if cooldown_until.get(smp.symbol, 0) > ts:
            continue
        if len(active_until) >= max_concurrent:
            continue

        prob = calibrator.predict(smp.raw_score)
        if (
            prob < threshold
            or smp.rvol_1h < Decimal("1.80")
            or smp.signal.feature_breakdown.ibs_1h < min_trigger_ibs
        ):
            continue

        notional = min(
            equity / Decimal(str(max_concurrent)),
            starting_capital * Decimal("0.35"),
        )
        if notional < Decimal("10.00"):
            continue

        smp.signal.probability = prob
        tr = simulate_trade_path(smp, notional_usd=notional)
        trades.append(tr)
        equity += tr.pnl_usd
        if equity > peak_equity:
            peak_equity = equity
        if peak_equity > DEC_ZERO:
            dd = ((peak_equity - equity) / peak_equity) * Decimal("100")
            if dd > max_dd_pct:
                max_dd_pct = dd

        active_until[smp.symbol] = tr.exit_ts
        cooldown_until[smp.symbol] = tr.exit_ts + cooldown_hours * 3600 * 1000

    n_trades = len(trades)
    wins = [t for t in trades if t.pnl_usd > DEC_ZERO]
    losses = [t for t in trades if t.pnl_usd <= DEC_ZERO]
    gross_win = sum((t.pnl_usd for t in wins), DEC_ZERO)
    gross_loss = abs(sum((t.pnl_usd for t in losses), DEC_ZERO))
    pf = (
        float(gross_win / gross_loss)
        if gross_loss > DEC_ZERO
        else (99.0 if gross_win > DEC_ZERO else 0.0)
    )
    tp_hits = sum(1 for t in trades if t.tp1_hit)
    total_ret = ((equity - starting_capital) / starting_capital) * Decimal(
        "100"
    )
    return {
        "threshold": str(threshold),
        "trades": n_trades,
        "precision_tp1_hit_pct": round((tp_hits / n_trades * 100), 2)
        if n_trades
        else 0.0,
        "win_rate_pct": round((len(wins) / n_trades * 100), 2)
        if n_trades
        else 0.0,
        "profit_factor": round(pf, 2),
        "total_return_pct": float(
            total_ret.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ),
        "max_drawdown_pct": float(
            max_dd_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ),
        "ending_equity_usd": float(
            equity.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ),
    }


def _generate_offline_candles(
    symbol_idx: int, total_bars: int = 360
) -> list[Candle]:
    """Generate synthetic altcoin candles with squeeze->pump regimes."""
    candles: list[Candle] = []
    price = Decimal("20.00") + Decimal(str(symbol_idx * 10))
    for i in range(total_bars):
        ts = 1700000000000 + i * 3600000
        phase = (i + symbol_idx * 17) % 72
        if phase < 30:
            # Volatility compression coil
            drift = Decimal(str(math.sin(i * 0.4) * 0.002))
            rng = Decimal("0.004")
            vol = Decimal("1000")
        elif phase == 30:
            # Breakout trigger bar with volume surge
            drift = Decimal("0.018")
            rng = Decimal("0.012")
            vol = Decimal("3600")
        elif 31 <= phase <= 42:
            # Asymmetric continuation pump (+12% to +22%)
            drift = Decimal("0.014")
            rng = Decimal("0.015")
            vol = Decimal("2400")
        else:
            # Mean-reverting pullback / chop
            drift = Decimal(str(math.cos(i * 0.6) * 0.012 - 0.003))
            rng = Decimal("0.018")
            vol = Decimal("1300")

        o = price
        c = max(Decimal("1.0"), o * (DEC_ONE + drift))
        h = max(o, c) * (DEC_ONE + rng)
        low = min(o, c) * (DEC_ONE - rng)
        candles.append(
            Candle(
                timestamp=ts,
                open=o.quantize(Decimal("0.001")),
                high=h.quantize(Decimal("0.001")),
                low=low.quantize(Decimal("0.001")),
                close=c.quantize(Decimal("0.001")),
                volume=vol,
                turnover=vol * c,
            )
        )
        price = c
    return candles


async def run_backtest(
    symbols: list[str],
    bars: int = 450,
    horizon_hours: int = 24,
    offline: bool = False,
) -> dict[str, Any]:
    """Collect historical data, calibrate Platt model, and evaluate OOS."""
    settings = Settings()
    scorer = BreakoutProbabilityEngine(settings=settings)
    samples: list[SamplePoint] = []

    if offline:
        series_map: dict[
            str,
            tuple[list[Candle], dict[int, Decimal], list[tuple[int, Decimal]]],
        ] = {
            sym: (_generate_offline_candles(idx, bars), {}, [])
            for idx, sym in enumerate(symbols)
        }
    else:
        series_map = {}
        async with httpx.AsyncClient(
            base_url=settings.BYBIT_PUBLIC_API_BASE_URL,
            timeout=httpx.Timeout(15.0),
        ) as client:
            for sym in symbols:
                k1h = await _fetch_paginated_klines(
                    client, sym, interval="60", total_bars=bars
                )
                oi_map = await _fetch_linear_oi_map(client, sym, limit=200)
                f_hist = await _fetch_funding_history(client, sym, limit=100)
                if len(k1h) >= 100:
                    series_map[sym] = (k1h, oi_map, f_hist)

    for sym, (k1h, oi_map, f_hist) in series_map.items():
        base = sym.replace("USDT", "")
        pair = f"{base}/USDT"
        for idx in range(60, len(k1h) - horizon_hours - 1):
            win_1h = k1h[idx - 60 : idx + 1]
            win_4h = _aggregate_4h_candles(win_1h)
            cur = win_1h[-1]
            tick = _infer_tick_size(cur.close)
            cand = UniverseCandidate(
                symbol=pair,
                exchange_symbol=sym,
                base_coin=base,
                last_price=cur.close,
                bid_price=cur.close,
                ask_price=cur.close,
                spread_bps=Decimal("5.00"),
                turnover_24h_usd=Decimal("25000000.00"),
                price_change_24h_pct=Decimal("2.00"),
                step_size=Decimal("0.001"),
                tick_size=tick,
                min_notional=Decimal("5.00"),
                has_linear_contract=bool(oi_map or f_hist),
            )
            deriv = _lookup_derivatives_at(cur.timestamp, oi_map, f_hist)
            md = SymbolMarketData(
                candidate=cand,
                klines_15m=win_1h[-40:],
                klines_1h=win_1h,
                klines_4h=win_4h,
                derivatives=deriv,
            )
            sig = scorer.score_symbol(md)
            fwd = k1h[idx + 1 : idx + 1 + horizon_hours]
            hit, max_up = _evaluate_outcome(
                entry=sig.suggested_entry,
                stop_loss=sig.stop_loss,
                forward_bars=fwd,
            )
            samples.append(
                SamplePoint(
                    symbol=pair,
                    timestamp=cur.timestamp,
                    bar_index=idx,
                    raw_score=sig.raw_score,
                    rvol_1h=sig.feature_breakdown.rvol_1h,
                    signal=sig,
                    hit_target_before_stop=hit,
                    max_up_pct=max_up,
                    forward_bars=fwd,
                )
            )

    samples.sort(key=lambda s: s.timestamp)
    split_idx = int(len(samples) * 0.60)
    train_samples = samples[:split_idx]
    test_samples = samples[split_idx:]

    prior_cal = PlattCalibrator()
    fitted_cal = PlattCalibrator()
    slope, intercept = fitted_cal.fit(
        [s.raw_score for s in train_samples],
        [s.hit_target_before_stop for s in train_samples],
    )

    test_labels = [s.hit_target_before_stop for s in test_samples]
    brier_prior = compute_brier_score(
        [prior_cal.predict(s.raw_score) for s in test_samples], test_labels
    )
    brier_cal = compute_brier_score(
        [fitted_cal.predict(s.raw_score) for s in test_samples], test_labels
    )

    base_rate = (
        round(sum(test_labels) / len(test_labels) * 100, 2)
        if test_labels
        else 0.0
    )

    sweeps = [
        run_portfolio_simulation(
            test_samples, prior_cal, threshold=Decimal(th)
        )
        for th in ("0.55", "0.60", "0.65", "0.70", "0.72")
    ]
    cal_sweeps = [
        run_portfolio_simulation(
            test_samples, fitted_cal, threshold=Decimal(th)
        )
        for th in ("0.20", "0.25", "0.30", "0.35")
    ]

    return {
        "mode": "offline_synthetic" if offline else "bybit_v5_historical",
        "symbols_evaluated": sorted(series_map.keys()),
        "total_samples": len(samples),
        "train_samples": len(train_samples),
        "oos_samples": len(test_samples),
        "oos_base_breakout_rate_pct": base_rate,
        "platt_calibration": {
            "fitted_slope": round(slope, 4),
            "fitted_intercept": round(intercept, 4),
            "oos_brier_prior": brier_prior,
            "oos_brier_calibrated": brier_cal,
        },
        "threshold_sweep_prior_model": sweeps,
        "threshold_sweep_calibrated_model": cal_sweeps,
    }


def main() -> None:
    """CLI entrypoint for running historical breakout backtest."""
    parser = argparse.ArgumentParser(
        description="Backtest & calibrate Altcoin Breakout Probability Engine"
    )
    parser.add_argument(
        "--symbols",
        type=str,
        default=",".join(DEFAULT_SYMBOLS),
        help="Comma-separated Bybit USDT symbols",
    )
    parser.add_argument(
        "--bars",
        type=int,
        default=450,
        help="Historical 1h bars to fetch per symbol",
    )
    parser.add_argument(
        "--horizon",
        type=int,
        default=24,
        help="Forward breakout horizon in hours",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use deterministic synthetic dataset instead of Bybit API",
    )
    args = parser.parse_args()
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    report = asyncio.run(
        run_backtest(
            symbols=symbols,
            bars=args.bars,
            horizon_hours=args.horizon,
            offline=args.offline,
        )
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
