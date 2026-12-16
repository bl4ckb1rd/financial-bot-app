"""Multi-asset evaluation service with ranking and fallback."""

import asyncio
import json
import logging
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from langchain_core.messages import SystemMessage
from langchain_core.output_parsers import PydanticOutputParser
from pydantic import BaseModel, Field, SecretStr

from financial_bot.config import Settings
from financial_bot.domain.math import compute_asset_allocations
from financial_bot.domain.models import (
    AllocationMode,
    AssetAllocation,
    CoinEvaluation,
    CoinRankingResult,
    SentimentClassification,
)
from financial_bot.domain.tokens import TokenUsageRecord, calculate_token_cost
from financial_bot.services.decisions_client import (
    DecisionResponse,
    OpenAIDecisionsClient,
    normalize_rubric_score,
)
from financial_bot.services.exchange import ExchangeService
from financial_bot.services.sentiment import SentimentService

logger = logging.getLogger(__name__)


class LLMCoinScore(BaseModel):
    """Schema for individual coin evaluation from LLM."""

    symbol: str
    sentiment: SentimentClassification
    score: float = Field(ge=-1.0, le=1.0)
    reasoning: str


class LLMRankingOutput(BaseModel):
    """Structured ranking response schema."""

    rankings: list[LLMCoinScore]


class AssetEvaluatorService:
    """Evaluates candidate crypto assets using market metrics, RSS, and LLM."""

    def __init__(
        self,
        settings: Settings,
        exchange: ExchangeService,
        sentiment_service: SentimentService,
        llm: Any | None = None,
        storage: Any | None = None,
        decisions_client: OpenAIDecisionsClient | None = None,
    ) -> None:
        self.settings = settings
        self.exchange = exchange
        self.sentiment_service = sentiment_service
        self._llm = llm
        self.storage = storage
        self._decisions_client = decisions_client

    def _get_llm(self) -> Any:
        if self._llm is None and self.settings.OPENAI_API_KEY:
            try:
                from langchain_openai import ChatOpenAI

                self._llm = ChatOpenAI(
                    model=self.settings.LLM_MODEL,
                    temperature=0.0,
                    api_key=SecretStr(self.settings.OPENAI_API_KEY),
                )

            except Exception as exc:
                logger.warning("Could not initialize ChatOpenAI: %s", exc)
                self._llm = None
        return self._llm

    def _get_decisions_client(self) -> OpenAIDecisionsClient | None:
        """Lazily initialize OpenAI Decisions client (gpt-6-luna only)."""
        if self._decisions_client is None and self.settings.OPENAI_API_KEY:
            self._decisions_client = OpenAIDecisionsClient(
                api_key=self.settings.OPENAI_API_KEY,
                base_url=self.settings.DECISIONS_API_BASE_URL,
            )
        return self._decisions_client

    async def evaluate_assets(
        self,
        symbols: list[str] | None = None,
        mode: AllocationMode = AllocationMode.HYBRID,
        manual_allocations: list[AssetAllocation] | None = None,
        total_equity: Decimal = Decimal("100.00"),
        max_active_coins: int | None = None,
        min_coin_allocation: Decimal | None = None,
    ) -> CoinRankingResult:
        """Evaluate candidate coins and produce ranked allocation result."""
        target_symbols = symbols or self.settings.SUPPORTED_SYMBOLS

        async def _fetch_stats(
            sym: str,
        ) -> tuple[str, dict[str, Decimal]]:
            stats = await self.exchange.fetch_market_stats(sym)
            return sym, stats

        stats_tasks = [_fetch_stats(s) for s in target_symbols]
        stats_results = await asyncio.gather(*stats_tasks)
        market_stats = dict(stats_results)

        macro_sentiment = await self.sentiment_service.get_latest_sentiment()
        headlines = await self.sentiment_service.fetch_headlines()

        evaluations: list[CoinEvaluation] = []

        if self.settings.LLM_PROVIDER == "decisions":
            decisions_client = self._get_decisions_client()
            if decisions_client is not None:
                try:
                    evaluations = await self._evaluate_with_decisions(
                        target_symbols,
                        market_stats,
                        headlines[:15],
                        decisions_client,
                    )
                except Exception as exc:
                    logger.warning(
                        "Decisions API asset evaluation failed (%s), "
                        "using rule-based",
                        exc,
                    )
                    evaluations = self._evaluate_deterministic(
                        target_symbols, market_stats, macro_sentiment.score
                    )
            else:
                evaluations = self._evaluate_deterministic(
                    target_symbols, market_stats, macro_sentiment.score
                )
        else:
            llm_client = self._get_llm()
            if llm_client is not None:
                try:
                    evaluations = await self._evaluate_with_llm(
                        target_symbols,
                        market_stats,
                        headlines[:15],
                        llm_client,
                    )
                except Exception as exc:
                    logger.warning(
                        "LLM asset evaluation failed (%s), using rule-based",
                        exc,
                    )
                    evaluations = self._evaluate_deterministic(
                        target_symbols, market_stats, macro_sentiment.score
                    )
            else:
                evaluations = self._evaluate_deterministic(
                    target_symbols, market_stats, macro_sentiment.score
                )

        # Sort descending by score
        evaluations.sort(key=lambda e: e.score, reverse=True)

        # Compute recommended allocations
        ranked_symbols = [e.symbol for e in evaluations]
        manual_amounts: dict[str, Decimal] = {}
        manual_percentages: dict[str, Decimal] = {}

        if manual_allocations:
            for ma in manual_allocations:
                if ma.manual_amount is not None:
                    manual_amounts[ma.symbol] = ma.manual_amount
                if ma.manual_percentage is not None:
                    manual_percentages[ma.symbol] = ma.manual_percentage

        min_alloc = (
            min_coin_allocation
            if min_coin_allocation is not None
            else self.settings.MIN_COIN_ALLOCATION_USD
        )
        max_coins = (
            max_active_coins
            if max_active_coins is not None
            else self.settings.MAX_ACTIVE_COINS
        )

        alloc_dict = compute_asset_allocations(
            total_equity=total_equity,
            symbols=target_symbols,
            manual_amounts=manual_amounts,
            manual_percentages=manual_percentages,
            ranked_candidates=ranked_symbols,
            min_allocation_usd=min_alloc,
            max_active_coins=max_coins,
            mode=mode.value,
        )

        active_allocs: list[AssetAllocation] = []
        for sym in target_symbols:
            assigned = alloc_dict.get(sym, Decimal("0.00"))
            m_amt = manual_amounts.get(sym)
            m_pct = manual_percentages.get(sym)
            is_man = (m_amt is not None and m_amt > 0) or (
                m_pct is not None and m_pct > 0
            )
            active_allocs.append(
                AssetAllocation(
                    symbol=sym,
                    allocated_usd=assigned,
                    manual_amount=m_amt,
                    manual_percentage=m_pct,
                    is_manual=is_man,
                    is_active=assigned > Decimal("0.00"),
                )
            )

        return CoinRankingResult(
            timestamp=datetime.now(UTC).isoformat(),
            mode=mode,
            rankings=evaluations,
            active_allocations=active_allocs,
        )

    def _evaluate_deterministic(
        self,
        symbols: list[str],
        market_stats: dict[str, dict[str, Decimal]],
        macro_score: Decimal,
    ) -> list[CoinEvaluation]:
        """Deterministic algorithmic scoring based on momentum & volatility."""
        evals: list[CoinEvaluation] = []
        for sym in symbols:
            stats = market_stats.get(sym, {})
            price = stats.get("last_price", Decimal("100.00"))
            vol_usd = stats.get("volume_24h_usd", Decimal("100000.00"))
            chg_pct = stats.get("price_change_24h_pct", Decimal("0.00"))
            volat = stats.get("volatility_24h_pct", Decimal("3.00"))

            # Momentum component: clamp between -0.4 and 0.4
            momentum_component = (chg_pct / Decimal("25.0")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            momentum_component = max(
                Decimal("-0.40"), min(Decimal("0.40"), momentum_component)
            )

            # Volatility: grid trading favors moderate volatility (2-6%)
            volat_score = Decimal("0.10")
            if Decimal("2.00") <= volat <= Decimal("7.00"):
                volat_score = Decimal("0.30")
            elif volat > Decimal("12.00"):
                volat_score = Decimal("-0.20")

            # Macro component (30% weight)
            macro_contrib = (macro_score * Decimal("0.30")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

            composite = momentum_component + volat_score + macro_contrib
            composite = max(
                Decimal("-1.00"), min(Decimal("1.00"), composite)
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

            if composite > Decimal("0.20"):
                sentiment = SentimentClassification.BULLISH
            elif composite < Decimal("-0.20"):
                sentiment = SentimentClassification.BEARISH
            else:
                sentiment = SentimentClassification.NEUTRAL

            reason = (
                f"Algorithmic score: 24h change {chg_pct}%, "
                f"volatility {volat}%, volume ${vol_usd:,.0f}"
            )

            evals.append(
                CoinEvaluation(
                    symbol=sym,
                    score=composite,
                    sentiment=sentiment,
                    volatility_24h_pct=volat,
                    volume_24h_usd=vol_usd,
                    price_change_24h_pct=chg_pct,
                    last_price=price,
                    recommended_allocation_pct=Decimal("0.00"),
                    reasoning=reason,
                )
            )
        return evals

    async def _evaluate_with_llm(
        self,
        symbols: list[str],
        market_stats: dict[str, dict[str, Decimal]],
        headlines: list[str],
        llm: Any,
    ) -> list[CoinEvaluation]:
        """Evaluate and rank candidates using LangChain LLM."""
        parser = PydanticOutputParser(pydantic_object=LLMRankingOutput)
        stats_summary = {
            sym: {k: str(v) for k, v in stats.items()}
            for sym, stats in market_stats.items()
        }

        prompt_text = (
            f"You are a Quantitative Crypto Portfolio Analyst.\n"
            f"Evaluate these spot cryptocurrency pairs: {symbols}.\n\n"
            f"Market 24h Stats:\n{json.dumps(stats_summary, indent=2)}\n\n"
            f"Recent Macro & Crypto Headlines:\n"
            f"{chr(10).join('- ' + h for h in headlines)}\n\n"
            f"Score each coin from -1.0 (strongly avoid/bearish) to 1.0 "
            f"(optimal for grid trading/bullish).\n"
            f"Format requirements:\n{parser.get_format_instructions()}"
        )

        response = await llm.ainvoke([SystemMessage(content=prompt_text)])
        parsed: LLMRankingOutput = parser.parse(response.content)
        self._record_llm_usage(
            response=response,
            prompt_text=prompt_text,
            response_text=(
                response.content
                if hasattr(response, "content")
                else str(response)
            ),
        )

        evals: list[CoinEvaluation] = []
        score_map = {item.symbol: item for item in parsed.rankings}

        for sym in symbols:
            stats = market_stats.get(sym, {})
            price = stats.get("last_price", Decimal("100.00"))
            vol_usd = stats.get("volume_24h_usd", Decimal("100000.00"))
            chg_pct = stats.get("price_change_24h_pct", Decimal("0.00"))
            volat = stats.get("volatility_24h_pct", Decimal("3.00"))

            if sym in score_map:
                item = score_map[sym]
                score_dec = Decimal(str(item.score)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                sentiment = item.sentiment
                reason = item.reasoning
            else:
                score_dec = Decimal("0.00")
                sentiment = SentimentClassification.NEUTRAL
                reason = "Default neutral evaluation"

            evals.append(
                CoinEvaluation(
                    symbol=sym,
                    score=score_dec,
                    sentiment=sentiment,
                    volatility_24h_pct=volat,
                    volume_24h_usd=vol_usd,
                    price_change_24h_pct=chg_pct,
                    last_price=price,
                    recommended_allocation_pct=Decimal("0.00"),
                    reasoning=reason,
                )
            )

        return evals

    async def _evaluate_with_decisions(
        self,
        symbols: list[str],
        market_stats: dict[str, dict[str, Decimal]],
        headlines: list[str],
        client: OpenAIDecisionsClient,
    ) -> list[CoinEvaluation]:
        """Evaluate and rank candidates using OpenAI Decisions (gpt-6-luna)."""
        stats_summary = {
            sym: {k: str(v) for k, v in stats.items()}
            for sym, stats in market_stats.items()
        }
        evidence = {
            "symbols": symbols,
            "market_stats_24h": stats_summary,
            "headlines": headlines,
        }
        input_data: list[dict[str, Any]] = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": (
                            "Evaluate spot cryptocurrency pairs for spot "
                            "grid trading suitability using the 24h market "
                            "stats and recent macro crypto headlines."
                        ),
                    },
                    {
                        "type": "input_json",
                        "data": evidence,
                    },
                ],
            }
        ]

        questions: list[dict[str, Any]] = []
        for sym in symbols:
            questions.append(
                {
                    "type": "score",
                    "name": f"score__{sym}",
                    "instructions": (
                        f"Rate {sym} for spot grid trading suitability "
                        f"based on its 24h stats and macro headlines."
                    ),
                    "levels": [
                        {
                            "label": "Strongly Avoid",
                            "description": (
                                "Severe bearish risk, crash momentum, or "
                                "poor liquidity."
                            ),
                        },
                        {
                            "label": "Unfavorable",
                            "description": (
                                "Weak momentum or elevated downside risk."
                            ),
                        },
                        {
                            "label": "Neutral",
                            "description": (
                                "Average conditions without clear edge."
                            ),
                        },
                        {
                            "label": "Favorable",
                            "description": (
                                "Healthy liquidity, moderate volatility, "
                                "and constructive momentum."
                            ),
                        },
                        {
                            "label": "Optimal",
                            "description": (
                                "Ideal grid volatility, strong liquidity, "
                                "and bullish tailwinds."
                            ),
                        },
                    ],
                }
            )
            questions.append(
                {
                    "type": "choice",
                    "name": f"sentiment__{sym}",
                    "instructions": (
                        f"Classify the short-term spot market sentiment "
                        f"for {sym}."
                    ),
                    "choices": [
                        {
                            "value": "BULLISH",
                            "description": "Positive momentum or catalysts.",
                        },
                        {
                            "value": "NEUTRAL",
                            "description": "Sideways or balanced signals.",
                        },
                        {
                            "value": "BEARISH",
                            "description": "Downside pressure or risk.",
                        },
                    ],
                }
            )

        decision_resp = await client.create_decision(
            input_data=input_data,
            questions=questions,
        )

        evals: list[CoinEvaluation] = []
        valid_count = 0
        for sym in symbols:
            stats = market_stats.get(sym, {})
            price = stats.get("last_price", Decimal("100.00"))
            vol_usd = stats.get("volume_24h_usd", Decimal("100000.00"))
            chg_pct = stats.get("price_change_24h_pct", Decimal("0.00"))
            volat = stats.get("volatility_24h_pct", Decimal("3.00"))

            score_ans = decision_resp.answers.get(f"score__{sym}")
            sent_ans = decision_resp.answers.get(f"sentiment__{sym}")

            if (
                score_ans
                and sent_ans
                and score_ans.get("type") == "score"
                and sent_ans.get("type") == "choice"
            ):
                valid_count += 1
                score_dec = normalize_rubric_score(
                    score_ans["score"], num_levels=5
                )
                sentiment = SentimentClassification(str(sent_ans["choice"]))
                conf_pct = (
                    Decimal(str(sent_ans.get("confidence", 0)))
                    * Decimal("100")
                ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
                reason = (
                    f"Decisions ({decision_resp.model}): {sentiment.value} "
                    f"({conf_pct}% conf), score {score_dec} | "
                    f"24h: {chg_pct}%, vol {volat}%"
                )
            else:
                score_dec = Decimal("0.00")
                sentiment = SentimentClassification.NEUTRAL
                reason = "Default neutral evaluation (Decisions unavailable)"

            evals.append(
                CoinEvaluation(
                    symbol=sym,
                    score=score_dec,
                    sentiment=sentiment,
                    volatility_24h_pct=volat,
                    volume_24h_usd=vol_usd,
                    price_change_24h_pct=chg_pct,
                    last_price=price,
                    recommended_allocation_pct=Decimal("0.00"),
                    reasoning=reason,
                )
            )

        if valid_count == 0:
            raise ValueError(
                "Decisions API returned no valid asset evaluations"
            )

        self._record_decisions_usage(
            decision_resp=decision_resp,
            prompt_text=json.dumps(evidence),
            response_text=json.dumps(decision_resp.raw_answers),
        )
        return evals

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
                caller="market_intelligence",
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
                "Failed to record Decisions evaluator token usage: %s", exc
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

            model_name = getattr(self._llm, "model_name", None)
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
                caller="market_intelligence",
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
            logger.warning("Failed to record evaluator token usage: %s", exc)
