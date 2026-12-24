"""Async Bybit API v5 market scanner and multi-timeframe data collector."""

import asyncio
import logging
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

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

logger = logging.getLogger(__name__)

STABLECOIN_BASES: frozenset[str] = frozenset(
    {
        "USDT",
        "USDC",
        "FDUSD",
        "DAI",
        "USDE",
        "USDG",
        "USDS",
        "USDTB",
        "USDY",
        "USYC",
        "USD0",
        "USD1",
        "USDA",
        "USAT",
        "XUSD",
        "TUSD",
        "PYUSD",
        "USDD",
        "EUR",
        "EURC",
        "AEUR",
        "EURS",
        "USDP",
        "BUSD",
        "RLUSD",
        "GUSD",
        "LUSD",
        "FRAX",
        "CRVUSD",
    }
)

LEVERAGED_SUFFIXES: tuple[str, ...] = (
    "2L",
    "2S",
    "3L",
    "3S",
    "5L",
    "5S",
    "UP",
    "DOWN",
)

BYBIT_RATE_LIMIT_RET_CODE = 10006


class MarketScannerError(RuntimeError):
    """Raised when Bybit v5 market data collection fails irrecoverably."""


def _to_decimal(raw: Any, default: str = "0") -> Decimal:
    """Safely convert an API string/number to Decimal."""
    if raw is None or raw == "":
        return Decimal(default)
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _is_excluded_base(base_coin: str) -> bool:
    """Return True if base asset is a stablecoin or leveraged token."""
    upper = base_coin.upper().strip()
    if upper in STABLECOIN_BASES:
        return True
    if upper.startswith("USD") or upper.endswith("USD"):
        return True
    return any(
        upper.endswith(suffix) and len(upper) > len(suffix) + 1
        for suffix in LEVERAGED_SUFFIXES
    )


def _is_usd_pegged_ticker(
    last_price: Decimal,
    high_24h: Decimal,
    low_24h: Decimal,
) -> bool:
    """Detect tight $1.00-pegged stablecoins regardless of ticker spelling."""
    if not (Decimal("0.985") <= last_price <= Decimal("1.015")):
        return False
    if high_24h <= Decimal("0") or low_24h <= Decimal("0"):
        return False
    range_pct = ((high_24h - low_24h) / low_24h) * Decimal("100")
    return Decimal("0") <= range_pct < Decimal("1.20")


def parse_ws_ticker_message(
    payload: dict[str, Any],
) -> tuple[str, Decimal] | None:
    """Extract (SYMBOL/USDT, last_price) from a Bybit v5 WS ticker frame."""
    topic = str(payload.get("topic", ""))
    if not topic.startswith("tickers."):
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    raw_sym = str(data.get("symbol", "")).upper()
    last_raw = data.get("lastPrice")
    if not raw_sym.endswith("USDT") or not last_raw:
        return None
    base = raw_sym[:-4]
    price = _to_decimal(last_raw, "0")
    if not base or price <= Decimal("0"):
        return None
    return f"{base}/USDT", price


class BybitMarketScanner:
    """Async Bybit v5 scanner with rate-limit backoff and derivatives data."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
        max_concurrency: int = 6,
        max_retries: int = 3,
        backoff_base_seconds: float = 0.25,
    ) -> None:
        self.settings = settings
        self.base_url = settings.BYBIT_PUBLIC_API_BASE_URL.rstrip("/")
        self._client = http_client
        self._owns_client = http_client is None
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._max_retries = max(1, max_retries)
        self._backoff_base = backoff_base_seconds
        self._linear_ticker_cache: dict[str, dict[str, Any]] = {}

    def _get_client(self) -> httpx.AsyncClient:
        """Lazily construct an AsyncClient for public Bybit v5 calls."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(12.0),
                headers={"User-Agent": "AntigravityBreakoutScanner/1.0"},
            )
            self._owns_client = True
        return self._client

    async def close(self) -> None:
        """Close the internally owned HTTP client."""
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def _request_v5(
        self,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Issue a Bybit v5 GET request with semaphore and retry backoff."""
        client = self._get_client()
        last_error: Exception | None = None

        for attempt in range(self._max_retries):
            try:
                async with self._semaphore:
                    response = await client.get(path, params=params)

                if response.status_code == 429:
                    wait = self._backoff_base * (2**attempt)
                    logger.warning(
                        "Bybit HTTP 429 on %s; retrying in %.2fs", path, wait
                    )
                    await asyncio.sleep(wait)
                    continue

                response.raise_for_status()
                payload: dict[str, Any] = response.json()
                ret_code = int(payload.get("retCode", -1))

                if ret_code == BYBIT_RATE_LIMIT_RET_CODE:
                    wait = self._backoff_base * (2**attempt)
                    logger.warning(
                        "Bybit retCode 10006 on %s; retrying in %.2fs",
                        path,
                        wait,
                    )
                    await asyncio.sleep(wait)
                    continue

                if ret_code != 0:
                    ret_msg = str(payload.get("retMsg", "Unknown Bybit error"))
                    raise MarketScannerError(
                        f"Bybit v5 error on {path}: [{ret_code}] {ret_msg}"
                    )

                limit_rem = response.headers.get("X-Bapi-Limit-Status")
                if limit_rem is not None and limit_rem.isdigit():
                    if int(limit_rem) < 10:
                        await asyncio.sleep(self._backoff_base)

                result = payload.get("result")
                if isinstance(result, dict):
                    return result
                return {}
            except MarketScannerError:
                raise
            except Exception as exc:
                last_error = exc
                if attempt + 1 < self._max_retries:
                    wait = self._backoff_base * (2**attempt)
                    await asyncio.sleep(wait)

        raise MarketScannerError(
            f"Failed Bybit v5 request {path} after {self._max_retries} tries: "
            f"{last_error}"
        )

    async def fetch_universe_candidates(
        self,
        min_turnover_24h_usd: Decimal | None = None,
        max_spread_bps: Decimal | None = None,
        min_price_change_24h_pct: Decimal = Decimal("-8.0"),
        max_price_change_24h_pct: Decimal = Decimal("18.0"),
        limit: int | None = None,
    ) -> list[UniverseCandidate]:
        """Filter Bybit USDT spot pairs by liquidity, spread, and quality."""
        min_turnover = (
            min_turnover_24h_usd
            if min_turnover_24h_usd is not None
            else self.settings.BREAKOUT_MIN_TURNOVER_24H_USD
        )
        max_spread = (
            max_spread_bps
            if max_spread_bps is not None
            else self.settings.BREAKOUT_MAX_SPREAD_BPS
        )
        cap = (
            limit
            if limit is not None
            else self.settings.BREAKOUT_CANDIDATE_LIMIT
        )

        spot_inst_res, spot_tick_res, linear_tick_res = await asyncio.gather(
            self._request_v5(
                "/v5/market/instruments-info", {"category": "spot"}
            ),
            self._request_v5("/v5/market/tickers", {"category": "spot"}),
            self._request_v5("/v5/market/tickers", {"category": "linear"}),
        )

        inst_map: dict[str, dict[str, Any]] = {}
        for item in spot_inst_res.get("list", []):
            sym = str(item.get("symbol", "")).upper()
            if sym:
                inst_map[sym] = item

        self._linear_ticker_cache = {}
        for item in linear_tick_res.get("list", []):
            sym = str(item.get("symbol", "")).upper()
            if sym:
                self._linear_ticker_cache[sym] = item

        candidates: list[UniverseCandidate] = []
        for tick in spot_tick_res.get("list", []):
            ex_sym = str(tick.get("symbol", "")).upper()
            inst = inst_map.get(ex_sym)
            if inst is None:
                continue

            if str(inst.get("quoteCoin", "")).upper() != "USDT":
                continue
            if str(inst.get("status", "")) != "Trading":
                continue
            if str(inst.get("stTag", "0")) != "0":
                continue

            base_coin = str(inst.get("baseCoin", "")).upper()
            if not base_coin or _is_excluded_base(base_coin):
                continue

            turnover = _to_decimal(tick.get("turnover24h"))
            if turnover < min_turnover:
                continue

            bid = _to_decimal(tick.get("bid1Price"))
            ask = _to_decimal(tick.get("ask1Price"))
            last = _to_decimal(tick.get("lastPrice"))
            if (
                bid <= Decimal("0")
                or ask <= Decimal("0")
                or last <= Decimal("0")
            ):
                continue

            high_24h = _to_decimal(tick.get("highPrice24h"))
            low_24h = _to_decimal(tick.get("lowPrice24h"))
            if _is_usd_pegged_ticker(last, high_24h, low_24h):
                continue

            mid = (bid + ask) / Decimal("2")
            spread_bps = ((ask - bid) / mid) * Decimal("10000")
            if spread_bps < Decimal("0") or spread_bps > max_spread:
                continue

            chg_pct = _to_decimal(tick.get("price24hPcnt")) * Decimal("100")
            if (
                chg_pct < min_price_change_24h_pct
                or chg_pct > max_price_change_24h_pct
            ):
                continue

            lot_filter = inst.get("lotSizeFilter", {}) or {}
            price_filter = inst.get("priceFilter", {}) or {}
            step_size = _to_decimal(
                lot_filter.get("basePrecision"),
                str(self.settings.STEP_SIZE),
            )
            tick_size = _to_decimal(
                price_filter.get("tickSize"),
                str(self.settings.TICK_SIZE),
            )
            min_notional = _to_decimal(
                lot_filter.get("minOrderAmt"),
                str(self.settings.MIN_NOTIONAL),
            )
            if step_size <= Decimal("0"):
                step_size = self.settings.STEP_SIZE
            if tick_size <= Decimal("0"):
                tick_size = self.settings.TICK_SIZE
            if min_notional <= Decimal("0"):
                min_notional = self.settings.MIN_NOTIONAL

            candidates.append(
                UniverseCandidate(
                    symbol=f"{base_coin}/USDT",
                    exchange_symbol=ex_sym,
                    base_coin=base_coin,
                    quote_coin="USDT",
                    last_price=last,
                    bid_price=bid,
                    ask_price=ask,
                    spread_bps=spread_bps.quantize(Decimal("0.01")),
                    turnover_24h_usd=turnover.quantize(Decimal("0.01")),
                    price_change_24h_pct=chg_pct.quantize(Decimal("0.01")),
                    step_size=step_size,
                    tick_size=tick_size,
                    min_notional=min_notional,
                    has_linear_contract=ex_sym in self._linear_ticker_cache,
                )
            )

        # Prioritize pairs with derivatives support, strong turnover, and mild
        # positive pre-breakout drift.
        def _prescreen_key(c: UniverseCandidate) -> tuple[int, Decimal]:
            deriv_bonus = 1 if c.has_linear_contract else 0
            # Favor constructive 24h momentum (-2% to +12%) weighted by volume
            momentum_factor = Decimal("1") + max(
                Decimal("-0.2"),
                min(Decimal("0.5"), c.price_change_24h_pct / Decimal("20")),
            )
            return deriv_bonus, c.turnover_24h_usd * momentum_factor

        candidates.sort(key=_prescreen_key, reverse=True)
        return candidates[:cap]

    async def fetch_klines(
        self,
        exchange_symbol: str,
        interval: str = "60",
        limit: int = 80,
        category: str = "spot",
    ) -> list[Candle]:
        """Fetch OHLCV candles ordered oldest -> newest."""
        result = await self._request_v5(
            "/v5/market/kline",
            {
                "category": category,
                "symbol": exchange_symbol,
                "interval": interval,
                "limit": limit,
            },
        )
        raw_list = result.get("list", [])
        candles: list[Candle] = []
        for row in raw_list:
            if not isinstance(row, list) or len(row) < 6:
                continue
            candles.append(
                Candle(
                    timestamp=int(row[0]),
                    open=_to_decimal(row[1]),
                    high=_to_decimal(row[2]),
                    low=_to_decimal(row[3]),
                    close=_to_decimal(row[4]),
                    volume=_to_decimal(row[5]),
                    turnover=(
                        _to_decimal(row[6]) if len(row) > 6 else Decimal("0")
                    ),
                )
            )
        candles.sort(key=lambda c: c.timestamp)
        return candles

    async def fetch_orderbook(
        self,
        exchange_symbol: str,
        limit: int = 25,
    ) -> OrderBookSnapshot:
        """Fetch spot orderbook top-N bids and asks."""
        result = await self._request_v5(
            "/v5/market/orderbook",
            {
                "category": "spot",
                "symbol": exchange_symbol,
                "limit": limit,
            },
        )
        bids = [
            OrderBookLevel(price=_to_decimal(lvl[0]), size=_to_decimal(lvl[1]))
            for lvl in result.get("b", [])
            if isinstance(lvl, list) and len(lvl) >= 2
        ]
        asks = [
            OrderBookLevel(price=_to_decimal(lvl[0]), size=_to_decimal(lvl[1]))
            for lvl in result.get("a", [])
            if isinstance(lvl, list) and len(lvl) >= 2
        ]
        return OrderBookSnapshot(
            symbol=exchange_symbol,
            bids=bids,
            asks=asks,
            timestamp=int(result.get("ts") or 0),
        )

    async def fetch_recent_trades(
        self,
        exchange_symbol: str,
        limit: int = 60,
    ) -> list[TradeTick]:
        """Fetch recent spot trades for short-window taker CVD."""
        result = await self._request_v5(
            "/v5/market/recent-trade",
            {
                "category": "spot",
                "symbol": exchange_symbol,
                "limit": limit,
            },
        )
        ticks: list[TradeTick] = []
        for item in result.get("list", []):
            ticks.append(
                TradeTick(
                    price=_to_decimal(item.get("price")),
                    size=_to_decimal(item.get("size")),
                    side=str(item.get("side", "Buy")),
                    timestamp=int(item.get("time") or 0),
                )
            )
        ticks.sort(key=lambda t: t.timestamp)
        return ticks

    async def fetch_derivatives_metrics(
        self,
        exchange_symbol: str,
        linear_ticker: dict[str, Any] | None = None,
    ) -> DerivativesMetrics:
        """Fetch linear OI surge and dynamic N-hour TWAP normalized funding."""
        ticker = linear_ticker or self._linear_ticker_cache.get(
            exchange_symbol
        )
        if ticker is None:
            return DerivativesMetrics(has_linear_contract=False)

        funding_raw = _to_decimal(ticker.get("fundingRate"))
        interval_str = str(ticker.get("fundingIntervalHour") or "8")
        try:
            interval_hours = max(1, int(Decimal(interval_str)))
        except (InvalidOperation, ValueError):
            interval_hours = 8

        # Normalize to 8h equivalent rate to handle Bybit's dynamic N-hour TWAP
        scale_8h = Decimal("8") / Decimal(str(interval_hours))
        funding_8h = (funding_raw * scale_8h).quantize(Decimal("0.00000001"))

        oi_now = _to_decimal(ticker.get("openInterest"))
        oi_change_4h_pct = Decimal("0")
        funding_shift_8h = Decimal("0")

        try:
            oi_res, fund_res = await asyncio.gather(
                self._request_v5(
                    "/v5/market/open-interest",
                    {
                        "category": "linear",
                        "symbol": exchange_symbol,
                        "intervalTime": "15min",
                        "limit": 17,
                    },
                ),
                self._request_v5(
                    "/v5/market/funding/history",
                    {
                        "category": "linear",
                        "symbol": exchange_symbol,
                        "limit": 4,
                    },
                ),
            )

            oi_rows = oi_res.get("list", [])
            if len(oi_rows) >= 2:
                newest_oi = _to_decimal(oi_rows[0].get("openInterest"))
                oldest_oi = _to_decimal(oi_rows[-1].get("openInterest"))
                if newest_oi > Decimal("0"):
                    oi_now = newest_oi
                if oldest_oi > Decimal("0"):
                    oi_change_4h_pct = (
                        (newest_oi - oldest_oi) / oldest_oi * Decimal("100")
                    ).quantize(Decimal("0.01"))

            fund_rows = fund_res.get("list", [])
            if fund_rows:
                hist_rates = [
                    _to_decimal(r.get("fundingRate")) * scale_8h
                    for r in fund_rows
                ]
                avg_hist = sum(hist_rates, Decimal("0")) / Decimal(
                    str(len(hist_rates))
                )
                funding_shift_8h = (funding_8h - avg_hist).quantize(
                    Decimal("0.00000001")
                )
        except Exception as exc:
            logger.warning(
                "Partial derivatives enrichment failure for %s: %s",
                exchange_symbol,
                exc,
            )

        return DerivativesMetrics(
            has_linear_contract=True,
            open_interest=oi_now,
            open_interest_change_4h_pct=oi_change_4h_pct,
            funding_rate_raw=funding_raw,
            funding_interval_hours=interval_hours,
            funding_rate_8h_equiv=funding_8h,
            funding_rate_shift_8h=funding_shift_8h,
        )

    async def collect_symbol_market_data(
        self,
        candidate: UniverseCandidate,
    ) -> SymbolMarketData:
        """Fetch all multi-TF klines, book, trades, and derivatives data."""
        ex_sym = candidate.exchange_symbol
        k15_task = self.fetch_klines(ex_sym, interval="15", limit=60)
        k1h_task = self.fetch_klines(ex_sym, interval="60", limit=80)
        k4h_task = self.fetch_klines(ex_sym, interval="240", limit=40)
        ob_task = self.fetch_orderbook(ex_sym, limit=25)
        tr_task = self.fetch_recent_trades(ex_sym, limit=60)

        if candidate.has_linear_contract:
            deriv_task = self.fetch_derivatives_metrics(ex_sym)
            k15, k1h, k4h, ob, trades, deriv = await asyncio.gather(
                k15_task, k1h_task, k4h_task, ob_task, tr_task, deriv_task
            )
        else:
            k15, k1h, k4h, ob, trades = await asyncio.gather(
                k15_task, k1h_task, k4h_task, ob_task, tr_task
            )
            deriv = DerivativesMetrics(has_linear_contract=False)

        return SymbolMarketData(
            candidate=candidate,
            klines_15m=k15,
            klines_1h=k1h,
            klines_4h=k4h,
            orderbook=ob,
            recent_trades=trades,
            derivatives=deriv,
        )

    async def scan_market(
        self,
        limit: int | None = None,
    ) -> tuple[int, list[SymbolMarketData]]:
        """Run Stage-1 filtering and Stage-2 deep collection."""
        candidates = await self.fetch_universe_candidates(limit=limit)
        if not candidates:
            return 0, []

        async def _safe_collect(
            cand: UniverseCandidate,
        ) -> SymbolMarketData | None:
            try:
                return await self.collect_symbol_market_data(cand)
            except Exception as exc:
                logger.warning(
                    "Failed collecting market data for %s: %s",
                    cand.symbol,
                    exc,
                )
                return None

        results = await asyncio.gather(*[_safe_collect(c) for c in candidates])
        collected = [r for r in results if r is not None]
        return len(candidates), collected
