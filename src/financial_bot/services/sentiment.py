"""Out-of-band macro crypto sentiment analysis using LangChain."""

import hashlib
import json
import logging
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

import httpx
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import PromptTemplate
from pydantic import SecretStr

from financial_bot.config import Settings
from financial_bot.domain.models import (
    RiskLevel,
    SentimentClassification,
    SentimentResult,
)
from financial_bot.domain.tokens import TokenUsageRecord, calculate_token_cost
from financial_bot.services.decisions_client import (
    DECISIONS_MODEL,
    DecisionResponse,
    OpenAIDecisionsClient,
    normalize_rubric_score,
)

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

SENTIMENT_PROMPT_TEMPLATE = """You are a senior quantitative risk analyst.
Analyze the following crypto news headlines and determine the overall macro
market sentiment and operational risk level for trading.

Headlines:
{headlines}

{format_instructions}
"""


SENTIMENT_DECISION_QUESTIONS: list[dict[str, Any]] = [
    {
        "type": "choice",
        "name": "macro_sentiment",
        "instructions": (
            "Classify the overall macro crypto market sentiment reflected "
            "by these news headlines."
        ),
        "choices": [
            {
                "value": "BULLISH",
                "description": (
                    "Predominantly positive momentum, adoption, inflows, "
                    "or upward catalysts."
                ),
            },
            {
                "value": "NEUTRAL",
                "description": (
                    "Balanced, mixed, or sideways market signals without "
                    "clear directional bias."
                ),
            },
            {
                "value": "BEARISH",
                "description": (
                    "Predominantly negative news, selloffs, hacks, bans, "
                    "or downward pressure."
                ),
            },
        ],
    },
    {
        "type": "choice",
        "name": "risk_level",
        "instructions": (
            "Assess the operational trading risk level for spot grid "
            "trading based on these headlines."
        ),
        "choices": [
            {
                "value": "LOW",
                "description": (
                    "Calm or constructive macro backdrop with low tail risk."
                ),
            },
            {
                "value": "MEDIUM",
                "description": (
                    "Moderate uncertainty or routine market volatility."
                ),
            },
            {
                "value": "HIGH",
                "description": (
                    "Elevated crash risk, regulatory shocks, exchange hacks, "
                    "or severe instability."
                ),
            },
        ],
    },
    {
        "type": "score",
        "name": "sentiment_score",
        "instructions": (
            "Rate the overall macro crypto sentiment from strongly bearish "
            "to strongly bullish."
        ),
        "levels": [
            {
                "label": "Strongly Bearish",
                "description": (
                    "Severe downside panic, major hacks, or systemic shocks."
                ),
            },
            {
                "label": "Moderately Bearish",
                "description": (
                    "Net negative headlines and cautious risk-off tone."
                ),
            },
            {
                "label": "Neutral",
                "description": (
                    "Balanced or range-bound news without strong bias."
                ),
            },
            {
                "label": "Moderately Bullish",
                "description": (
                    "Net positive developments and constructive momentum."
                ),
            },
            {
                "label": "Strongly Bullish",
                "description": (
                    "Strong broad rally, major inflows, or high-conviction "
                    "bullish catalysts."
                ),
            },
        ],
    },
]


class SentimentService:
    """Asynchronous sentiment analyzer evaluating macro news headlines."""

    def __init__(
        self,
        settings: Settings,
        llm: Any | None = None,
        http_client: httpx.AsyncClient | None = None,
        storage: Any | None = None,
        decisions_client: OpenAIDecisionsClient | None = None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self._http_client = http_client
        self.storage = storage
        self._decisions_client = decisions_client
        self.parser = PydanticOutputParser(pydantic_object=SentimentResult)
        self.prompt = PromptTemplate(
            template=SENTIMENT_PROMPT_TEMPLATE,
            input_variables=["headlines"],
            partial_variables={
                "format_instructions": self.parser.get_format_instructions()
            },
        )
        self._last_result: SentimentResult = SentimentResult(
            sentiment=SentimentClassification.NEUTRAL,
            risk_level=RiskLevel.MEDIUM,
            score=Decimal("0.00"),
            reasoning="Initial state",
        )
        self._last_headlines_hash: str | None = None

    def _get_llm(self) -> Any:
        """Lazily initialize ChatOpenAI if API key is provided."""
        if self.llm is None and getattr(self.settings, "OPENAI_API_KEY", None):
            try:
                from langchain_openai import ChatOpenAI

                self.llm = ChatOpenAI(
                    model=self.settings.LLM_MODEL,
                    temperature=0.1,
                    api_key=SecretStr(self.settings.OPENAI_API_KEY),
                )
            except Exception as exc:
                logger.warning("Failed to initialize ChatOpenAI: %s", exc)
        return self.llm

    def _get_decisions_client(self) -> OpenAIDecisionsClient | None:
        """Lazily initialize OpenAI Decisions client (gpt-6-luna only)."""
        if self._decisions_client is None and getattr(
            self.settings, "OPENAI_API_KEY", None
        ):
            self._decisions_client = OpenAIDecisionsClient(
                api_key=self.settings.OPENAI_API_KEY,
                base_url=self.settings.DECISIONS_API_BASE_URL,
            )
        return self._decisions_client

    async def get_latest_sentiment(self) -> SentimentResult:
        """Return the most recently computed sentiment result."""
        return self._last_result

    def _parse_rss_titles(self, content: str) -> list[str]:
        """Extract headline titles from standard RSS XML content."""
        titles: list[str] = []
        try:
            root = ET.fromstring(content)
            for item in root.findall(".//item"):
                title_elem = item.find("title")
                if title_elem is not None and title_elem.text:
                    clean = title_elem.text.strip()
                    if clean and clean not in titles:
                        titles.append(clean)
        except Exception as exc:
            logger.debug("Failed to parse RSS XML: %s", exc)
        return titles

    async def fetch_headlines(self) -> list[str]:
        """Fetch macro crypto news headlines from free public RSS feeds."""
        client = self._http_client or httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (TradingBot/1.0)"},
        )

        close_client = self._http_client is None
        feeds = getattr(
            self.settings,
            "RSS_FEEDS",
            [self.settings.NEWS_FEED_URL],
        )
        collected: list[str] = []

        try:
            for feed_url in feeds:
                try:
                    resp = await client.get(feed_url)
                    if resp.status_code == 200:
                        text = resp.text
                        titles = self._parse_rss_titles(text)
                        if not titles:
                            try:
                                data = resp.json()
                                results = data.get("results", [])
                                titles = [
                                    item.get("title", "").strip()
                                    for item in results
                                    if item.get("title")
                                ]
                            except Exception:
                                pass
                        for t in titles:
                            if t and t not in collected:
                                collected.append(t)
                except Exception as exc:
                    logger.warning(
                        "Failed to fetch RSS feed %s: %s",
                        feed_url,
                        exc,
                    )

            if collected:
                return collected[:15]
        finally:
            if close_client:
                await client.aclose()

        return [
            "Litecoin network hash rate reaches consistent baseline stability",
            "Crypto market exhibits sideways consolidation within range",
        ]

    async def evaluate_sentiment(
        self, headlines: list[str] | None = None
    ) -> SentimentResult:
        """Analyze headlines and return structured sentiment classification."""
        is_scheduled_poll = headlines is None
        target_headlines = (
            headlines
            if headlines is not None
            else await self.fetch_headlines()
        )
        headlines_hash = hashlib.sha256(
            json.dumps(list(target_headlines)).encode("utf-8")
        ).hexdigest()
        if (
            is_scheduled_poll
            and self._last_headlines_hash == headlines_hash
            and self._last_result.reasoning != "Initial state"
        ):
            logger.debug(
                "Headlines unchanged (hash=%s); reusing cached sentiment.",
                headlines_hash[:12],
            )
            return self._last_result

        formatted_headlines = "\n".join(f"- {h}" for h in target_headlines)

        if self.settings.LLM_PROVIDER == "decisions":
            decisions_client = self._get_decisions_client()
            if decisions_client is not None:
                try:
                    result = await self._evaluate_with_decisions(
                        headlines=target_headlines,
                        formatted_headlines=formatted_headlines,
                        client=decisions_client,
                    )
                    self._last_result = result
                    self._last_headlines_hash = headlines_hash
                    logger.info(
                        "Sentiment evaluated via Decisions (%s): %s (%s)",
                        DECISIONS_MODEL,
                        result.sentiment,
                        result.risk_level,
                    )
                    return result
                except Exception as exc:
                    logger.warning(
                        "Decisions API sentiment evaluation failed: %s. "
                        "Using fallback.",
                        exc,
                    )
        else:
            active_llm = self._get_llm()
            if active_llm is not None:
                try:
                    formatted_prompt = self.prompt.format(
                        headlines=formatted_headlines
                    )
                    response = await active_llm.ainvoke(formatted_prompt)
                    raw_text = (
                        response.content
                        if hasattr(response, "content")
                        else str(response)
                    )
                    result = self.parser.parse(raw_text)
                    self._last_result = result
                    self._last_headlines_hash = headlines_hash
                    self._record_llm_usage(
                        response=response,
                        prompt_text=formatted_prompt,
                        response_text=raw_text,
                    )
                    logger.info(
                        "Sentiment evaluated via LLM: %s (%s)",
                        result.sentiment,
                        result.risk_level,
                    )
                    return result
                except Exception as exc:
                    logger.warning(
                        "LLM evaluation or parsing failed: %s. "
                        "Using fallback.",
                        exc,
                    )

        # Deterministic rule-based fallback when LLM is not provided or fails
        result = self._deterministic_fallback_sentiment(target_headlines)
        self._last_result = result
        self._last_headlines_hash = headlines_hash
        return result

    async def _evaluate_with_decisions(
        self,
        headlines: list[str],
        formatted_headlines: str,
        client: OpenAIDecisionsClient,
    ) -> SentimentResult:
        """Evaluate macro headlines via OpenAI Decisions API (gpt-6-luna)."""
        input_text = f"Macro crypto news headlines:\n{formatted_headlines}"
        decision_resp = await client.create_decision(
            input_data=input_text,
            questions=SENTIMENT_DECISION_QUESTIONS,
        )

        sent_ans = decision_resp.answers.get("macro_sentiment")
        risk_ans = decision_resp.answers.get("risk_level")
        score_ans = decision_resp.answers.get("sentiment_score")

        if (
            not sent_ans
            or not risk_ans
            or not score_ans
            or sent_ans.get("type") != "choice"
            or risk_ans.get("type") != "choice"
            or score_ans.get("type") != "score"
        ):
            raise ValueError(
                "Decisions API returned missing or refused sentiment answers"
            )

        sentiment = SentimentClassification(str(sent_ans["choice"]))
        risk_level = RiskLevel(str(risk_ans["choice"]))
        score = normalize_rubric_score(score_ans["score"], num_levels=5)

        sent_conf_raw = Decimal(
            str(
                sent_ans.get("confidence")
                if sent_ans.get("confidence") is not None
                else 0
            )
        )
        risk_conf_raw = Decimal(
            str(
                risk_ans.get("confidence")
                if risk_ans.get("confidence") is not None
                else 0
            )
        )
        combined_conf = max(
            Decimal("0.00"),
            min(Decimal("1.00"), min(sent_conf_raw, risk_conf_raw)),
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        sent_conf = (sent_conf_raw * Decimal("100")).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
        risk_conf = (risk_conf_raw * Decimal("100")).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
        reasoning = (
            f"Decisions ({decision_resp.model}): {sentiment.value} "
            f"({sent_conf}% conf), {risk_level.value} risk "
            f"({risk_conf}% conf), score {score} across "
            f"{len(headlines)} headlines"
        )

        self._record_decisions_usage(
            decision_resp=decision_resp,
            prompt_text=input_text,
            response_text=json.dumps(decision_resp.raw_answers),
        )
        return SentimentResult(
            sentiment=sentiment,
            risk_level=risk_level,
            score=score,
            reasoning=reasoning,
            confidence=combined_conf,
        )

    def _record_decisions_usage(
        self,
        decision_resp: DecisionResponse,
        prompt_text: str,
        response_text: str,
    ) -> None:
        """Persist token usage metrics from an OpenAI Decisions response."""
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
            record = TokenUsageRecord(
                timestamp=datetime.now(UTC).isoformat(),
                caller="macro_sentiment",
                model=decision_resp.model,
                prompt_tokens=usage.input_tokens,
                completion_tokens=usage.output_tokens,
                total_tokens=usage.total_tokens,
                cost_usd=cost,
                prompt_preview=(
                    prompt_text[:250] + "..."
                    if len(prompt_text) > 250
                    else prompt_text
                ),
                response_preview=(
                    response_text[:250] + "..."
                    if len(response_text) > 250
                    else response_text
                ),
            )
            self.storage.record_token_usage(record)
        except Exception as exc:
            logger.warning(
                "Failed to record Decisions sentiment token usage: %s", exc
            )

    def _record_llm_usage(
        self,
        response: Any,
        prompt_text: str,
        response_text: str,
    ) -> None:
        """Extract and persist token usage metrics from LLM response."""
        if self.storage is None:
            return
        try:
            usage = getattr(response, "usage_metadata", None) or {}
            p_toks = usage.get("input_tokens")
            c_toks = usage.get("output_tokens")
            t_toks = usage.get("total_tokens")

            if p_toks is None:
                resp_meta = getattr(response, "response_metadata", {}) or {}
                token_usage = resp_meta.get("token_usage", {})
                p_toks = token_usage.get("prompt_tokens", 0)
                c_toks = token_usage.get("completion_tokens", 0)
                t_toks = token_usage.get("total_tokens", 0)

            p_toks = p_toks or 0
            c_toks = c_toks or 0
            t_toks = t_toks or (p_toks + c_toks)

            model_name = getattr(self.llm, "model_name", None)
            if not model_name:
                resp_meta = getattr(response, "response_metadata", {}) or {}
                model_name = resp_meta.get("model_name", "gpt-4o-mini")

            cost = calculate_token_cost(
                model=str(model_name),
                prompt_tokens=p_toks,
                completion_tokens=c_toks,
            )
            record = TokenUsageRecord(
                timestamp=datetime.now(UTC).isoformat(),
                caller="macro_sentiment",
                model=str(model_name),
                prompt_tokens=p_toks,
                completion_tokens=c_toks,
                total_tokens=t_toks,
                cost_usd=cost,
                prompt_preview=(
                    prompt_text[:250] + "..."
                    if len(prompt_text) > 250
                    else prompt_text
                ),
                response_preview=(
                    response_text[:250] + "..."
                    if len(response_text) > 250
                    else response_text
                ),
            )
            self.storage.record_token_usage(record)
        except Exception as exc:
            logger.warning("Failed to record sentiment token usage: %s", exc)

    def _deterministic_fallback_sentiment(
        self, headlines: list[str]
    ) -> SentimentResult:
        """Deterministic keyword-based analysis as robust safe fallback."""
        joined = " ".join(headlines).lower()

        bullish_words = {"surge", "bull", "rally", "growth", "high", "gain"}
        bearish_words = {
            "crash",
            "bear",
            "drop",
            "ban",
            "hack",
            "dump",
            "fall",
        }

        bull_count = sum(1 for w in bullish_words if w in joined)
        bear_count = sum(1 for w in bearish_words if w in joined)

        if bull_count > bear_count:
            sentiment = SentimentClassification.BULLISH
            risk_level = RiskLevel.LOW
            score = Decimal("0.50")
            reasoning = "Rule-based analysis detected positive momentum"
        elif bear_count > bull_count:
            sentiment = SentimentClassification.BEARISH
            risk_level = RiskLevel.HIGH
            score = Decimal("-0.50")
            reasoning = "Rule-based analysis detected downside pressure"
        else:
            sentiment = SentimentClassification.NEUTRAL
            risk_level = RiskLevel.MEDIUM
            score = Decimal("0.00")
            reasoning = "Market sentiment balanced with neutral signals"

        return SentimentResult(
            sentiment=sentiment,
            risk_level=risk_level,
            score=score,
            reasoning=reasoning,
        )
