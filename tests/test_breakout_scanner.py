"""Unit tests for the async Bybit v5 market scanner and data collector."""

from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from financial_bot.config import Settings
from financial_bot.services.market_scanner import (
    BybitMarketScanner,
    MarketScannerError,
    _is_excluded_base,
    _is_usd_pegged_ticker,
    _to_decimal,
    parse_ws_ticker_message,
)


def _mock_response(
    json_data: dict[str, Any],
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Build a synthetic httpx.Response with request attached."""
    req = httpx.Request("GET", "https://api.bybit.com/v5/market/test")
    return httpx.Response(
        status_code=status_code,
        json=json_data,
        headers=headers or {},
        request=req,
    )


def test_scanner_helpers_and_ws_parser() -> None:
    """Verify decimal parsing, exclusion rules, and WS ticker extraction."""
    assert _to_decimal("12.34") == Decimal("12.34")
    assert _to_decimal("", "5") == Decimal("5")
    assert _to_decimal(None, "1") == Decimal("1")
    assert _to_decimal("not-a-number", "0") == Decimal("0")

    assert _is_excluded_base("USDC") is True
    assert _is_excluded_base("USDG") is True
    assert _is_excluded_base("USAT") is True
    assert _is_excluded_base("USDX99") is True
    assert _is_excluded_base("FOOUSD") is True
    assert _is_excluded_base("BTC3L") is True
    assert _is_excluded_base("ETH2S") is True
    assert _is_excluded_base("SOL") is False
    assert _is_excluded_base("UP") is False

    assert (
        _is_usd_pegged_ticker(
            Decimal("1.0008"), Decimal("1.0014"), Decimal("0.9998")
        )
        is True
    )
    assert (
        _is_usd_pegged_ticker(
            Decimal("1.005"), Decimal("1.08"), Decimal("0.95")
        )
        is False
    )
    assert (
        _is_usd_pegged_ticker(Decimal("1.000"), Decimal("0"), Decimal("0"))
        is False
    )
    assert (
        _is_usd_pegged_ticker(
            Decimal("2.50"), Decimal("2.51"), Decimal("2.49")
        )
        is False
    )

    valid_ws = {
        "topic": "tickers.SOLUSDT",
        "data": {"symbol": "SOLUSDT", "lastPrice": "142.55"},
    }
    assert parse_ws_ticker_message(valid_ws) == ("SOL/USDT", Decimal("142.55"))
    assert parse_ws_ticker_message({"topic": "kline.15.SOLUSDT"}) is None
    assert parse_ws_ticker_message({"topic": "tickers.SOLUSDT"}) is None
    assert (
        parse_ws_ticker_message(
            {"topic": "tickers.SOLBTC", "data": {"symbol": "SOLBTC"}}
        )
        is None
    )
    assert (
        parse_ws_ticker_message(
            {
                "topic": "tickers.USDT",
                "data": {"symbol": "USDT", "lastPrice": "1.0"},
            }
        )
        is None
    )


@pytest.mark.asyncio
async def test_request_v5_retries_and_errors(test_settings: Settings) -> None:
    """Verify backoff on HTTP 429, Bybit 10006, low limit, and errors."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get.side_effect = [
        _mock_response({}, status_code=429),
        _mock_response({"retCode": 10006, "retMsg": "Too many visits"}),
        _mock_response(
            {"retCode": 0, "result": {"ok": True}},
            headers={"X-Bapi-Limit-Status": "5"},
        ),
    ]
    scanner = BybitMarketScanner(
        settings=test_settings,
        http_client=mock_client,
        max_retries=3,
        backoff_base_seconds=0.001,
    )
    res = await scanner._request_v5("/v5/market/time")
    assert res == {"ok": True}
    assert mock_client.get.await_count == 3

    # Non-zero Bybit retCode raises immediately
    mock_client.get.side_effect = [
        _mock_response({"retCode": 10001, "retMsg": "Invalid params"})
    ]
    with pytest.raises(MarketScannerError, match="10001"):
        await scanner._request_v5("/v5/market/kline")

    # Non-dict result returns empty dict
    mock_client.get.side_effect = [
        _mock_response({"retCode": 0, "result": None})
    ]
    assert await scanner._request_v5("/v5/market/empty") == {}

    # Repeated network errors exhaust retries
    mock_client.get.side_effect = httpx.ConnectError("network down")
    with pytest.raises(MarketScannerError, match="Failed Bybit v5"):
        await scanner._request_v5("/v5/market/down")


@pytest.mark.asyncio
async def test_fetch_universe_candidates_filters_properly(
    test_settings: Settings,
) -> None:
    """Verify Stage-1 filtering removes stablecoins, ST, and thin pairs."""
    instruments = {
        "retCode": 0,
        "result": {
            "list": [
                {
                    "symbol": "SOLUSDT",
                    "baseCoin": "SOL",
                    "quoteCoin": "USDT",
                    "status": "Trading",
                    "stTag": "0",
                    "lotSizeFilter": {
                        "basePrecision": "0.01",
                        "minOrderAmt": "5",
                    },
                    "priceFilter": {"tickSize": "0.01"},
                },
                {
                    "symbol": "SUIUSDT",
                    "baseCoin": "SUI",
                    "quoteCoin": "USDT",
                    "status": "Trading",
                    "stTag": "0",
                    "lotSizeFilter": {
                        "basePrecision": "0",
                        "minOrderAmt": "0",
                    },
                    "priceFilter": {"tickSize": "0"},
                },
                {
                    "symbol": "USDCUSDT",
                    "baseCoin": "USDC",
                    "quoteCoin": "USDT",
                    "status": "Trading",
                    "stTag": "0",
                },
                {
                    "symbol": "BADUSDT",
                    "baseCoin": "BAD",
                    "quoteCoin": "USDT",
                    "status": "Trading",
                    "stTag": "1",
                },
                {
                    "symbol": "HALTUSDT",
                    "baseCoin": "HALT",
                    "quoteCoin": "USDT",
                    "status": "Closed",
                    "stTag": "0",
                },
                {
                    "symbol": "ETHBTC",
                    "baseCoin": "ETH",
                    "quoteCoin": "BTC",
                    "status": "Trading",
                    "stTag": "0",
                },
                {
                    "symbol": "LOWVOLUSDT",
                    "baseCoin": "LOWVOL",
                    "quoteCoin": "USDT",
                    "status": "Trading",
                    "stTag": "0",
                },
                {
                    "symbol": "WIDEUSDT",
                    "baseCoin": "WIDE",
                    "quoteCoin": "USDT",
                    "status": "Trading",
                    "stTag": "0",
                },
                {
                    "symbol": "PUMPUSDT",
                    "baseCoin": "PUMP",
                    "quoteCoin": "USDT",
                    "status": "Trading",
                    "stTag": "0",
                },
                {
                    "symbol": "ZEROUSDT",
                    "baseCoin": "ZERO",
                    "quoteCoin": "USDT",
                    "status": "Trading",
                    "stTag": "0",
                },
                {
                    "symbol": "PEGXUSDT",
                    "baseCoin": "PEGX",
                    "quoteCoin": "USDT",
                    "status": "Trading",
                    "stTag": "0",
                },
            ]
        },
    }
    spot_tickers = {
        "retCode": 0,
        "result": {
            "list": [
                {
                    "symbol": "PEGXUSDT",
                    "bid1Price": "1.0004",
                    "ask1Price": "1.0006",
                    "lastPrice": "1.0005",
                    "highPrice24h": "1.0012",
                    "lowPrice24h": "0.9998",
                    "turnover24h": "25000000",
                    "price24hPcnt": "0.0005",
                },
                {
                    "symbol": "SOLUSDT",
                    "bid1Price": "100.00",
                    "ask1Price": "100.05",
                    "lastPrice": "100.02",
                    "turnover24h": "95000000",
                    "price24hPcnt": "0.045",
                },
                {
                    "symbol": "SUIUSDT",
                    "bid1Price": "2.000",
                    "ask1Price": "2.002",
                    "lastPrice": "2.001",
                    "turnover24h": "25000000",
                    "price24hPcnt": "0.02",
                },
                {
                    "symbol": "USDCUSDT",
                    "bid1Price": "1.0",
                    "ask1Price": "1.0001",
                    "lastPrice": "1.0",
                    "turnover24h": "99000000",
                    "price24hPcnt": "0.0001",
                },
                {
                    "symbol": "BADUSDT",
                    "bid1Price": "1.0",
                    "ask1Price": "1.001",
                    "lastPrice": "1.0",
                    "turnover24h": "15000000",
                    "price24hPcnt": "0.01",
                },
                {
                    "symbol": "HALTUSDT",
                    "bid1Price": "1.0",
                    "ask1Price": "1.001",
                    "lastPrice": "1.0",
                    "turnover24h": "15000000",
                    "price24hPcnt": "0.01",
                },
                {
                    "symbol": "ETHBTC",
                    "bid1Price": "0.05",
                    "ask1Price": "0.0501",
                    "lastPrice": "0.05",
                    "turnover24h": "50000000",
                    "price24hPcnt": "0.01",
                },
                {
                    "symbol": "LOWVOLUSDT",
                    "bid1Price": "1.0",
                    "ask1Price": "1.001",
                    "lastPrice": "1.0",
                    "turnover24h": "100000",
                    "price24hPcnt": "0.01",
                },
                {
                    "symbol": "WIDEUSDT",
                    "bid1Price": "1.0",
                    "ask1Price": "1.05",
                    "lastPrice": "1.02",
                    "turnover24h": "15000000",
                    "price24hPcnt": "0.01",
                },
                {
                    "symbol": "PUMPUSDT",
                    "bid1Price": "1.0",
                    "ask1Price": "1.001",
                    "lastPrice": "1.0",
                    "turnover24h": "15000000",
                    "price24hPcnt": "0.35",
                },
                {
                    "symbol": "ZEROUSDT",
                    "bid1Price": "0",
                    "ask1Price": "0",
                    "lastPrice": "0",
                    "turnover24h": "15000000",
                    "price24hPcnt": "0.01",
                },
                {
                    "symbol": "UNKNOWNUSDT",
                    "bid1Price": "1.0",
                    "ask1Price": "1.001",
                    "lastPrice": "1.0",
                    "turnover24h": "15000000",
                    "price24hPcnt": "0.01",
                },
            ]
        },
    }
    linear_tickers = {
        "retCode": 0,
        "result": {
            "list": [
                {
                    "symbol": "SOLUSDT",
                    "openInterest": "500000",
                    "fundingRate": "-0.0002",
                    "fundingIntervalHour": "4",
                }
            ]
        },
    }

    async def _fake_get(
        path: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        params = params or {}
        if path == "/v5/market/instruments-info":
            return _mock_response(instruments)
        if params.get("category") == "spot":
            return _mock_response(spot_tickers)
        return _mock_response(linear_tickers)

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get.side_effect = _fake_get

    scanner = BybitMarketScanner(
        settings=test_settings, http_client=mock_client
    )
    cands = await scanner.fetch_universe_candidates(limit=10)

    assert len(cands) == 2
    assert cands[0].symbol == "SOL/USDT"
    assert cands[0].has_linear_contract is True
    assert cands[0].step_size == Decimal("0.01")
    assert cands[1].symbol == "SUI/USDT"
    assert cands[1].has_linear_contract is False
    # Zero filters fall back to settings defaults
    assert cands[1].step_size == test_settings.STEP_SIZE


@pytest.mark.asyncio
async def test_collect_market_data_and_derivatives(
    test_settings: Settings,
) -> None:
    """Verify klines, orderbook, trades, OI surge, and N-hour TWAP funding."""

    async def _fake_get(
        path: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        params = params or {}
        if path == "/v5/market/instruments-info":
            return _mock_response(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {
                                "symbol": "SOLUSDT",
                                "baseCoin": "SOL",
                                "quoteCoin": "USDT",
                                "status": "Trading",
                                "stTag": "0",
                                "lotSizeFilter": {
                                    "basePrecision": "0.01",
                                    "minOrderAmt": "5",
                                },
                                "priceFilter": {"tickSize": "0.01"},
                            },
                            {
                                "symbol": "SUIUSDT",
                                "baseCoin": "SUI",
                                "quoteCoin": "USDT",
                                "status": "Trading",
                                "stTag": "0",
                                "lotSizeFilter": {
                                    "basePrecision": "0.1",
                                    "minOrderAmt": "5",
                                },
                                "priceFilter": {"tickSize": "0.001"},
                            },
                        ]
                    },
                }
            )
        if path == "/v5/market/tickers" and params.get("category") == "spot":
            return _mock_response(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {
                                "symbol": "SOLUSDT",
                                "bid1Price": "100.00",
                                "ask1Price": "100.02",
                                "lastPrice": "100.01",
                                "turnover24h": "90000000",
                                "price24hPcnt": "0.03",
                            },
                            {
                                "symbol": "SUIUSDT",
                                "bid1Price": "2.000",
                                "ask1Price": "2.001",
                                "lastPrice": "2.000",
                                "turnover24h": "30000000",
                                "price24hPcnt": "0.02",
                            },
                        ]
                    },
                }
            )
        if path == "/v5/market/tickers" and params.get("category") == "linear":
            return _mock_response(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {
                                "symbol": "SOLUSDT",
                                "openInterest": "110000",
                                "fundingRate": "-0.00015",
                                "fundingIntervalHour": "4",
                            }
                        ]
                    },
                }
            )
        if path == "/v5/market/kline":
            return _mock_response(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            [
                                "2000",
                                "101",
                                "102",
                                "100",
                                "101.5",
                                "50",
                                "5050",
                            ],
                            ["1000", "100", "101", "99", "101", "40", "4000"],
                            ["bad_short_row"],
                        ]
                    },
                }
            )
        if path == "/v5/market/orderbook":
            return _mock_response(
                {
                    "retCode": 0,
                    "result": {
                        "s": params.get("symbol"),
                        "b": [["100.00", "20"]],
                        "a": [["100.02", "15"]],
                        "ts": 1700000000,
                    },
                }
            )
        if path == "/v5/market/recent-trade":
            return _mock_response(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {
                                "price": "100.02",
                                "size": "5",
                                "side": "Buy",
                                "time": "2000",
                            },
                            {
                                "price": "100.00",
                                "size": "2",
                                "side": "Sell",
                                "time": "1000",
                            },
                        ]
                    },
                }
            )
        if path == "/v5/market/open-interest":
            return _mock_response(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {"openInterest": "112000", "timestamp": "2000"},
                            {"openInterest": "100000", "timestamp": "1000"},
                        ]
                    },
                }
            )
        if path == "/v5/market/funding/history":
            return _mock_response(
                {
                    "retCode": 0,
                    "result": {
                        "list": [
                            {"fundingRate": "0.0001"},
                            {"fundingRate": "0.0001"},
                        ]
                    },
                }
            )
        return _mock_response({"retCode": 0, "result": {}})

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get.side_effect = _fake_get

    scanner = BybitMarketScanner(
        settings=test_settings, http_client=mock_client
    )
    uni_size, collected = await scanner.scan_market(limit=5)
    assert uni_size == 2
    assert len(collected) == 2

    sol = next(c for c in collected if c.candidate.symbol == "SOL/USDT")
    assert len(sol.klines_1h) == 2
    # Sorted oldest -> newest
    assert sol.klines_1h[0].timestamp == 1000
    assert sol.klines_1h[1].timestamp == 2000
    assert sol.derivatives.has_linear_contract is True
    assert sol.derivatives.open_interest_change_4h_pct == Decimal("12.00")
    assert sol.derivatives.funding_interval_hours == 4
    # -0.00015 * (8 / 4) = -0.00030
    assert sol.derivatives.funding_rate_8h_equiv == Decimal("-0.00030000")
    assert sol.derivatives.funding_rate_shift_8h < Decimal("0")

    sui = next(c for c in collected if c.candidate.symbol == "SUI/USDT")
    assert sui.derivatives.has_linear_contract is False


@pytest.mark.asyncio
async def test_derivatives_partial_failure_and_empty_scan(
    test_settings: Settings,
) -> None:
    """Verify graceful degradation on partial derivatives/collection errors."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get.side_effect = MarketScannerError("timeout")

    scanner = BybitMarketScanner(
        settings=test_settings,
        http_client=mock_client,
        max_retries=1,
        backoff_base_seconds=0.001,
    )
    deriv = await scanner.fetch_derivatives_metrics(
        "SOLUSDT",
        linear_ticker={
            "fundingRate": "0.0001",
            "fundingIntervalHour": "bad",
            "openInterest": "100",
        },
    )
    assert deriv.has_linear_contract is True
    assert deriv.funding_interval_hours == 8
    assert deriv.open_interest_change_4h_pct == Decimal("0")

    # Missing linear contract returns has_linear_contract=False
    no_deriv = await scanner.fetch_derivatives_metrics("NONEXISTENT")
    assert no_deriv.has_linear_contract is False

    # Empty universe scan
    scanner.fetch_universe_candidates = AsyncMock(return_value=[])  # type: ignore[method-assign]
    assert await scanner.scan_market() == (0, [])

    # Partial collection failure skips failing symbol
    dummy_cand = MagicMock(symbol="FAIL/USDT", exchange_symbol="FAILUSDT")
    scanner.fetch_universe_candidates = AsyncMock(return_value=[dummy_cand])  # type: ignore[method-assign]
    scanner.collect_symbol_market_data = AsyncMock(  # type: ignore[method-assign]
        side_effect=RuntimeError("boom")
    )
    assert await scanner.scan_market() == (1, [])

    # Internal client lazy creation & close
    owned_scanner = BybitMarketScanner(settings=test_settings)
    client_instance = owned_scanner._get_client()
    assert client_instance is not None
    await owned_scanner.close()
    assert owned_scanner._client is None
