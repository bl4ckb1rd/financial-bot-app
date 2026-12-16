"""Domain models and pricing logic for LLM token usage and cost tracking."""

from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, Field

# Pricing per 1,000,000 tokens (USD)
# (Input price / 1M, Output price / 1M)
MODEL_PRICING_PER_1M: dict[str, tuple[Decimal, Decimal]] = {
    # OpenAI Decisions API (output tokens are not charged)
    "gpt-6-luna": (Decimal("0.100"), Decimal("0.000")),
    # GPT-4o-mini
    "gpt-4o-mini": (Decimal("0.150"), Decimal("0.600")),
    "gpt-4o-mini-2024-07-18": (Decimal("0.150"), Decimal("0.600")),
    # GPT-4o
    "gpt-4o": (Decimal("2.500"), Decimal("10.000")),
    "gpt-4o-2024-08-06": (Decimal("2.500"), Decimal("10.000")),
    "gpt-4o-2024-05-13": (Decimal("5.000"), Decimal("15.000")),
    # GPT-3.5-Turbo
    "gpt-3.5-turbo": (Decimal("0.500"), Decimal("1.500")),
    "gpt-3.5-turbo-0125": (Decimal("0.500"), Decimal("1.500")),
}

# Cached input token pricing per 1,000,000 tokens (USD)
CACHED_INPUT_PRICING_PER_1M: dict[str, Decimal] = {
    "gpt-6-luna": Decimal("0.010"),
}

# Fallback pricing if model name is unrecognized (gpt-4o-mini tier)
DEFAULT_PRICING_PER_1M = (Decimal("0.150"), Decimal("0.600"))
ONE_MILLION = Decimal("1000000")
COST_PRECISION = Decimal("0.000001")


def calculate_token_cost(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
) -> Decimal:
    """Calculate total financial cost in USD for token consumption.

    Args:
        model: Name of the LLM model.
        prompt_tokens: Count of prompt / input tokens (includes cached).
        completion_tokens: Count of completion / output tokens.
        cached_tokens: Subset of prompt_tokens served from prompt cache.

    Returns:
        Decimal cost in USD rounded to 6 decimal places.
    """
    model_key = model.lower().strip()
    # Match exact or prefix (e.g. gpt-4o-mini-xxx)
    matched_pricing = DEFAULT_PRICING_PER_1M
    matched_cached_price: Decimal | None = None
    for known_model, pricing in MODEL_PRICING_PER_1M.items():
        if model_key == known_model or model_key.startswith(known_model):
            matched_pricing = pricing
            matched_cached_price = CACHED_INPUT_PRICING_PER_1M.get(known_model)
            break

    input_price_per_1m, output_price_per_1m = matched_pricing

    effective_cached = max(0, min(cached_tokens, prompt_tokens))
    uncached_prompt = prompt_tokens - effective_cached
    cached_rate = (
        matched_cached_price
        if matched_cached_price is not None
        else input_price_per_1m
    )

    prompt_cost = (
        Decimal(str(uncached_prompt)) * input_price_per_1m
        + Decimal(str(effective_cached)) * cached_rate
    ) / ONE_MILLION
    completion_cost = (
        Decimal(str(completion_tokens)) * output_price_per_1m
    ) / ONE_MILLION
    total_cost = prompt_cost + completion_cost
    return total_cost.quantize(COST_PRECISION, rounding=ROUND_HALF_UP)


class TokenUsageRecord(BaseModel):
    """Single LLM interaction token and cost log."""

    id: int | None = None
    timestamp: str = Field(
        ..., description="ISO 8601 UTC timestamp of execution"
    )
    caller: str = Field(
        ...,
        description="Service purpose e.g. macro_sentiment or evaluation",
    )
    model: str = Field(..., description="LLM model identifier")
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: Decimal = Field(
        default=Decimal("0.000000"),
        description="Calculated cost in USD",
    )
    prompt_preview: str | None = Field(
        default=None, description="Truncated input preview"
    )
    response_preview: str | None = Field(
        default=None, description="Truncated output preview"
    )


class TimeframeMetrics(BaseModel):
    """Consolidated token usage metrics for a specific time window."""

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: Decimal = Field(default=Decimal("0.000000"))
    request_count: int = Field(default=0, ge=0)


class TokenUsageSummary(BaseModel):
    """Aggregated token and cost metrics across standard time horizons."""

    today: TimeframeMetrics
    this_week: TimeframeMetrics
    this_month: TimeframeMetrics
    all_time: TimeframeMetrics


class TokenUsageGroup(BaseModel):
    """Aggregated token metrics grouped by dimension (day, caller, model)."""

    group_key: str = Field(
        ..., description="Dimension value e.g. date, caller, or model"
    )
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: Decimal = Field(default=Decimal("0.000000"))
    request_count: int = Field(default=0, ge=0)


GroupByDimension = Literal["day", "caller", "model"]
