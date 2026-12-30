"""Stage-2 social, news, exchange announcement, and on-chain catalyst gate."""

import asyncio
import json
import logging
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

import httpx
from langchain_core.messages import SystemMessage
from langchain_core.output_parsers import PydanticOutputParser
from pydantic import BaseModel, Field, SecretStr

from financial_bot.config import Settings
from financial_bot.domain.breakout import (
    CatalystAssessment,
    CatalystVerdict,
)
from financial_bot.domain.tokens import TokenUsageRecord, calculate_token_cost
from financial_bot.services.decisions_client import (
    DecisionResponse,
    OpenAIDecisionsClient,
    normalize_rubric_score,
)

logger = logging.getLogger(__name__)

DEC_ZERO = Decimal("0")
DEC_ONE = Decimal("1")

SEVERE_NEGATIVE_KEYWORDS: tuple[str, ...] = (
    "hack",
    "hacked",
    "exploit",
    "exploited",
    "drained",
    "rug pull",
    "rugpull",
    "delist",
    "delisting",
    "insolven",
    "bankrupt",
    "arrested",
    "indicted",
    "sec sues",
    "exit scam",
)

POSITIVE_CATALYST_KEYWORDS: tuple[str, ...] = (
    "mainnet",
    "upgrade",
    "partnership",
    "buyback",
    "token burn",
    "listing",
    "launchpool",
    "etf",
    "integration",
    "institutional",
    "inflow",
    "surge",
    "adoption",
    "governance proposal",
)

EUPHORIA_TRAP_KEYWORDS: tuple[str, ...] = (
    "100x",
    "1000x",
    "guaranteed",
    "to the moon",
    "parabolic",
)

AMBIGUOUS_ENGLISH_TICKERS: frozenset[str] = frozenset(
    {
        "ACT",
        "AI",
        "AMP",
        "AR",
        "BASE",
        "BEAM",
        "BLAST",
        "CAP",
        "CORE",
        "DATA",
        "FLOW",
        "FUN",
        "GAS",
        "GRASS",
        "HIGH",
        "HOT",
        "HYPE",
        "ID",
        "IO",
        "KEY",
        "LINK",
        "LOW",
        "MAGIC",
        "MEME",
        "MODE",
        "MOVE",
        "NEAR",
        "OM",
        "ONE",
        "OP",
        "OPEN",
        "PEOPLE",
        "RARE",
        "REAL",
        "SAFE",
        "SC",
        "SCROLL",
        "SUN",
        "SUPER",
        "TIME",
        "TRUMP",
        "WIN",
    }
)


class LLMCatalystOutput(BaseModel):
    """Structured LLM assessment for an altcoin breakout candidate."""

    verdict: CatalystVerdict
    score: float = Field(ge=-1.0, le=1.0)
    reasoning: str


CATALYST_DECISION_QUESTIONS: list[dict[str, Any]] = [
    {
        "type": "choice",
        "name": "verdict",
        "instructions": (
            "Evaluate this Stage-1 altcoin breakout candidate using the "
            "supplied CoinGecko trending data, DefiLlama TVL flows, Bybit "
            "announcements, and 48h coin news/community threads."
        ),
        "choices": [
            {
                "value": "boost",
                "description": (
                    "Positive fundamental catalyst, exchange listing/promo, "
                    "top-10 CoinGecko trending momentum with constructive "
                    "news, or real on-chain TVL inflow."
                ),
            },
            {
                "value": "neutral",
                "description": (
                    "Routine, mixed, or absent off-chart news without a "
                    "decisive catalyst or asset-specific red flag."
                ),
            },
            {
                "value": "veto",
                "description": (
                    "Asset-specific red flag: hack, exploit, delisting, "
                    "lawsuit, major token unlock dump, whale liquidity "
                    "drain, or late-stage retail hype trap."
                ),
            },
        ],
    },
    {
        "type": "score",
        "name": "catalyst_score",
        "instructions": (
            "Rate the off-chart catalyst & on-chain conviction from "
            "severe negative red flag to high-conviction bullish catalyst."
        ),
        "levels": [
            {
                "label": "Severe Negative / Veto",
                "description": (
                    "Exploit, delisting, unlock dump, or whale TVL drain."
                ),
            },
            {
                "label": "Moderately Negative",
                "description": (
                    "Net negative headlines, TVL outflows, or hype risk."
                ),
            },
            {
                "label": "Neutral",
                "description": (
                    "No distinct off-chart catalyst or balanced signals."
                ),
            },
            {
                "label": "Moderately Bullish Catalyst",
                "description": (
                    "Constructive coin news, trending traction, or TVL growth."
                ),
            },
            {
                "label": "High-Conviction Bullish Catalyst",
                "description": (
                    "Major upgrade, listing/promo, institutional adoption, "
                    "or surging on-chain inflows."
                ),
            },
        ],
    },
    {
        "type": "choice",
        "name": "primary_driver",
        "instructions": (
            "Select the single primary factor driving this catalyst verdict."
        ),
        "choices": [
            {
                "value": "EXCHANGE_LISTING_OR_PROMO",
                "description": "Exchange listing, launchpool, or campaign.",
            },
            {
                "value": "PROTOCOL_UPGRADE_OR_PARTNERSHIP",
                "description": (
                    "Mainnet launch, upgrade, partnership, or buyback/burn."
                ),
            },
            {
                "value": "ONCHAIN_TVL_INFLOW",
                "description": "Material DefiLlama on-chain TVL inflow.",
            },
            {
                "value": "TRENDING_MOMENTUM",
                "description": (
                    "CoinGecko trending rank and sector rotation momentum."
                ),
            },
            {
                "value": "NO_DISTINCT_CATALYST",
                "description": "No major positive catalyst or severe risk.",
            },
            {
                "value": "TOKEN_UNLOCK_OR_WHALE_DUMP",
                "description": (
                    "Token unlock dilution, whale withdrawal, or TVL outflow."
                ),
            },
            {
                "value": "SECURITY_OR_REGULATORY_RISK",
                "description": "Hack, exploit, delisting, or regulatory hit.",
            },
            {
                "value": "LATE_EUPHORIA_TRAP",
                "description": "Unsustainable parabolic retail hype.",
            },
        ],
    },
]


def _safe_dec(val: Any, default: str = "0") -> Decimal:
    """Safely convert arbitrary API number/string to Decimal."""
    if val is None or val == "":
        return Decimal(default)
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _matches_token(text: str, base_coin: str) -> bool:
    """Return True if `base_coin` or `<BASE>USDT` appears as a whole token."""
    if not text or not base_coin:
        return False
    escaped = re.escape(base_coin.upper())
    pattern = rf"(?<![A-Z0-9]){escaped}(?:USDT|USD)?(?![A-Z0-9])"
    return re.search(pattern, text.upper()) is not None


def _is_relevant_asset_title(
    title: str,
    base_coin: str,
    project_name: str = "",
) -> bool:
    """Verify a headline refers to the crypto asset, not an English homonym."""
    if not title or not base_coin:
        return False
    body = title.rsplit(" - ", 1)[0] if " - " in title else title
    sym = base_coin.upper().strip()
    esc = re.escape(sym)

    # 1. Explicit ticker notation: $SYM, (SYM), [SYM], SYMUSDT, SYM/USD(T)
    explicit_pat = (
        rf"(?:\${esc}(?![A-Za-z0-9])"
        rf"|\({esc}\)"
        rf"|\[{esc}\]"
        rf"|(?<![A-Za-z0-9]){esc}[-/]?USDT?(?![A-Za-z0-9]))"
    )
    if re.search(explicit_pat, body, flags=re.IGNORECASE) is not None:
        return True

    # 2. Distinct resolved project name (e.g. "Starknet", "Data Network")
    clean_name = project_name.strip()
    if clean_name and clean_name.upper() != sym:
        name_pat = rf"(?<![A-Za-z0-9]){re.escape(clean_name)}(?![A-Za-z0-9])"
        if re.search(name_pat, body, flags=re.IGNORECASE) is not None:
            return True

    # 3. Bare ticker word: require exact ALL-CAPS in mixed-case titles for
    #    common English words (e.g. DATA vs "Customer Data", CAP vs "Loan Cap")
    if sym in AMBIGUOUS_ENGLISH_TICKERS:
        has_lower = any(ch.islower() for ch in body)
        if not has_lower:
            return False
        exact_caps = rf"(?<![A-Za-z0-9]){esc}(?![A-Za-z0-9])"
        return re.search(exact_caps, body) is not None

    return _matches_token(body, sym)


def _parse_rss_titles(xml_text: str, max_items: int = 8) -> list[str]:
    """Extract clean unique item titles from RSS XML."""
    titles: list[str] = []
    if not xml_text:
        return titles
    try:
        root = ET.fromstring(xml_text)
        for item in root.findall(".//item"):
            title_el = item.find("title")
            if title_el is not None and title_el.text:
                clean = title_el.text.strip()
                if clean and clean not in titles:
                    titles.append(clean)
                    if len(titles) >= max_items:
                        break
    except Exception as exc:
        logger.debug("RSS XML parse skipped: %s", exc)
    return titles


class CatalystAnalyzerService:
    """Evaluates shortlisted breakout candidates via news, social & TVL."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
        llm: Any | None = None,
        storage: Any | None = None,
        global_cache_ttl_seconds: int = 1800,
        symbol_cache_ttl_seconds: int = 900,
        decisions_client: OpenAIDecisionsClient | None = None,
    ) -> None:
        self.settings = settings
        self._client = http_client
        self._owns_client = http_client is None
        self._llm = llm
        self._decisions_client = decisions_client
        self.storage = storage
        self._global_ttl = global_cache_ttl_seconds
        self._symbol_ttl = symbol_cache_ttl_seconds

        self._global_cache_ts: float = 0.0
        self._delisting_titles: list[str] = []
        self._listing_titles: list[str] = []
        self._trending_ranks: dict[str, int] = {}
        self._trending_categories: list[str] = []
        self._tvl_map: dict[str, dict[str, Any]] = {}
        self._coin_names: dict[str, str] = {}
        self._symbol_cache: dict[str, tuple[float, CatalystAssessment]] = {}

    def _get_client(self) -> httpx.AsyncClient:
        """Lazily create shared AsyncClient for public intelligence feeds."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(12.0),
                follow_redirects=True,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (compatible; AntigravityCatalyst/1.0)"
                    )
                },
            )
            self._owns_client = True
        return self._client

    async def close(self) -> None:
        """Close internally owned AsyncClient."""
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    def _effective_provider(self) -> Literal["chat", "decisions"]:
        """Resolve active LLM backend ('decisions' or 'chat') for Stage-2."""
        override = self.settings.CATALYST_LLM_PROVIDER
        if override == "decisions":
            return "decisions"
        if override == "chat":
            return "chat"
        return self.settings.LLM_PROVIDER

    def _get_decisions_client(self) -> OpenAIDecisionsClient | None:
        """Lazily initialize OpenAI Decisions client (gpt-6-luna)."""
        if self._decisions_client is None and self.settings.OPENAI_API_KEY:
            self._decisions_client = OpenAIDecisionsClient(
                api_key=self.settings.OPENAI_API_KEY,
                base_url=self.settings.DECISIONS_API_BASE_URL,
            )
        return self._decisions_client

    def _get_llm(self) -> Any:
        """Lazily initialize ChatOpenAI when OPENAI_API_KEY is configured."""
        if self._llm is None and self.settings.OPENAI_API_KEY:
            try:
                from langchain_openai import ChatOpenAI

                self._llm = ChatOpenAI(
                    model=self.settings.LLM_MODEL,
                    temperature=0.0,
                    api_key=SecretStr(self.settings.OPENAI_API_KEY),
                )
            except Exception as exc:
                logger.warning("Could not initialize Catalyst LLM: %s", exc)
                self._llm = None
        return self._llm

    async def refresh_global_feeds(self, force: bool = False) -> None:
        """Refresh 30-min cached Bybit, CoinGecko, and DefiLlama feeds."""
        now = time.time()
        if (
            not force
            and self._global_cache_ts > 0.0
            and (now - self._global_cache_ts) < self._global_ttl
        ):
            return

        await asyncio.gather(
            self._fetch_bybit_announcements(),
            self._fetch_coingecko_trending(),
            self._fetch_defillama_tvl(),
        )
        self._global_cache_ts = now

    async def _fetch_bybit_announcements(self) -> None:
        """Pull Bybit v5 delistings, new listings, and launchpool promos."""
        client = self._get_client()
        base = self.settings.BYBIT_PUBLIC_API_BASE_URL.rstrip("/")
        delistings: list[str] = []
        listings: list[str] = []

        for ann_type, target in (
            ("delistings", delistings),
            ("new_crypto", listings),
            ("latest_activities", listings),
        ):
            try:
                resp = await client.get(
                    f"{base}/v5/announcements/index",
                    params={
                        "locale": "en-US",
                        "type": ann_type,
                        "limit": 15,
                    },
                )
                if resp.status_code == 200:
                    rows = resp.json().get("result", {}).get("list", [])
                    for row in rows:
                        title = str(row.get("title", "")).strip()
                        if title and title not in target:
                            target.append(title)
            except Exception as exc:
                logger.debug(
                    "Bybit announcement fetch (%s) failed: %s", ann_type, exc
                )

        self._delisting_titles = delistings
        self._listing_titles = listings

    async def _fetch_coingecko_trending(self) -> None:
        """Fetch top trending coins and narrative categories from CoinGecko."""
        client = self._get_client()
        try:
            resp = await client.get(
                "https://api.coingecko.com/api/v3/search/trending"
            )
            if resp.status_code != 200:
                return
            payload = resp.json()
            ranks: dict[str, int] = {}
            for idx, entry in enumerate(payload.get("coins", []), start=1):
                item = entry.get("item", {}) or {}
                sym = str(item.get("symbol", "")).upper().strip()
                cname = str(item.get("name", "")).strip()
                if sym and sym not in ranks:
                    ranks[sym] = idx
                    if cname:
                        self._coin_names.setdefault(sym, cname)

            cats: list[str] = []
            for cat in payload.get("categories", [])[:6]:
                name = str(cat.get("name", "")).strip()
                chg = _safe_dec(cat.get("market_cap_1h_change"))
                if name and chg >= DEC_ZERO:
                    cats.append(name)

            self._trending_ranks = ranks
            self._trending_categories = cats
        except Exception as exc:
            logger.debug("CoinGecko trending fetch failed: %s", exc)

    async def _fetch_defillama_tvl(self) -> None:
        """Aggregate DefiLlama protocol & L1/L2 chain TVL into a slim dict."""
        client = self._get_client()
        slim: dict[str, dict[str, Any]] = {}
        try:
            p_resp, c_resp = await asyncio.gather(
                client.get("https://api.llama.fi/protocols"),
                client.get("https://api.llama.fi/v2/chains"),
                return_exceptions=True,
            )

            if (
                isinstance(p_resp, httpx.Response)
                and p_resp.status_code == 200
            ):
                for p in p_resp.json():
                    sym = str(p.get("symbol") or "").upper().strip()
                    tvl = _safe_dec(p.get("tvl"))
                    if not sym or sym == "-" or tvl <= DEC_ZERO:
                        continue
                    c1 = _safe_dec(p.get("change_1d"))
                    c7 = _safe_dec(p.get("change_7d"))
                    cat = str(p.get("category") or "")
                    cur = slim.get(sym)
                    if cur is None:
                        slim[sym] = {
                            "tvl": tvl,
                            "top_tvl": tvl,
                            "change_1d": c1,
                            "change_7d": c7,
                            "category": cat,
                        }
                    else:
                        new_tot = cur["tvl"] + tvl
                        # TVL-weighted delta across sub-protocols
                        cur["change_1d"] = (
                            cur["change_1d"] * cur["tvl"] + c1 * tvl
                        ) / new_tot
                        cur["change_7d"] = (
                            cur["change_7d"] * cur["tvl"] + c7 * tvl
                        ) / new_tot
                        cur["tvl"] = new_tot
                        if tvl > cur["top_tvl"]:
                            cur["top_tvl"] = tvl
                            cur["category"] = cat

            if (
                isinstance(c_resp, httpx.Response)
                and c_resp.status_code == 200
            ):
                for ch in c_resp.json():
                    sym = str(ch.get("tokenSymbol") or "").upper().strip()
                    tvl = _safe_dec(ch.get("tvl"))
                    if not sym or tvl <= DEC_ZERO:
                        continue
                    if sym not in slim:
                        slim[sym] = {
                            "tvl": tvl,
                            "top_tvl": tvl,
                            "change_1d": DEC_ZERO,
                            "change_7d": DEC_ZERO,
                            "category": "Chain",
                        }
                    elif tvl > slim[sym]["tvl"]:
                        slim[sym]["tvl"] = tvl

            self._tvl_map = slim
        except Exception as exc:
            logger.debug("DefiLlama TVL refresh failed: %s", exc)

    async def _resolve_project_name(self, base_coin: str) -> str:
        """Resolve canonical project name for `base_coin` via CoinGecko."""
        sym = base_coin.upper().strip()
        if sym in self._coin_names:
            return self._coin_names[sym]

        client = self._get_client()
        resolved = ""
        try:
            resp = await client.get(
                "https://api.coingecko.com/api/v3/search",
                params={"query": sym},
            )
            if resp.status_code == 200:
                matches: list[tuple[int, str]] = []
                for item in resp.json().get("coins", []):
                    c_sym = str(item.get("symbol") or "").upper().strip()
                    c_name = str(item.get("name") or "").strip()
                    if c_sym != sym or not c_name:
                        continue
                    raw_rank = item.get("market_cap_rank")
                    rank = int(raw_rank) if raw_rank is not None else 999_999
                    matches.append((rank, c_name))
                if matches:
                    matches.sort(key=lambda pair: pair[0])
                    resolved = matches[0][1]
        except Exception as exc:
            logger.debug("CoinGecko name lookup (%s) skipped: %s", sym, exc)

        self._coin_names[sym] = resolved
        return resolved

    async def _fetch_coin_news_and_community(
        self,
        base_coin: str,
        project_name: str = "",
    ) -> tuple[list[str], list[str]]:
        """Fetch 48h coin news RSS + Reddit/HackerNews community threads."""
        client = self._get_client()
        clean_name = project_name.strip()
        if clean_name and clean_name.upper() != base_coin.upper():
            asset_term = f'"{clean_name}" OR {base_coin}'
            hn_term = f"{clean_name} {base_coin}"
        else:
            asset_term = f"{base_coin} crypto"
            hn_term = f"{base_coin} crypto"

        q_news = urllib.parse.quote(f"({asset_term}) crypto when:2d")
        q_reddit = urllib.parse.quote(
            f"site:reddit.com ({asset_term}) crypto when:2d"
        )
        q_hn = urllib.parse.quote(hn_term)
        since_unix = int(time.time()) - 172_800

        news_url = (
            f"https://news.google.com/rss/search?q={q_news}"
            f"&hl=en-US&gl=US&ceid=US:en"
        )
        reddit_url = (
            f"https://news.google.com/rss/search?q={q_reddit}"
            f"&hl=en-US&gl=US&ceid=US:en"
        )
        hn_url = (
            f"https://hn.algolia.com/api/v1/search_by_date?query={q_hn}"
            f"&tags=story&numericFilters=created_at_i>{since_unix}"
            f"&hitsPerPage=10"
        )

        news_titles: list[str] = []
        community_titles: list[str] = []

        results = await asyncio.gather(
            client.get(news_url),
            client.get(reddit_url),
            client.get(hn_url),
            return_exceptions=True,
        )

        if (
            isinstance(results[0], httpx.Response)
            and results[0].status_code == 200
        ):
            raw_news = _parse_rss_titles(results[0].text, max_items=40)
            news_titles = [
                t
                for t in raw_news
                if _is_relevant_asset_title(t, base_coin, clean_name)
            ][:8]

        if (
            isinstance(results[1], httpx.Response)
            and results[1].status_code == 200
        ):
            raw_reddit = _parse_rss_titles(results[1].text, max_items=25)
            for t in raw_reddit:
                if _is_relevant_asset_title(t, base_coin, clean_name):
                    community_titles.append(f"[Reddit] {t}")
                    if len(community_titles) >= 5:
                        break

        if (
            isinstance(results[2], httpx.Response)
            and results[2].status_code == 200
        ):
            try:
                hn_added = 0
                for hit in results[2].json().get("hits", [])[:10]:
                    title = str(hit.get("title") or "").strip()
                    if title and _is_relevant_asset_title(
                        title, base_coin, clean_name
                    ):
                        community_titles.append(f"[HN] {title}")
                        hn_added += 1
                        if hn_added >= 4:
                            break
            except Exception:
                pass

        return news_titles, community_titles

    def _score_to_adjustment(
        self, verdict: CatalystVerdict, score: Decimal
    ) -> Decimal:
        """Map catalyst verdict and [-1, 1] score to probability delta."""
        if verdict == CatalystVerdict.VETO:
            return Decimal("-0.5000")
        max_boost = self.settings.BREAKOUT_MAX_CATALYST_BOOST
        if verdict == CatalystVerdict.BOOST:
            pos = max(Decimal("0.20"), min(DEC_ONE, score))
            return (pos * max_boost).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )
        # Neutral: mild tilt within [-0.04, +0.03]
        raw_adj = score * Decimal("0.04")
        clamped = max(Decimal("-0.0400"), min(Decimal("0.0300"), raw_adj))
        return clamped.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    def _evaluate_deterministic(
        self,
        symbol: str,
        base_coin: str,
        news_titles: list[str],
        community_titles: list[str],
        listing_hits: list[str],
        trending_rank: int | None,
        tvl_info: dict[str, Any] | None,
    ) -> tuple[CatalystVerdict, Decimal, str]:
        """Rule-based multi-source catalyst scorer when LLM is unavailable."""
        combined_text = " | ".join(
            news_titles + community_titles + listing_hits
        ).lower()

        severe_hits = [
            kw for kw in SEVERE_NEGATIVE_KEYWORDS if kw in combined_text
        ]
        if severe_hits:
            return (
                CatalystVerdict.VETO,
                Decimal("-0.90"),
                f"Severe risk keywords detected: {', '.join(severe_hits[:3])}",
            )

        score = DEC_ZERO
        reasons: list[str] = []

        if trending_rank is not None:
            boost = Decimal("0.35") if trending_rank <= 7 else Decimal("0.22")
            score += boost
            reasons.append(f"CoinGecko trending #{trending_rank}")

        if listing_hits:
            score += Decimal("0.35")
            reasons.append("Bybit official listing/activity match")

        if tvl_info is not None:
            c1 = _safe_dec(tvl_info.get("change_1d"))
            c7 = _safe_dec(tvl_info.get("change_7d"))
            if c1 >= Decimal("3.0") or c7 >= Decimal("8.0"):
                score += Decimal("0.25")
                reasons.append(
                    f"DefiLlama TVL inflow (1d={c1:.1f}%, 7d={c7:.1f}%)"
                )
            elif c1 <= Decimal("-8.0") or c7 <= Decimal("-18.0"):
                score -= Decimal("0.25")
                reasons.append(
                    f"DefiLlama TVL outflow (1d={c1:.1f}%, 7d={c7:.1f}%)"
                )

        pos_kw = [
            kw for kw in POSITIVE_CATALYST_KEYWORDS if kw in combined_text
        ]
        if pos_kw:
            kw_bonus = min(
                Decimal("0.35"),
                Decimal("0.12") * Decimal(str(len(pos_kw))),
            )
            score += kw_bonus
            reasons.append(f"Catalyst keywords: {', '.join(pos_kw[:3])}")

        euphoria_kw = [
            kw for kw in EUPHORIA_TRAP_KEYWORDS if kw in combined_text
        ]
        if len(euphoria_kw) >= 2:
            score -= Decimal("0.25")
            reasons.append("Late retail euphoria keywords penalized")

        if community_titles and score > DEC_ZERO:
            score += Decimal("0.10")
            reasons.append(f"{len(community_titles)} active community threads")

        score = max(Decimal("-1.00"), min(DEC_ONE, score)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        if score <= Decimal("-0.50"):
            verdict = CatalystVerdict.VETO
        elif score >= Decimal("0.30"):
            verdict = CatalystVerdict.BOOST
        else:
            verdict = CatalystVerdict.NEUTRAL

        summary = (
            "; ".join(reasons)
            if reasons
            else f"No distinct off-chart catalyst found for {symbol}"
        )
        return verdict, score, summary

    async def _evaluate_with_llm(
        self,
        symbol: str,
        math_probability: Decimal,
        news_titles: list[str],
        community_titles: list[str],
        listing_hits: list[str],
        trending_rank: int | None,
        tvl_info: dict[str, Any] | None,
        llm: Any,
    ) -> tuple[CatalystVerdict, Decimal, str]:
        """Run gpt-4o-mini Stage-2 catalyst & red-flag verification."""
        parser = PydanticOutputParser(pydantic_object=LLMCatalystOutput)
        tvl_summary = (
            {
                "tvl_usd": f"{_safe_dec(tvl_info.get('tvl')):.0f}",
                "change_1d_pct": f"{_safe_dec(tvl_info.get('change_1d')):.2f}",
                "change_7d_pct": f"{_safe_dec(tvl_info.get('change_7d')):.2f}",
                "category": str(tvl_info.get("category", "")),
            }
            if tvl_info is not None
            else None
        )

        news_block = "\n".join(f"- {t}" for t in news_titles) or "- None"
        comm_block = "\n".join(f"- {t}" for t in community_titles) or "- None"
        prompt_text = (
            f"You are a Senior Crypto Catalyst & Risk Analyst verifying a "
            f"Stage-1 quantitative breakout candidate on Bybit Spot.\n"
            f"Pair: {symbol} | Stage-1 Math P(breakout): {math_probability}\n"
            f"CoinGecko Trending Rank: {trending_rank or 'Not trending'} | "
            f"Top Rotating Categories: {self._trending_categories}\n"
            f"DefiLlama On-Chain TVL: {json.dumps(tvl_summary)}\n"
            f"Bybit Official Announcements: {listing_hits or 'None'}\n"
            f"Recent 48h Coin News:\n{news_block}\n"
            f"Recent 48h Reddit/HN Community Threads:\n{comm_block}\n\n"
            f"Rules:\n"
            f"1. Return verdict='veto' (score -1.0 to -0.5) if there is any "
            f"hack, exploit, delisting, regulatory lawsuit, unlock dump, "
            f"whale liquidity drain, or obvious hype trap specifically "
            f"affecting this asset.\n"
            f"2. Return verdict='boost' (score +0.30 to +1.0) if there is a "
            f"positive catalyst, exchange listing/promo, top-10 CoinGecko "
            f"trending momentum with constructive news, or real on-chain TVL "
            f"inflow supporting a multi-hour/multi-day expansion.\n"
            f"3. Otherwise return verdict='neutral' (score -0.20 to +0.25).\n"
            f"{parser.get_format_instructions()}"
        )

        response = await llm.ainvoke([SystemMessage(content=prompt_text)])
        raw_content = (
            response.content if hasattr(response, "content") else str(response)
        )
        parsed: LLMCatalystOutput = parser.parse(str(raw_content))
        self._record_llm_usage(
            response=response,
            prompt_text=prompt_text,
            response_text=str(raw_content),
        )
        score_dec = Decimal(str(parsed.score)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return parsed.verdict, score_dec, parsed.reasoning

    def _record_llm_usage(
        self,
        response: Any,
        prompt_text: str,
        response_text: str,
    ) -> None:
        """Persist Stage-2 catalyst LLM token cost to SQLite."""
        if self.storage is None:
            return
        try:
            usage = getattr(response, "usage_metadata", None) or {}
            p_toks = usage.get("input_tokens")
            c_toks = usage.get("output_tokens")
            t_toks = usage.get("total_tokens")

            if p_toks is None:
                resp_meta = getattr(response, "response_metadata", {}) or {}
                tok_u = resp_meta.get("token_usage", {})
                p_toks = tok_u.get("prompt_tokens", 0)
                c_toks = tok_u.get("completion_tokens", 0)
                t_toks = tok_u.get("total_tokens", 0)

            p_toks = int(p_toks or 0)
            c_toks = int(c_toks or 0)
            t_toks = int(t_toks or (p_toks + c_toks))

            model_name = getattr(self._llm, "model_name", None)
            if not model_name:
                resp_meta = getattr(response, "response_metadata", {}) or {}
                model_name = resp_meta.get(
                    "model_name", self.settings.LLM_MODEL
                )

            cost = calculate_token_cost(
                model=str(model_name),
                prompt_tokens=p_toks,
                completion_tokens=c_toks,
            )
            self.storage.record_token_usage(
                TokenUsageRecord(
                    timestamp=datetime.now(UTC).isoformat(),
                    caller="breakout_catalyst",
                    model=str(model_name),
                    prompt_tokens=p_toks,
                    completion_tokens=c_toks,
                    total_tokens=t_toks,
                    cost_usd=cost,
                    prompt_preview=prompt_text[:250],
                    response_preview=response_text[:250],
                )
            )
        except Exception as exc:
            logger.warning("Failed to record catalyst token usage: %s", exc)

    async def _evaluate_with_decisions(
        self,
        symbol: str,
        math_probability: Decimal,
        news_titles: list[str],
        community_titles: list[str],
        listing_hits: list[str],
        trending_rank: int | None,
        tvl_info: dict[str, Any] | None,
        client: OpenAIDecisionsClient,
    ) -> tuple[CatalystVerdict, Decimal, str]:
        """Run OpenAI Decisions API (gpt-6-luna) Stage-2 catalyst gate."""
        tvl_summary = (
            {
                "tvl_usd": f"{_safe_dec(tvl_info.get('tvl')):.0f}",
                "change_1d_pct": f"{_safe_dec(tvl_info.get('change_1d')):.2f}",
                "change_7d_pct": f"{_safe_dec(tvl_info.get('change_7d')):.2f}",
                "category": str(tvl_info.get("category", "")),
            }
            if tvl_info is not None
            else None
        )
        evidence = {
            "symbol": symbol,
            "stage1_math_probability": str(math_probability),
            "coingecko_trending_rank": trending_rank,
            "rotating_categories": self._trending_categories,
            "defillama_tvl": tvl_summary,
            "bybit_official_announcements": listing_hits,
            "recent_48h_coin_news": news_titles,
            "recent_48h_community_threads": community_titles,
        }
        input_text = (
            f"Altcoin Stage-2 breakout catalyst evidence:\n"
            f"{json.dumps(evidence, indent=2)}"
        )
        decision_resp = await client.create_decision(
            input_data=input_text,
            questions=CATALYST_DECISION_QUESTIONS,
        )

        verdict_ans = decision_resp.answers.get("verdict")
        score_ans = decision_resp.answers.get("catalyst_score")
        driver_ans = decision_resp.answers.get("primary_driver")
        if (
            not verdict_ans
            or not score_ans
            or not driver_ans
            or verdict_ans.get("type") != "choice"
            or score_ans.get("type") != "score"
            or driver_ans.get("type") != "choice"
        ):
            raise ValueError(
                "Decisions API returned missing or refused catalyst answers"
            )

        raw_verdict = CatalystVerdict(str(verdict_ans["choice"]))
        raw_conf = _safe_dec(verdict_ans.get("confidence", 0))
        score_dec = normalize_rubric_score(score_ans["score"], num_levels=5)
        min_boost_conf = self.settings.BREAKOUT_CATALYST_MIN_BOOST_CONFIDENCE
        min_boost_score = self.settings.BREAKOUT_CATALYST_MIN_BOOST_SCORE

        downgrade_note = ""
        if raw_verdict == CatalystVerdict.VETO:
            verdict = CatalystVerdict.VETO
            if score_dec > Decimal("-0.50"):
                score_dec = Decimal("-0.50")
        elif raw_verdict == CatalystVerdict.BOOST:
            if raw_conf < min_boost_conf or score_dec < min_boost_score:
                verdict = CatalystVerdict.NEUTRAL
                score_dec = min(Decimal("0.25"), score_dec)
                downgrade_note = " [low-conf boost->neutral]"
            else:
                verdict = CatalystVerdict.BOOST
        else:
            verdict = CatalystVerdict.NEUTRAL

        driver = str(driver_ans["choice"])
        conf_pct = (raw_conf * Decimal("100")).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
        top_news = f" | top: {news_titles[0][:80]}" if news_titles else ""
        reasoning = (
            f"Decisions ({decision_resp.model}): {verdict.value} "
            f"({conf_pct}% conf), score {score_dec}, "
            f"driver={driver}{downgrade_note}{top_news}"
        )

        self._record_decisions_usage(
            decision_resp=decision_resp,
            prompt_text=input_text,
            response_text=json.dumps(decision_resp.raw_answers),
        )
        return verdict, score_dec, reasoning

    def _record_decisions_usage(
        self,
        decision_resp: DecisionResponse,
        prompt_text: str,
        response_text: str,
    ) -> None:
        """Persist Stage-2 OpenAI Decisions API token cost to SQLite."""
        if self.storage is None:
            return
        try:
            usage = decision_resp.usage
            cost = calculate_token_cost(
                model=decision_resp.model,
                prompt_tokens=usage.input_tokens,
                completion_tokens=usage.output_tokens,
                cached_tokens=usage.cached_tokens,
            )
            self.storage.record_token_usage(
                TokenUsageRecord(
                    timestamp=datetime.now(UTC).isoformat(),
                    caller="breakout_catalyst",
                    model=decision_resp.model,
                    prompt_tokens=usage.input_tokens,
                    completion_tokens=usage.output_tokens,
                    total_tokens=usage.total_tokens,
                    cost_usd=cost,
                    prompt_preview=prompt_text[:250],
                    response_preview=response_text[:250],
                )
            )
        except Exception as exc:
            logger.warning(
                "Failed to record Decisions catalyst token usage: %s", exc
            )

    async def evaluate_symbol(
        self,
        symbol: str,
        math_probability: Decimal = Decimal("0.60"),
        force: bool = False,
    ) -> CatalystAssessment:
        """Run Stage-2 multi-source catalyst verification for `symbol`."""
        norm_sym = symbol.upper().strip()
        base_coin = norm_sym.split("/")[0] if "/" in norm_sym else norm_sym
        now = time.time()

        if not force and norm_sym in self._symbol_cache:
            cached_ts, cached_val = self._symbol_cache[norm_sym]
            if (now - cached_ts) < self._symbol_ttl:
                return cached_val

        await self.refresh_global_feeds(force=force)
        project_name = await self._resolve_project_name(base_coin)
        (
            news_titles,
            community_titles,
        ) = await self._fetch_coin_news_and_community(
            base_coin, project_name=project_name
        )

        delisting_hits = [
            t for t in self._delisting_titles if _matches_token(t, base_coin)
        ]
        listing_hits = [
            t for t in self._listing_titles if _matches_token(t, base_coin)
        ]
        trending_rank = self._trending_ranks.get(base_coin)
        tvl_info = self._tvl_map.get(base_coin)

        tvl_usd = (
            _safe_dec(tvl_info.get("tvl")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if tvl_info
            else DEC_ZERO
        )
        tvl_1d = (
            _safe_dec(tvl_info.get("change_1d")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if tvl_info
            else DEC_ZERO
        )
        tvl_7d = (
            _safe_dec(tvl_info.get("change_7d")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if tvl_info
            else DEC_ZERO
        )
        prot_cat = str(tvl_info.get("category", "")) if tvl_info else ""

        # 1. Hard deterministic safety veto on official Bybit delisting
        if delisting_hits:
            assessment = CatalystAssessment(
                symbol=norm_sym,
                verdict=CatalystVerdict.VETO,
                catalyst_score=Decimal("-1.00"),
                probability_adjustment=Decimal("-0.5000"),
                is_trending_coingecko=trending_rank is not None,
                trending_rank=trending_rank,
                trending_categories=list(self._trending_categories),
                tvl_usd=tvl_usd,
                tvl_change_1d_pct=tvl_1d,
                tvl_change_7d_pct=tvl_7d,
                protocol_category=prot_cat,
                bybit_announcements=delisting_hits,
                news_headlines=news_titles,
                community_threads=community_titles,
                source="deterministic",
                reasoning=(
                    f"Bybit delisting notice matched: {delisting_hits[0]}"
                ),
            )
            self._symbol_cache[norm_sym] = (now, assessment)
            return assessment

        # 2. Evaluate via Decisions API (gpt-6-luna) or ChatOpenAI when
        #    available and context exists, falling back to rule engine.
        source = "deterministic"
        has_context = bool(
            news_titles
            or community_titles
            or listing_hits
            or trending_rank is not None
            or tvl_info is not None
        )
        provider = self._effective_provider()

        if has_context and provider == "decisions":
            dec_client = self._get_decisions_client()
            if dec_client is not None:
                try:
                    (
                        verdict,
                        score,
                        reasoning,
                    ) = await self._evaluate_with_decisions(
                        symbol=norm_sym,
                        math_probability=math_probability,
                        news_titles=news_titles,
                        community_titles=community_titles,
                        listing_hits=listing_hits,
                        trending_rank=trending_rank,
                        tvl_info=tvl_info,
                        client=dec_client,
                    )
                    source = "decisions"
                except Exception as exc:
                    logger.warning(
                        "Catalyst Decisions evaluation failed for %s (%s); "
                        "using deterministic fallback",
                        norm_sym,
                        exc,
                    )
                    verdict, score, reasoning = self._evaluate_deterministic(
                        symbol=norm_sym,
                        base_coin=base_coin,
                        news_titles=news_titles,
                        community_titles=community_titles,
                        listing_hits=listing_hits,
                        trending_rank=trending_rank,
                        tvl_info=tvl_info,
                    )
            else:
                verdict, score, reasoning = self._evaluate_deterministic(
                    symbol=norm_sym,
                    base_coin=base_coin,
                    news_titles=news_titles,
                    community_titles=community_titles,
                    listing_hits=listing_hits,
                    trending_rank=trending_rank,
                    tvl_info=tvl_info,
                )
        elif has_context:
            llm_client = self._get_llm()
            if llm_client is not None:
                try:
                    verdict, score, reasoning = await self._evaluate_with_llm(
                        symbol=norm_sym,
                        math_probability=math_probability,
                        news_titles=news_titles,
                        community_titles=community_titles,
                        listing_hits=listing_hits,
                        trending_rank=trending_rank,
                        tvl_info=tvl_info,
                        llm=llm_client,
                    )
                    source = "llm"
                except Exception as exc:
                    logger.warning(
                        "Catalyst LLM evaluation failed for %s (%s); "
                        "using deterministic fallback",
                        norm_sym,
                        exc,
                    )
                    verdict, score, reasoning = self._evaluate_deterministic(
                        symbol=norm_sym,
                        base_coin=base_coin,
                        news_titles=news_titles,
                        community_titles=community_titles,
                        listing_hits=listing_hits,
                        trending_rank=trending_rank,
                        tvl_info=tvl_info,
                    )
            else:
                verdict, score, reasoning = self._evaluate_deterministic(
                    symbol=norm_sym,
                    base_coin=base_coin,
                    news_titles=news_titles,
                    community_titles=community_titles,
                    listing_hits=listing_hits,
                    trending_rank=trending_rank,
                    tvl_info=tvl_info,
                )
        else:
            verdict, score, reasoning = self._evaluate_deterministic(
                symbol=norm_sym,
                base_coin=base_coin,
                news_titles=news_titles,
                community_titles=community_titles,
                listing_hits=listing_hits,
                trending_rank=trending_rank,
                tvl_info=tvl_info,
            )

        adj = self._score_to_adjustment(verdict, score)
        assessment = CatalystAssessment(
            symbol=norm_sym,
            verdict=verdict,
            catalyst_score=score,
            probability_adjustment=adj,
            is_trending_coingecko=trending_rank is not None,
            trending_rank=trending_rank,
            trending_categories=list(self._trending_categories),
            tvl_usd=tvl_usd,
            tvl_change_1d_pct=tvl_1d,
            tvl_change_7d_pct=tvl_7d,
            protocol_category=prot_cat,
            bybit_announcements=listing_hits,
            news_headlines=news_titles,
            community_threads=community_titles,
            source=source,
            reasoning=reasoning,
        )
        self._symbol_cache[norm_sym] = (now, assessment)
        return assessment
