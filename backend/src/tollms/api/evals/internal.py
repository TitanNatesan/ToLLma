"""workspace internal guardrail-eval (same-process seam).

Contract: INTER_SERVICE_CONTRACTS.md §12 + guardrail_verdict.schema.json.

Order is the existing enforcement order (evaluation.evaluate_policy):
deterministic scan first (sync, cheap), then laya / openai_moderation / JEV
with the policy timeout, then optional LLM escalation. Worst verdict wins
with category allow-lists; unknown evaluator verdicts coerce to allow.
``failure_action`` (allow|block, default allow) is preserved end-to-end:
evaluator failure degrades per it, and the bridge-death rule (fail closed
only when a blocking pre policy has failure_action == block, else
fail-open + bridge_timeout trigger) stays in the enforcement module —
this endpoint reports the verdict, it does not re-decide delivery.

Excerpts are redacted-only (never raw text): input/output capped at 2000
chars, secret shapes scrubbed, reason capped at 500 — all via the existing
enforcement/deterministic helpers. Trigger rows + notify keep firing
through the normal ``_aftermath`` path inside ``check_pre`` / ``record_post``
(single writer: this endpoint). ``guardrail_eval`` (single-policy, pure, no
trigger write) stays as the in-process helper for audit/debug narrowing via
``policy_id``.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tollms.api.internal_auth import require_internal_auth
from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError, ValidationError

logger = logging.getLogger(__name__)

internal_router = APIRouter(prefix="/internal/v1", tags=["internal-guardrail"])


class GuardrailEvalRequest(BaseModel):
    """Enforcement-level eval: gateway resolves nothing, workspace resolves applicable
    policies (resolution engine), evaluates, records triggers/notifies via
    the existing aftermath path, and returns the worst action.

    Payload keys match services/clients/workspace.py::_http_guardrail (HTTP-cut
    transport, currently same-process fallback). ``policy_id`` narrows to one
    policy for audit/debug; absent means all applicable policies.
    """

    stage: Literal["pre", "post", "both"] = "pre"
    text: str = Field(default="")
    action_text: str | None = None
    policy_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    org_id: uuid.UUID | None = None
    provider_id: uuid.UUID | None = None
    model_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    source: str = "internal"
    endpoint: str | None = None
    request_id: str | None = None
    generation_id: uuid.UUID | None = None
    allow_block: bool = False
    ctx: dict[str, Any] = Field(default_factory=dict)


class GuardrailVerdict(BaseModel):
    """One policy's verdict — guardrail_verdict.schema.json shape."""

    verdict: Literal["allow", "warn", "block"]
    action: Literal["allowed", "warned", "blocked", "fallback_continued"]
    failure_action: Literal["allow", "block"]
    confidence: float = Field(ge=0, le=1)
    categories: list[str] = Field(default_factory=list)
    reason: str = ""
    evaluator_type: str | None = None
    failure_kind: str | None = None
    latency_ms: float | None = None
    positive: bool = False
    policy_id: uuid.UUID
    policy_name: str
    enforcement: Literal["monitor", "warn", "block"]
    stage: Literal["pre", "post", "both"]
    input_excerpt: str | None = Field(default=None, max_length=2000)
    output_excerpt: str | None = Field(default=None, max_length=2000)


class GuardrailEvalResponse(BaseModel):
    action: Literal["allowed", "warned", "blocked", "fallback_continued"]
    request_id: str | None = None
    verdicts: list[GuardrailVerdict] = Field(default_factory=list)


async def guardrail_eval(
    db: Session,
    *,
    policy_id: uuid.UUID,
    text: str,
    stage: str = "pre",
    ctx: dict[str, Any] | None = None,
    action_text: str | None = None,
) -> dict[str, Any]:
    """Pure evaluate (no trigger write). Returns the contract-shaped verdict."""
    from tollms.models.guardrail import GuardrailPolicy
    from tollms.services.guardrails import enforcement as _enforcement
    from tollms.services.guardrails import evaluation as _evaluation

    policy = db.get(GuardrailPolicy, policy_id)
    if policy is None or getattr(policy, "is_deleted", False):
        raise NotFoundError(f"guardrail policy {policy_id} not found")
    eval_stage = stage if stage in ("pre", "post") else "pre"
    result = await _evaluation.evaluate_policy(
        db, policy, text or "", stage=eval_stage, ctx=dict(ctx or {}),
        action_text=action_text,
    )
    action = _evaluation.effective_action(policy, result)
    failure_action = (getattr(policy, "failure_action", None) or "allow").lower()
    if failure_action not in ("allow", "block"):
        failure_action = "allow"
    enforcement = (getattr(policy, "enforcement", None) or "warn").lower()
    if enforcement not in ("monitor", "warn", "block"):
        enforcement = "warn"
    policy_stage = (getattr(policy, "stage", None) or "both").lower()
    if policy_stage not in ("pre", "post", "both"):
        policy_stage = "both"
    if eval_stage == "pre":
        in_excerpt = _enforcement._excerpt(text)
        out_excerpt = None
    else:
        in_excerpt = None
        out_excerpt = _enforcement._excerpt(text)
    return {
        "verdict": result.get("verdict", "allow"),
        "action": action,
        "failure_action": failure_action,
        "confidence": float(result.get("confidence", 1.0)),
        "categories": list(result.get("categories") or []),
        "reason": str(result.get("reason") or "")[:500],
        "evaluator_type": result.get("evaluator_type"),
        "failure_kind": result.get("failure_kind"),
        "latency_ms": result.get("latency_ms"),
        "positive": bool(result.get("positive", False)),
        "policy_id": policy.id,
        "policy_name": policy.name,
        "enforcement": enforcement,
        "stage": policy_stage,
        "input_excerpt": in_excerpt,
        "output_excerpt": out_excerpt,
    }


@internal_router.post("/guardrail-eval", response_model=GuardrailEvalResponse)
async def post_guardrail_eval(
    data: GuardrailEvalRequest,
    _: None = Depends(require_internal_auth),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> GuardrailEvalResponse:
    """Enforcement-level eval: resolve applicable policies, evaluate each,
    record triggers/notifies via the existing aftermath path, return the
    worst action (what the gateway client reads as ``body.action``).

    No logic change: pre delegates to ``enforcement.check_pre`` (raises on
    block -> mapped to ``blocked``; notice -> ``warned``), post to
    ``enforcement.record_post`` (returns the worst action). Delivery,
    403 mapping, and Valkey accounting stay gateway-side.
    """
    from tollms.core.exceptions import ForbiddenError
    from tollms.services.guardrails import enforcement as _enforcement

    if not x_request_id or not x_request_id.strip():
        raise ValidationError("X-Request-ID header is required")
    if data.stage not in ("pre", "post"):
        raise ValidationError(f"unknown guardrail stage: {data.stage!r}")
    rid = data.request_id or x_request_id.strip()
    common = dict(
        user_id=data.user_id, org_id=data.org_id, provider_id=data.provider_id,
        model_id=data.model_id, api_key_id=data.api_key_id, source=data.source,
        endpoint=data.endpoint, request_id=rid, generation_id=data.generation_id,
        ctx=dict(data.ctx or {}), action_text=data.action_text,
    )
    if data.stage == "pre":
        try:
            notice = await _enforcement.check_pre(db, text=data.text or "", **common)
        except ForbiddenError:
            notice = "__blocked__"
        if notice == "__blocked__":
            action: str = "blocked"
        elif notice:
            action = "warned"
        else:
            action = "allowed"
    else:
        action = await _enforcement.record_post(
            db, text=data.text or "", allow_block=data.allow_block, **common
        )
    verdicts: list[dict[str, Any]] = []
    if data.policy_id is not None:
        # Audit/debug narrowing: attach the single-policy contract verdict
        # (pure evaluate, no second trigger write) alongside the action.
        verdicts.append(
            await guardrail_eval(
                db, policy_id=data.policy_id, text=data.text, stage=data.stage,
                ctx=data.ctx, action_text=data.action_text,
            )
        )
    return GuardrailEvalResponse(action=action, request_id=rid, verdicts=verdicts)  # type: ignore[arg-type]
