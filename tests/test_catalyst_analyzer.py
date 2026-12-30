"""Unit tests for Stage-2 CatalystAnalyzerService."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from financial_bot.config import Settings
from financial_bot.domain.breakout import CatalystVerdict
from financial_bot.services.catalyst_analyzer import (
    CatalystAnalyzerService,
    _is_relevant_asset_title,
    _matches_token,
    _parse_rss_titles,
    _safe_dec,
)
from financial_bot.services.decisions_client import (
    DecisionResponse,
    DecisionUsage,
)
from financial_bot.services.storage import StorageService

SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <item>
      <title>AAVE mainnet V4 upgrade attracts institutional inflow</title>
    </item>
    <item>
      <title>AAVE mainnet V4 upgrade attracts institutional inflow</title>
    </item>
    <item><title>DeFi lending surge led by AAVE buyback proposal</title></item>
    <item><title>Third headline ignored when max_items=2</title></item>
  </channel>
</rss>
"""


def _build_mock_transport(
    routes: dict[str, tuple[int, Any]],
) -> httpx.MockTransport:
    """Build an httpx MockTransport matching URL substrings."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        for key, (status_code, body) in routes.items():
            if key in url:
                if isinstance(body, str):
                    return httpx.Response(status_code, text=body)
                return httpx.Response(status_code, json=body)
        return httpx.Response(404, text="not found")

    return httpx.MockTransport(handler)


def test_helper_parsers_and_token_matching() -> None:
    """Verify Decimal conversion, whole-token regex, and RSS title parsing."""
    assert _safe_dec(None) == Decimal("0")
    assert _safe_dec("") == Decimal("0")
    assert _safe_dec("12.34") == Decimal("12.34")
    assert _safe_dec("not-a-number", "5") == Decimal("5")

    assert _matches_token("", "AAVE") is False
    assert _matches_token("Notice of Delisting: AAVEUSDT", "AAVE") is True
    assert _matches_token("Bybit Lists AAVE (AAVE) in Spot", "AAVE") is True
    assert _matches_token("XAAVE2 token launch", "AAVE") is False

    assert _parse_rss_titles("") == []
    assert _parse_rss_titles("<malformed><xml") == []
    titles = _parse_rss_titles(SAMPLE_RSS, max_items=2)
    assert len(titles) == 2
    assert "AAVE mainnet V4 upgrade" in titles[0]

    # Ambiguous English homonym filtering (DATA, CAP) vs valid asset headlines
    assert _is_relevant_asset_title("", "DATA") is False
    assert (
        _is_relevant_asset_title(
            "Trezor Data Breach Hits 114,133 Customers - TradingView",
            "DATA",
            "Data Network",
        )
        is False
    )
    assert (
        _is_relevant_asset_title(
            "Crypto Hacks Jump 210% to Reach Record $9B - PYMNTS",
            "DATA",
            "Data Network",
        )
        is False
    )
    assert (
        _is_relevant_asset_title(
            "KINGSTON CONSIDERS MORATORIUM ON DATA CENTERS",
            "DATA",
            "Data Network",
        )
        is False
    )
    assert (
        _is_relevant_asset_title(
            "DATA Moves +9.1% With RVOL Surge - CoinMarketCap",
            "DATA",
            "Data Network",
        )
        is True
    )
    assert (
        _is_relevant_asset_title(
            "Data Network unveils decentralized stream upgrade",
            "DATA",
            "Data Network",
        )
        is True
    )
    assert (
        _is_relevant_asset_title(
            "Coinbase Raises Bitcoin-Backed Loan Cap to $15M - The Defiant",
            "CAP",
            "Cap",
        )
        is False
    )
    assert (
        _is_relevant_asset_title(
            "$CAP Surges 35% on Bybit Spot Volume", "CAP", "Cap"
        )
        is True
    )
    assert (
        _is_relevant_asset_title(
            "Starknet (STRK) Falls 40% Ahead of 127M Token Unlock",
            "STRK",
            "Starknet",
        )
        is True
    )


@pytest.mark.asyncio
async def test_global_feeds_and_deterministic_boost_veto_and_cache(
    test_settings: Settings,
) -> None:
    """Verify multi-source aggregation, delisting hard veto, boost, and TTL."""
    cfg = test_settings.model_copy(update={"OPENAI_API_KEY": ""})
    routes: dict[str, tuple[int, Any]] = {
        "type=delistings": (
            200,
            {
                "result": {
                    "list": [
                        {"title": "Delisting of DEADUSDT Perpetual & Spot"}
                    ]
                }
            },
        ),
        "type=new_crypto": (
            200,
            {"result": {"list": [{"title": "Bybit Lists AAVE Launchpool"}]}},
        ),
        "type=latest_activities": (
            200,
            {"result": {"list": [{"title": "AAVE Staking Competition"}]}},
        ),
        "coingecko.com/api/v3/search/trending": (
            200,
            {
                "coins": [
                    {"item": {"symbol": "aave", "name": "Aave"}},
                    *[{"item": {"symbol": f"c{i}"}} for i in range(2, 10)],
                    {"item": {"symbol": "late"}},
                ],
                "categories": [
                    {"name": "DeFi Lending", "market_cap_1h_change": 2.4},
                    {"name": "Dumping Memes", "market_cap_1h_change": -3.1},
                ],
            },
        ),
        "coingecko.com/api/v3/search?": (
            200,
            {
                "coins": [
                    {
                        "symbol": "DATA",
                        "name": "Streamr",
                        "market_cap_rank": 900,
                    },
                    {
                        "symbol": "DATA",
                        "name": "Data Network",
                        "market_cap_rank": 600,
                    },
                    {
                        "symbol": "OTHER",
                        "name": "Other",
                        "market_cap_rank": 10,
                    },
                ]
            },
        ),
        "api.llama.fi/protocols": (
            200,
            [
                {
                    "symbol": "AAVE",
                    "tvl": 1000000000,
                    "change_1d": 4.0,
                    "change_7d": 10.0,
                    "category": "Lending",
                },
                {
                    "symbol": "AAVE",
                    "tvl": 3000000000,
                    "change_1d": 8.0,
                    "change_7d": 14.0,
                    "category": "DeFi Lending",
                },
                {
                    "symbol": "OUT",
                    "tvl": 50000000,
                    "change_1d": -12.0,
                    "change_7d": -25.0,
                    "category": "DEX",
                },
                {"symbol": "-", "tvl": 1000},
            ],
        ),
        "api.llama.fi/v2/chains": (
            200,
            [
                {"tokenSymbol": "SOL", "tvl": 8500000000},
                {"tokenSymbol": "AAVE", "tvl": 5000000000},
                {"tokenSymbol": "", "tvl": 0},
            ],
        ),
        "site%3Areddit.com": (200, SAMPLE_RSS),
        "news.google.com/rss/search": (200, SAMPLE_RSS),
        "hn.algolia.com": (
            200,
            {"hits": [{"title": "AAVE V4 audit completed"}]},
        ),
    }
    client = httpx.AsyncClient(transport=_build_mock_transport(routes))
    svc = CatalystAnalyzerService(settings=cfg, http_client=client)

    # 1. AAVE gets deterministic BOOST from trending + listing + TVL + news
    aave = await svc.evaluate_symbol("AAVE/USDT", Decimal("0.60"))
    assert aave.verdict == CatalystVerdict.BOOST
    assert aave.probability_adjustment > Decimal("0.05")
    assert aave.is_trending_coingecko is True
    assert aave.trending_rank == 1
    assert aave.trending_categories == ["DeFi Lending"]
    assert aave.tvl_usd == Decimal("5000000000.00")
    assert aave.tvl_change_1d_pct == Decimal("7.00")
    assert aave.protocol_category == "DeFi Lending"
    assert len(aave.community_threads) >= 2

    # Cached hit returns identical object without network round-trip
    cached_aave = await svc.evaluate_symbol("AAVE/USDT", Decimal("0.60"))
    assert cached_aave is aave

    # 2. DEAD/USDT hits official Bybit delisting hard veto
    dead = await svc.evaluate_symbol("DEAD/USDT", Decimal("0.80"))
    assert dead.verdict == CatalystVerdict.VETO
    assert dead.probability_adjustment == Decimal("-0.5000")
    assert "Bybit delisting notice matched" in dead.reasoning

    # Project name lookup chooses top market_cap_rank match and caches it
    assert await svc._resolve_project_name("DATA") == "Data Network"
    assert await svc._resolve_project_name("DATA") == "Data Network"
    data_eval = await svc.evaluate_symbol("DATA/USDT", Decimal("0.60"))
    assert data_eval.symbol == "DATA/USDT"

    # 3. External client is not closed by svc.close()
    await svc.close()
    assert not client.is_closed
    await client.aclose()


@pytest.mark.asyncio
async def test_deterministic_hack_veto_euphoria_outflow_and_empty_context(
    test_settings: Settings,
) -> None:
    """Verify hack keyword veto, euphoria/TVL outflow penalty, and empty."""
    cfg = test_settings.model_copy(update={"OPENAI_API_KEY": ""})
    svc = CatalystAnalyzerService(settings=cfg)

    # Own client creation + clean close
    internal_client = svc._get_client()
    assert internal_client is not None
    await svc.close()
    assert svc._client is None

    # Direct deterministic checks
    v_hack, s_hack, r_hack = svc._evaluate_deterministic(
        symbol="HACK/USDT",
        base_coin="HACK",
        news_titles=["Protocol bridge exploited and drained for $40M"],
        community_titles=[],
        listing_hits=[],
        trending_rank=None,
        tvl_info=None,
    )
    assert v_hack == CatalystVerdict.VETO
    assert s_hack == Decimal("-0.90")
    assert "exploit" in r_hack

    # Rank > 7 + euphoria penalty + TVL outflow -> NEUTRAL
    v_euph, s_euph, r_euph = svc._evaluate_deterministic(
        symbol="MEME/USDT",
        base_coin="MEME",
        news_titles=["MEME guaranteed 100x parabolic to the moon!"],
        community_titles=[],
        listing_hits=[],
        trending_rank=10,
        tvl_info={"tvl": 1000000, "change_1d": -10.0, "change_7d": -20.0},
    )
    assert v_euph == CatalystVerdict.NEUTRAL
    assert s_euph < Decimal("0")
    assert svc._score_to_adjustment(v_euph, s_euph) < Decimal("0")
    assert "euphoria" in r_euph.lower()

    # Combined euphoria + TVL outflow without trending -> score == -0.50 VETO
    v_comb, s_comb, _ = svc._evaluate_deterministic(
        symbol="DUMP/USDT",
        base_coin="DUMP",
        news_titles=["DUMP guaranteed 100x parabolic to the moon!"],
        community_titles=[],
        listing_hits=[],
        trending_rank=None,
        tvl_info={"tvl": 1000000, "change_1d": -10.0, "change_7d": -20.0},
    )
    assert v_comb == CatalystVerdict.VETO
    assert s_comb == Decimal("-0.50")

    # Empty context -> NEUTRAL 0.00
    v_empty, s_empty, r_empty = svc._evaluate_deterministic(
        symbol="QUIET/USDT",
        base_coin="QUIET",
        news_titles=[],
        community_titles=[],
        listing_hits=[],
        trending_rank=None,
        tvl_info=None,
    )
    assert v_empty == CatalystVerdict.NEUTRAL
    assert s_empty == Decimal("0.00")
    assert "No distinct off-chart catalyst" in r_empty


@pytest.mark.asyncio
async def test_llm_catalyst_evaluation_token_logging_and_fallback(
    test_settings: Settings, tmp_path: Path
) -> None:
    """Verify LLM structured output, token logging, and error fallback."""
    cfg = test_settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "cat.db"),
            "OPENAI_API_KEY": "sk-test-dummy",
        }
    )
    storage = StorageService(settings=cfg)

    routes: dict[str, tuple[int, Any]] = {
        "v5/announcements": (500, "err"),
        "coingecko.com": (500, "err"),
        "api.llama.fi": (500, "err"),
        "news.google.com/rss/search": (200, SAMPLE_RSS),
        "hn.algolia.com": (200, "invalid-json"),
    }
    client = httpx.AsyncClient(transport=_build_mock_transport(routes))

    mock_llm = MagicMock()
    mock_llm.model_name = "gpt-4o-mini"
    llm_resp = MagicMock()
    llm_resp.content = json.dumps(
        {
            "verdict": "boost",
            "score": 0.85,
            "reasoning": "Strong institutional V4 mainnet upgrade catalyst.",
        }
    )
    llm_resp.usage_metadata = {
        "input_tokens": 320,
        "output_tokens": 45,
        "total_tokens": 365,
    }
    mock_llm.ainvoke = AsyncMock(return_value=llm_resp)

    svc = CatalystAnalyzerService(
        settings=cfg,
        http_client=client,
        llm=mock_llm,
        storage=storage,
    )

    res = await svc.evaluate_symbol("AAVE/USDT", Decimal("0.59"))
    assert res.source == "llm"
    assert res.verdict == CatalystVerdict.BOOST
    assert res.catalyst_score == Decimal("0.85")
    assert res.probability_adjustment == Decimal("0.1020")

    usage_summary = storage.get_token_usage_summary()
    assert usage_summary.all_time.request_count == 1
    assert usage_summary.all_time.total_tokens == 365

    # Test response_metadata fallback path in _record_llm_usage
    legacy_resp = MagicMock()
    legacy_resp.usage_metadata = None
    legacy_resp.response_metadata = {
        "model_name": "gpt-4o-mini",
        "token_usage": {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
        },
    }
    svc._llm.model_name = None
    svc._record_llm_usage(legacy_resp, "prompt", "resp")
    assert storage.get_token_usage_summary().all_time.request_count == 2

    # Test storage=None and storage error safety in _record_llm_usage
    svc.storage = None
    svc._record_llm_usage(legacy_resp, "prompt", "resp")
    bad_storage = MagicMock()
    bad_storage.record_token_usage.side_effect = RuntimeError("db locked")
    svc.storage = bad_storage
    svc._record_llm_usage(legacy_resp, "prompt", "resp")

    # Test LLM exception falling back seamlessly to deterministic scorer
    mock_llm.ainvoke = AsyncMock(side_effect=RuntimeError("rate limit"))
    fallback_res = await svc.evaluate_symbol(
        "AAVE/USDT", Decimal("0.59"), force=True
    )
    assert fallback_res.source == "deterministic"
    assert fallback_res.verdict == CatalystVerdict.BOOST

    # Test lazy _get_llm initialization when OPENAI_API_KEY is present
    lazy_svc = CatalystAnalyzerService(settings=cfg)
    assert lazy_svc._get_llm() is not None
    assert lazy_svc._score_to_adjustment(
        CatalystVerdict.VETO, Decimal("-0.80")
    ) == Decimal("-0.5000")

    # Test transport exception resilience across all global feeds
    def _boom(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    err_client = httpx.AsyncClient(transport=httpx.MockTransport(_boom))
    err_svc = CatalystAnalyzerService(
        settings=cfg.model_copy(update={"OPENAI_API_KEY": ""}),
        http_client=err_client,
    )
    neutral_res = await err_svc.evaluate_symbol("SOL/USDT", force=True)
    assert neutral_res.verdict == CatalystVerdict.NEUTRAL
    await err_client.aclose()
    await client.aclose()


@pytest.mark.asyncio
async def test_decisions_api_catalyst_evaluation_override_and_fallback(
    test_settings: Settings, tmp_path: Path
) -> None:
    """Verify gpt-6-luna Decisions API rubric scoring, cost log, & fallback."""
    cfg = test_settings.model_copy(
        update={
            "DB_PATH": str(tmp_path / "cat_dec.db"),
            "OPENAI_API_KEY": "sk-test-decisions",
            "LLM_PROVIDER": "chat",
            "CATALYST_LLM_PROVIDER": "decisions",
        }
    )
    storage = StorageService(settings=cfg)
    routes: dict[str, tuple[int, Any]] = {
        "v5/announcements": (500, "err"),
        "coingecko.com": (500, "err"),
        "api.llama.fi/protocols": (
            200,
            [
                {
                    "symbol": "AAVE",
                    "tvl": 12000000000,
                    "change_1d": 5.5,
                    "change_7d": 12.0,
                    "category": "Lending",
                }
            ],
        ),
        "api.llama.fi/v2/chains": (200, []),
        "news.google.com/rss/search": (200, SAMPLE_RSS),
        "hn.algolia.com": (
            200,
            {
                "hits": [
                    {"title": f"AAVE governance vote #{i}"} for i in range(6)
                ]
            },
        ),
    }
    client = httpx.AsyncClient(transport=_build_mock_transport(routes))

    raw_answers = [
        {
            "name": "verdict",
            "type": "choice",
            "choice": "boost",
            "confidence": 0.91,
        },
        {
            "name": "catalyst_score",
            "type": "score",
            "score": 3.1,
        },
        {
            "name": "primary_driver",
            "type": "choice",
            "choice": "PROTOCOL_UPGRADE_OR_PARTNERSHIP",
            "confidence": 0.88,
        },
    ]
    dec_resp = DecisionResponse(
        model="gpt-6-luna",
        answers={a["name"]: a for a in raw_answers},
        raw_answers=raw_answers,
        usage=DecisionUsage(
            input_tokens=600,
            output_tokens=0,
            cached_tokens=450,
        ),
    )
    mock_dec = MagicMock()
    mock_dec.create_decision = AsyncMock(return_value=dec_resp)

    svc = CatalystAnalyzerService(
        settings=cfg,
        http_client=client,
        storage=storage,
        decisions_client=mock_dec,
    )
    assert svc._effective_provider() == "decisions"

    res = await svc.evaluate_symbol("AAVE/USDT", Decimal("0.60"))
    assert res.source == "decisions"
    assert res.verdict == CatalystVerdict.BOOST
    assert res.catalyst_score == Decimal("0.55")
    assert "gpt-6-luna" in res.reasoning
    assert "PROTOCOL_UPGRADE_OR_PARTNERSHIP" in res.reasoning

    summary = storage.get_token_usage_summary()
    assert summary.all_time.request_count == 1
    assert summary.all_time.total_tokens == 600
    assert summary.all_time.completion_tokens == 0

    # Low-confidence boost (< 55%) downgrades cleanly to NEUTRAL
    low_conf_answers = [
        {
            "name": "verdict",
            "type": "choice",
            "choice": "boost",
            "confidence": 0.34,
        },
        {"name": "catalyst_score", "type": "score", "score": 2.9},
        {
            "name": "primary_driver",
            "type": "choice",
            "choice": "TRENDING_MOMENTUM",
        },
    ]
    mock_dec.create_decision = AsyncMock(
        return_value=DecisionResponse(
            model="gpt-6-luna",
            answers={a["name"]: a for a in low_conf_answers},
            raw_answers=low_conf_answers,
            usage=DecisionUsage(input_tokens=300),
        )
    )
    low_boost_res = await svc.evaluate_symbol(
        "AAVE/USDT", Decimal("0.60"), force=True
    )
    assert low_boost_res.verdict == CatalystVerdict.NEUTRAL
    assert low_boost_res.catalyst_score == Decimal("0.25")
    assert "low-conf boost->neutral" in low_boost_res.reasoning

    # VETO score clamping + storage error safety
    veto_answers = [
        {"name": "verdict", "type": "choice", "choice": "veto"},
        {"name": "catalyst_score", "type": "score", "score": 1.8},
        {
            "name": "primary_driver",
            "type": "choice",
            "choice": "TOKEN_UNLOCK_OR_WHALE_DUMP",
        },
    ]
    mock_dec.create_decision = AsyncMock(
        return_value=DecisionResponse(
            model="gpt-6-luna",
            answers={a["name"]: a for a in veto_answers},
            raw_answers=veto_answers,
            usage=DecisionUsage(input_tokens=400),
        )
    )
    bad_store = MagicMock()
    bad_store.record_token_usage.side_effect = RuntimeError("db err")
    svc.storage = bad_store
    veto_res = await svc.evaluate_symbol(
        "AAVE/USDT", Decimal("0.60"), force=True
    )
    assert veto_res.verdict == CatalystVerdict.VETO
    assert veto_res.catalyst_score == Decimal("-0.50")

    # Missing answers -> fallback to deterministic; storage=None path
    svc.storage = None
    svc._record_decisions_usage(dec_resp, "p", "r")
    mock_dec.create_decision = AsyncMock(
        return_value=DecisionResponse(
            model="gpt-6-luna",
            answers={},
            raw_answers=[],
            usage=DecisionUsage(),
        )
    )
    fb = await svc.evaluate_symbol("AAVE/USDT", Decimal("0.60"), force=True)
    assert fb.source == "deterministic"

    # Lazy _get_decisions_client + provider overrides + no-API-key fallback
    lazy_dec = CatalystAnalyzerService(
        settings=cfg.model_copy(
            update={
                "LLM_PROVIDER": "decisions",
                "CATALYST_LLM_PROVIDER": "inherit",
            }
        )
    )
    assert lazy_dec._effective_provider() == "decisions"
    assert lazy_dec._get_decisions_client() is not None

    chat_override = CatalystAnalyzerService(
        settings=cfg.model_copy(
            update={
                "LLM_PROVIDER": "decisions",
                "CATALYST_LLM_PROVIDER": "chat",
            }
        )
    )
    assert chat_override._effective_provider() == "chat"

    nokey_dec = CatalystAnalyzerService(
        settings=cfg.model_copy(
            update={
                "OPENAI_API_KEY": "",
                "LLM_PROVIDER": "decisions",
                "CATALYST_LLM_PROVIDER": "inherit",
            }
        ),
        http_client=client,
    )
    nokey_res = await nokey_dec.evaluate_symbol("AAVE/USDT", force=True)
    assert nokey_res.source == "deterministic"
    await client.aclose()
