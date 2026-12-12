"""Generation-run row construction (single factory for gateway inserts)."""

import uuid
from decimal import Decimal

from tollms.models.message_history import GenerationRun


def make_generation_run(
    *,
    message_id: uuid.UUID,
    user_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
    provider_id: uuid.UUID | None,
    model_id: uuid.UUID | None,
    content: str,
    status: str,
    is_active: bool,
    generation_number: int = 1,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
    total_cost: Decimal | None = None,
    latency_ms: float | None = None,
) -> GenerationRun:
    """Construct a generation_runs row; caller does db.add and owns commit/flush"""
    return GenerationRun(
        message_id=message_id,
        user_id=user_id,
        api_key_id=api_key_id,
        generation_number=generation_number,
        provider_id=provider_id,
        model_id=model_id,
        content=content,
        status=status,
        is_active=is_active,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        total_cost=total_cost,
        latency_ms=latency_ms,
    )
