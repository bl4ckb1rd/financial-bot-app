"""Async HTTP client for OpenAI Decisions API (POST /v1/decisions)."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx

# Per https://developers.openai.com/api/docs/guides/decisions,
# gpt-6-luna is the only model supported by POST /v1/decisions.
DECISIONS_MODEL = "gpt-6-luna"
MAX_DECISION_QUESTIONS = 400


@dataclass(frozen=True)
class DecisionUsage:
    """Token consumption metrics returned by the Decisions API."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        """Total tokens reported across input and output."""
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class DecisionResponse:
    """Parsed response from POST /v1/decisions."""

    model: str
    answers: dict[str, dict[str, Any]]
    raw_answers: list[dict[str, Any]]
    usage: DecisionUsage


def normalize_rubric_score(
    raw_score: float | int | Decimal,
    num_levels: int,
) -> Decimal:
    """Map a 0-indexed Decisions score [0, num_levels - 1] to [-1.00, 1.00].

    Args:
        raw_score: Probability-weighted score returned by a Decisions `score`
            question (level indices start at 0).
        num_levels: Total number of ordered rubric levels (>= 2).

    Returns:
        Decimal normalized to [-1.00, 1.00] quantized to 2 decimal places.
    """
    if num_levels < 2:
        raise ValueError("num_levels must be at least 2")

    score_dec = (
        raw_score
        if isinstance(raw_score, Decimal)
        else Decimal(str(raw_score))
    )
    max_index = Decimal(str(num_levels - 1))
    normalized = (score_dec / max_index) * Decimal("2") - Decimal("1")
    clamped = max(Decimal("-1.00"), min(Decimal("1.00"), normalized))
    return clamped.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class OpenAIDecisionsClient:
    """Lightweight async client for OpenAI's Decisions API."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._http_client = http_client

    async def create_decision(
        self,
        *,
        input_data: str | list[dict[str, Any]],
        questions: list[dict[str, Any]],
    ) -> DecisionResponse:
        """Send a decision request to POST /v1/decisions using gpt-6-luna."""
        if not questions or len(questions) > MAX_DECISION_QUESTIONS:
            raise ValueError(
                f"questions must contain 1..{MAX_DECISION_QUESTIONS} items"
            )

        payload: dict[str, Any] = {
            "model": DECISIONS_MODEL,
            "input": input_data,
            "questions": questions,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self._base_url}/decisions"

        client = self._http_client or httpx.AsyncClient(timeout=self._timeout)
        close_client = self._http_client is None
        try:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data: dict[str, Any] = resp.json()
        finally:
            if close_client:
                await client.aclose()

        raw_answers = list(data.get("answers", []))
        answers_by_name: dict[str, dict[str, Any]] = {}
        for ans in raw_answers:
            name = ans.get("name")
            if isinstance(name, str):
                answers_by_name[name] = ans

        usage_raw = data.get("usage") or {}
        input_details = usage_raw.get("input_tokens_details") or {}
        usage = DecisionUsage(
            input_tokens=int(usage_raw.get("input_tokens") or 0),
            output_tokens=int(usage_raw.get("output_tokens") or 0),
            cached_tokens=int(input_details.get("cached_tokens") or 0),
            cache_write_tokens=int(
                input_details.get("cache_write_tokens") or 0
            ),
        )

        return DecisionResponse(
            model=str(data.get("model") or DECISIONS_MODEL),
            answers=answers_by_name,
            raw_answers=raw_answers,
            usage=usage,
        )
