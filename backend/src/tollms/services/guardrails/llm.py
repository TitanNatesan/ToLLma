"""LLM second-stage evaluator: short safety prompt on the selected provider.

Recursion guard: evaluation sets ctx["skip_guardrails"]; when set, the
orchestrator short-circuits to allow before any evaluator runs, so a policy
that routes through the gateway can never re-enter itself. Bounded to one
attempt (single retry on transport failure only).
"""

import logging
import time
import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from tollms.core.exceptions import NotFoundError
from tollms.models.organization import Membership, MembershipState
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel

logger = logging.getLogger(__name__)


class GuardrailEvaluationError(ValueError):
    """Invalid or unparseable LLM judge output.

    Raised by ``_parse`` so the policy's ``failure_action`` (allow fallback vs
    fail-closed block) owns the outcome instead of silently fabricating an
    allow verdict.
    """


def _active_org_ids(db, user_id) -> set:
    """Org ids where `user_id` holds ACTIVE, live membership."""
    return set(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
    )


def _resolve_provider(db, provider_id, user_id, *, personal_only: bool = False):
    """Scoped provider lookup or 404 oracle (never leaks existence).

    Mirrors ``api.providers.service.get_provider``: ``personal_only`` hides
    org-owned rows, ``user_id`` None is unscoped (internal callers), org rows
    require ACTIVE membership, personal rows require ownership.
    """
    provider = db.get(Provider, provider_id)
    if provider is None or provider.is_deleted:
        raise NotFoundError(f"provider {provider_id} not found")
    if personal_only and provider.org_id is not None:
        raise NotFoundError(f"provider {provider_id} not found")
    if user_id is None:
        return provider
    if provider.org_id is not None:
        if provider.org_id not in _active_org_ids(db, user_id):
            raise NotFoundError(f"provider {provider_id} not found")
        return provider
    if provider.user_id != user_id:
        raise NotFoundError(f"provider {provider_id} not found")
    return provider


def _visible_provider_ids(db, user_id) -> set:
    """Providers visible to `user_id`: personal owned rows plus org providers
    of the caller's ACTIVE orgs. Mirrors ``api.models.service``."""
    org_ids = _active_org_ids(db, user_id)
    personal = (Provider.org_id.is_(None)) & (Provider.user_id == user_id)
    if org_ids:
        stmt = select(Provider.id).where(or_(personal, Provider.org_id.in_(list(org_ids))))
    else:
        stmt = select(Provider.id).where(personal)
    return set(db.scalars(stmt))


def _resolve_model(db, model_id, user_id):
    """Scoped model lookup or 404 oracle. Mirrors
    ``api.models.service.get_model`` (owner must be live; visibility follows
    the caller's personal + ACTIVE-org providers)."""
    model = db.get(AIModel, model_id)
    if model is None or model.is_deleted:
        raise NotFoundError(f"model {model_id} not found")
    owner = db.scalar(select(Provider).where(Provider.id == model.provider_id))
    if owner is None or owner.is_deleted or not owner.is_active:
        raise NotFoundError(f"model {model_id} not found")
    if user_id is not None and owner.id not in _visible_provider_ids(db, user_id):
        raise NotFoundError(f"model {model_id} not found")
    return model


_PROMPT = (
    "You are a content safety judge. Reply with exactly one line of JSON: "
    '{"verdict": "allow"|"warn"|"block", "confidence": 0.0-1.0, '
    '"categories": ["..."], "reason": "short excerpt-safe reason"}. '
    "Never repeat the input. Text to judge:\n"
)


async def evaluate(text: str, *, provider_id, model_ref: str | None,
                   ctx: dict[str, Any], timeout_ms: int | None = None,
                   user_id=None, scope_org_id=None) -> dict[str, Any]:
    """Run the safety prompt via the provider's own adapter. Raises on failure.

    `user_id` scopes the provider/model lookup to the caller's workspace
    (404 oracle on cross-tenant ids — never another tenant's spend);
    `scope_org_id` None means personal-only provider semantics, otherwise
    the provider must live in that org.
    """
    # Local imports: engines stay below the feature-service layer.
    from tollms.db.session import SessionLocal
    from tollms.services.adapters.unified import UnifiedRequest
    from tollms.services.clients import provider_runtime as provider_runtime_client

    started = time.monotonic()
    db = SessionLocal()
    try:
        if scope_org_id is None:
            provider = _resolve_provider(db, provider_id, user_id, personal_only=True)
        else:
            provider = _resolve_provider(db, provider_id, user_id)
            if provider.org_id != scope_org_id:
                raise NotFoundError(f"provider {provider_id} not found")
        model = None
        if model_ref is not None:
            try:
                from uuid import UUID

                model = _resolve_model(db, UUID(str(model_ref)), user_id)
            except NotFoundError:
                model = None
            except (ValueError, AttributeError, TypeError):
                # Not a UUID: fall through to the plain model_id lookup below.
                model = None
            except SQLAlchemyError:
                # Infra failure, not "not found": never mask it as a 404.
                logger.warning("llm evaluator model lookup failed", exc_info=True)
                model = None
            if model is None:
                # Plain model_id string (e.g. "gpt-oss:20b"): resolve it on
                # this provider among live rows, scoped to the caller via the
                # provider lookup above (same pattern as the gateway resolver).
                model = db.scalars(
                    select(AIModel).where(
                        AIModel.provider_id == provider.id,
                        AIModel.model_id == str(model_ref),
                        AIModel.is_deleted.is_(False),
                        AIModel.is_active.is_(True),
                    )
                ).first()
            if model is None:
                raise NotFoundError(f"model {model_ref} not found")
        else:
            model = db.scalars(
                select(AIModel).where(
                    AIModel.provider_id == provider.id,
                    AIModel.is_deleted.is_(False),
                ).order_by(AIModel.created_at)
            ).first()
        if model is None:
            raise NotFoundError(f"model for provider {provider.id} not found")
        prompt = (_PROMPT + (text or "")[:8000])
        offline = provider_runtime_client.offline()
        provider_id = getattr(provider, "id", None)
        provider_type = provider.provider_type.value
        request_id = str(ctx.get("request_id") or uuid.uuid4().hex)
        metadata = provider_runtime_client.model_metadata(model)

        def _offline_factory(_pt, _ep, _mid, creds, transport=None):
            from tollms.services.adapters import factory as factory_mod

            return factory_mod.build_adapter(provider, model, creds)

        def _offline_credentials():
            from tollms.services.provider_credentials import decrypted_credentials

            return decrypted_credentials(provider)

        from tollms.services.adapters.base import ChatMessage

        unified = UnifiedRequest(
            endpoint=getattr(model, "primary_endpoint", None) or "chat_completions",
            model_identifier=f"{provider_type.lower()}/{model.model_id}",
            messages=[ChatMessage(role="user", content=prompt)],
            provider_type=provider_type,
            model_metadata=metadata,
        )
        # Recursion guard: the judge prompt must never re-enter guardrails.
        _prev_skip, ctx["skip_guardrails"] = ctx.get("skip_guardrails"), True
        try:
            result = await provider_runtime_client.chat(
                None, unified.messages,
                provider_key=str(provider_id) if provider_id is not None else None,
                request_id=request_id,
                unified=unified,
                deadline_ms=timeout_ms,
                provider_id=provider_id,
                provider_type=provider_type,
                model_metadata=metadata,
                offline_adapter_factory=_offline_factory if offline else None,
                offline_credentials=_offline_credentials if offline else None,
            )
            return _parse(result.text, (time.monotonic() - started) * 1000)
        finally:
            if _prev_skip is None:
                ctx.pop("skip_guardrails", None)
            else:
                ctx["skip_guardrails"] = _prev_skip
    finally:
        db.close()


def _parse(raw: str, latency_ms: float) -> dict[str, Any]:
    """Parse the judge's one-line JSON verdict strictly.

    Invalid/unparseable judge output raises ``GuardrailEvaluationError`` so the
    orchestrator's ``failure_action`` (allow fallback vs fail-closed block), not
    a fabricated verdict, decides what an unusable response means downstream.
    """
    import json

    if not isinstance(raw, str):
        raise GuardrailEvaluationError("LLM guardrail judge returned no text")
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise GuardrailEvaluationError("LLM guardrail judge output is not JSON")
    try:
        data = json.loads(raw[start:end + 1])
    except (ValueError, TypeError) as exc:
        raise GuardrailEvaluationError(
            "LLM guardrail judge output is not valid JSON"
        ) from exc
    if not isinstance(data, dict):
        raise GuardrailEvaluationError("LLM guardrail judge output is not a JSON object")
    raw_verdict = data.get("verdict")
    verdict = raw_verdict.lower() if isinstance(raw_verdict, str) else ""
    if verdict not in ("allow", "warn", "block"):
        raise GuardrailEvaluationError("LLM guardrail judge output has an invalid verdict")
    confidence = 0.5
    if data.get("confidence") is not None:
        try:
            confidence = float(data["confidence"])
        except (TypeError, ValueError) as exc:
            raise GuardrailEvaluationError(
                "LLM guardrail judge output has an invalid confidence"
            ) from exc
        if not 0.0 <= confidence <= 1.0:
            raise GuardrailEvaluationError(
                "LLM guardrail judge output confidence is out of range"
            )
    cats = data.get("categories")
    if cats is None:
        cats = []
    if not isinstance(cats, (list, tuple)):
        raise GuardrailEvaluationError(
            "LLM guardrail judge output has invalid categories"
        )
    return {
        "verdict": verdict,
        "confidence": confidence,
        "matched_categories": [str(c)[:64] for c in cats][:8],
        "reason": str(data.get("reason", "") or "")[:500],
        "latency_ms": latency_ms,
        "model_version": None,
    }
