"""In-app policy service: key-picker + key/model gate (platform-workspace).

Ownership: platform-workspace owns session/app chat, in-app streaming,
media/attachments, and pickers; the Rust gateway owns public LLM ingress.

Split out of tollms.api.gateway.service: validate_key_for_model, chat_keys
and chat_models_for_key are verbatim moves — service.py keeps thin
same-signature delegates so existing import paths (router, messages,
prompts, tests) keep working.

All other GW-AUTHKEYS / GW-ESTIMATE / GW-GUARDRAIL-USAGE names from the
split-7 brief already live elsewhere and are NOT duplicated here.
Canonical homes: _shared (_resolve, org_attribution, _require_chat_key,
_key_expired, _eligible_models, _enforce_key_model, _chat_estimate,
_guardrail_action_text, _enforce_chat_key, _release_chat_reservation,
validated_reasoning_level, _adapter_reasoning_level, caching_for_model),
chat_service (_guardrail_post, _promptlog_capture, _reconcile_chat_usage)
and tree_service (_estimate_and_gate).
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.gateway._shared import (
    _eligible_models,
    _enforce_key_model,
    _key_expired,
    _require_chat_key,
)
from tollms.api.gateway.schemas import ChatKeyRead
from tollms.api.models.schemas import ModelRead, read_model
from tollms.models.api_key import ApiKey
from tollms.services.api_keys import keys as key_engine


def validate_key_for_model(
    db: Session, key_id: uuid.UUID | None, user_id: uuid.UUID | None, model_id: uuid.UUID
) -> ApiKey | None:
    """Key + allow-list gate for one model, validated BEFORE a mutating step
    commits (message edits that will auto-regenerate). Same gate as chat
    send: 422 when a session user omits the key, 404 oracle on bad keys,
    403 when the model sits outside the key's allow-list."""
    key = _require_chat_key(db, key_id, user_id)
    _enforce_key_model(db, key, model_id)
    return key


def chat_keys(db: Session, user_id: uuid.UUID) -> list[ChatKeyRead]:
    """Session user's key picker entries: live personal keys plus org keys
    assigned to the caller while their membership stays ACTIVE."""
    from tollms.models.organization import Membership, MembershipState, Organization

    rows = list(
        db.scalars(
            select(ApiKey)
            .where(ApiKey.user_id == user_id, ApiKey.is_deleted.is_(False))
            .order_by(ApiKey.created_at.desc())
        )
    )
    active_orgs = set(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
    )
    org_ids = {key.org_id for key in rows if key.org_id is not None}
    org_names: dict = (
        dict(
            db.execute(
                select(Organization.id, Organization.name).where(
                    Organization.id.in_(list(org_ids))
                )
            ).all()
        )
        if org_ids
        else {}
    )
    now = datetime.now(timezone.utc)
    out: list[ChatKeyRead] = []
    for key in rows:
        if key.org_id is not None and key.org_id not in active_orgs:
            continue
        if not key.enabled:
            continue
        if _key_expired(key, now):
            continue
        tombstoned = key_engine.is_tombstoned(key.key_hash)
        if tombstoned is None or tombstoned:  # fail-closed: None = indeterminate read -> deny
            continue
        out.append(
            ChatKeyRead(
                id=key.id,
                name=key.name,
                scope="organization" if key.org_id is not None else "personal",
                org_id=key.org_id,
                org_name=org_names.get(key.org_id),
                enabled=key.enabled,
                model_count=len(_eligible_models(db, key, user_id)),
            )
        )
    return out


def chat_models_for_key(
    db: Session, key_id: uuid.UUID, user_id: uuid.UUID
) -> list[ModelRead]:
    """Eligible models for one key (same resolver as the gateway).

    Full ModelRead rows (not minimal ids): the composer renders
    capabilities/pricing from these directly, so org models never depend
    on the personal-only registry listing.
    """
    key = _require_chat_key(db, key_id, user_id)
    assert key is not None  # session users never take the legacy path
    return [read_model(m) for m in _eligible_models(db, key, user_id)]
