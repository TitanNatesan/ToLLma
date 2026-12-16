"""Org-scoped API keys: issuance, listing, revocation.

Canonical owner of ALL org-scoped key operations. ``api/orgs/keys/service.py``
is a thin delegating wrapper so org URLs stay unchanged.

Org keys (``api_keys.org_id`` set) are issued to ACTIVE members, budgeted
against the org cap, and revoked on membership loss. Raw keys are shown once
at issuance and never stored. Personal keys (``org_id`` NULL) live in
``api/keys/service.py`` and never appear here.
"""

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from tollms.api.keys import service as keys_service
from tollms.services.orgs.audit import audit as _audit
from tollms.services.orgs.guards import (
    clamp_limit as _clamp_limit,
    clamp_offset as _clamp_offset,
    search_like as _search_like,
)
from tollms.services.orgs.membership import (
    get_live_membership,
    list_active_org_ids,
    require_org_member,
    require_org_perm,
)
from tollms.api.orgs.schemas import OrgKeyRead
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.user import User

logger = logging.getLogger(__name__)


def active_org_ids(db: Session, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Org ids where `user_id` holds ACTIVE, live membership.

    Compat alias (re-exported via ``api.orgs.keys.service``): delegates
    to :func:`membership.list_active_org_ids`, the canonical predicate.
    """
    return list_active_org_ids(db, user_id)



def _org_key_select():
    from tollms.models.api_key import ApiKey

    return (
        select(ApiKey)
        .where(ApiKey.is_deleted.is_(False))
        .options(
            selectinload(ApiKey.policy),
            selectinload(ApiKey.ip_rules),
            selectinload(ApiKey.model_permissions),
        )
    )



def _read_org_key(
    db: Session, key, spend_usd: float = 0.0, names: tuple | None = None
) -> OrgKeyRead:
    """Org key metadata view. `names` is a precomputed
    `permission_name_maps` result for the batch case (list endpoints resolve
    one map for the whole page); single-key reads resolve it inline."""
    assignee = db.get(User, key.user_id)
    issuer = db.get(User, key.issued_by) if key.issued_by else None
    return OrgKeyRead(
        id=key.id, org_id=key.org_id, assignee_user_id=key.user_id,
        assignee_email=assignee.email if assignee else None,
        issued_by=key.issued_by, issued_by_email=issuer.email if issuer else None, name=key.name, description=key.description,
        key_prefix=key.key_prefix, masked=keys_service.masked_prefix(key.key_prefix),
        enabled=key.enabled, expires_at=key.expires_at, last_used_at=key.last_used_at,
        rotation_count=key.rotation_count,
        policy=key.policy, ip_rules=list(key.ip_rules or []),
        model_permissions=keys_service.model_permission_reads(
            db, key.model_permissions or [], names=names
        ),
        created_at=key.created_at, updated_at=key.updated_at,
        spend_usd=spend_usd,
    )



def _allocated_budget(db: Session, org_id: uuid.UUID) -> Decimal:
    """SUM(policy.max_budget_usd) over live org keys (NULL budgets count 0)."""
    from tollms.models.api_key import ApiKey, ApiKeyPolicy

    total = db.scalar(
        select(func.coalesce(func.sum(ApiKeyPolicy.max_budget_usd), 0))
        .join(ApiKey, ApiKey.id == ApiKeyPolicy.api_key_id)
        .where(
            ApiKey.org_id == org_id, ApiKey.is_deleted.is_(False),
            ApiKey.enabled.is_(True),
        )
    )
    return Decimal(str(total or 0))



def create_org_key(
    db: Session, caller_id: uuid.UUID, org_id: uuid.UUID, *, assignee_user_id: uuid.UUID,
    name: str, description: str | None, max_budget_usd: Decimal | None,
    model_permissions: list,
    expires_at: datetime | None = None,
    policy=None,
    ip_rules: list | None = None,
) -> tuple:
    """Issue an org key to an ACTIVE member. Gates (all 404-oracle except budget):

    - caller ACTIVE member + ``Keys.Create`` (strangers denied as 404);
    - assignee ACTIVE member (else 404);
    - every listed model scope visible to the granter (escalation rule);
    - org cap: allocated + new <= max_spend (else 422).
    Accepts the same full field set as personal key creation (expiration,
    limits/rate limits/spend caps, IP allow/deny rules, model restrictions
    with per-model caps); only the assignee is org-specific.
    """
    from tollms.api.keys.schemas import ApiKeyCreate, PolicyIn
    from tollms.models.api_key import ApiKey
    from tollms.services.observability.events import emit

    org, mem = require_org_member(db, org_id, caller_id)
    granter = require_org_perm(db, org, mem, caller_id, "Keys.Create")
    assignee = get_live_membership(db, org_id, assignee_user_id)
    if assignee is None:
        raise NotFoundError("member not found")
    effective_policy = policy
    if effective_policy is None and max_budget_usd is not None:
        effective_policy = PolicyIn(max_budget_usd=max_budget_usd)
    elif (
        effective_policy is not None
        and effective_policy.max_budget_usd is None
        and max_budget_usd is not None
    ):
        effective_policy = effective_policy.model_copy(update={"max_budget_usd": max_budget_usd})
    effective_budget = effective_policy.max_budget_usd if effective_policy else None
    data = ApiKeyCreate(
        name=name, description=description, expires_at=expires_at,
        policy=effective_policy,
        ip_rules=list(ip_rules or []),
        model_permissions=list(model_permissions or []),
    )
    parts = keys_service.prepare_key_parts(
        db, data, caller_id, visible_org_ids=list_active_org_ids(db, caller_id),
        key_org_id=org_id,
    )
    _ = granter  # visibility (not code-grant) gates model scope per spec
    if org.max_spend is not None:
        new_budget = effective_budget or Decimal("0")
        if _allocated_budget(db, org_id) + new_budget > Decimal(str(org.max_spend)):
            raise ValidationError(
                f"org budget cap exceeded: allocated + {new_budget} > {org.max_spend}"
            )
    api_key, raw_key = keys_service.persist_key(
        db, parts, user_id=assignee_user_id, org_id=org_id, issued_by=caller_id,
    )
    db.flush()
    stored = db.scalar(_org_key_select().where(ApiKey.id == api_key.id))
    emit("key.issued", key_id=str(api_key.id), org_id=str(org_id),
         user_id=str(assignee_user_id), issued_by=str(caller_id))
    _audit(db, org_id, caller_id, "key.issued", key_id=str(api_key.id),
           user_id=str(assignee_user_id))
    db.commit()
    logger.info("org key issued: %s org=%s assignee=%s", api_key.id, org_id, assignee_user_id)
    return _read_org_key(db, stored), raw_key



def get_org_key(db: Session, caller_id: uuid.UUID, key_id: uuid.UUID):
    """One live org key for its assignee or a ``Keys.Read`` holder.

    Assignees always see their own keys; anyone else needs ACTIVE membership
    plus ``Keys.Read`` (root qualifies implicitly). Strangers, non-members,
    unpermitted members and personal keys all 404 (no existence oracle).
    """
    from tollms.models.api_key import ApiKey

    key = db.scalar(_org_key_select().where(ApiKey.id == key_id))
    if key is None or key.org_id is None:
        raise NotFoundError("api key not found")
    org, mem = require_org_member(db, key.org_id, caller_id)
    if key.user_id != caller_id:
        require_org_perm(db, org, mem, caller_id, "Keys.Read")
    return key



def list_org_keys(db: Session, caller_id: uuid.UUID, org_id: uuid.UUID, *,
                  search: str | None = None, limit: int | None = None,
                  offset: int = 0) -> list[OrgKeyRead]:
    """Metadata only — never hashes or raw key material. Each key carries
    spend_usd = SUM(usage_ledger.total_cost) over successful traffic
    (0.0 with no traffic), resolved with one grouped query for the page.
    ?search= matches the key name; limit/offset paginate (absent limit =
    full list, the historical default)."""
    from tollms.models.accounting import UsageLedger
    from tollms.models.api_key import ApiKey

    org, mem = require_org_member(db, org_id, caller_id)
    require_org_perm(db, org, mem, caller_id, "Keys.Read")
    stmt = (
        _org_key_select()
        .where(ApiKey.org_id == org_id)
    )
    like = _search_like(search)
    if like is not None:
        stmt = stmt.where(func.lower(ApiKey.name).like(like, escape="\\"))
    stmt = stmt.order_by(ApiKey.created_at.desc())
    lim = _clamp_limit(limit, None)
    if lim is not None:
        stmt = stmt.limit(lim)
    off = _clamp_offset(offset)
    if off:
        stmt = stmt.offset(off)
    rows = list(db.scalars(stmt).all())
    spend: dict[uuid.UUID, float] = {}
    if rows:
        ids = [k.id for k in rows]
        spend = {
            kid: float(total or 0) for kid, total in db.execute(
                select(UsageLedger.api_key_id, func.coalesce(func.sum(UsageLedger.cost), 0))
                .where(UsageLedger.api_key_id.in_(ids), UsageLedger.status == "success")
                .group_by(UsageLedger.api_key_id)
            ).all()
        }
    names = keys_service.permission_name_maps(
        db, [perm for k in rows for perm in (k.model_permissions or [])]
    )
    return [_read_org_key(db, k, spend_usd=spend.get(k.id, 0.0), names=names) for k in rows]



def revoke_org_key(db: Session, caller_id: uuid.UUID, org_id: uuid.UUID,
                   key_id: uuid.UUID) -> None:
    """Revoke one org key: enabled=False + soft-delete. Never reactivates —
    re-issuance is always a new row."""
    from tollms.models.api_key import ApiKey
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.observability.events import emit

    org, mem = require_org_member(db, org_id, caller_id)
    require_org_perm(db, org, mem, caller_id, "Keys.Revoke")
    key = db.scalar(
        _org_key_select().where(ApiKey.id == key_id, ApiKey.org_id == org_id)
    )
    if key is None:
        raise NotFoundError("api key not found")
    key_hash = key.key_hash
    key.enabled = False
    key.is_deleted = True
    key.deleted_at = datetime.now(timezone.utc)
    key.deleted_by = caller_id
    _audit(db, org_id, caller_id, "key.revoked", key_id=str(key_id),
           user_id=str(key.user_id))
    db.commit()
    key_engine.invalidate_context(key_hash)
    key_engine.write_tombstone(key_hash)
    emit("key.revoked", key_id=str(key_id), org_id=str(org_id), user_id=str(caller_id))
    logger.info("org key revoked: %s org=%s", key_id, org_id)



def _revoke_member_keys(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, *,
                        reason: str, actor_id: uuid.UUID | None) -> None:
    """Revoke ALL live org keys assigned to `user_id` in `org_id`.

    Called from remove/suspend/leave. Resume/approve NEVER restore keys:
    re-issuance is always a new row. Other members' keys and the user's
    personal keys are untouched.
    """
    from tollms.models.api_key import ApiKey
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.observability.events import emit

    rows = db.scalars(
        select(ApiKey).where(
            ApiKey.org_id == org_id, ApiKey.user_id == user_id,
            ApiKey.is_deleted.is_(False),
        )
    ).all()
    for key in rows:
        key_hash = key.key_hash
        key.enabled = False
        key.is_deleted = True
        key.deleted_at = datetime.now(timezone.utc)
        key.deleted_by = actor_id
        _audit(db, org_id, actor_id, "key.revoked", key_id=str(key.id),
               user_id=str(user_id), reason=reason)
        emit("key.revoked", key_id=str(key.id), org_id=str(org_id),
             user_id=str(user_id), reason=reason)
        try:
            key_engine.invalidate_context(key_hash)
            key_engine.write_tombstone(key_hash)
        except Exception:
            logger.warning("org key revocation cache cleanup failed: %s", key.id, exc_info=True)
    if rows:
        logger.info("org keys revoked on %s: user=%s count=%d", reason, user_id, len(rows))
    db.flush()



def _check_org_cap_for_budget(
    db: Session, org, key, new_max_budget_usd: Decimal | None,
) -> None:
    """Reject a budget change that would over-allocate the org cap (422).

    Mirrors issuance: allocated counts live *enabled* keys (this key's own
    current budget excluded, the new value included; NULL counts 0).
    Disabled keys contribute nothing, matching `_allocated_budget`.
    No cap configured → no-op.
    """
    org_cap = org.max_spend
    if org_cap is None or not key.enabled:
        return
    current = (
        key.policy.max_budget_usd
        if key.policy is not None and key.policy.max_budget_usd is not None
        else Decimal("0")
    )
    new = new_max_budget_usd if new_max_budget_usd is not None else Decimal("0")
    if _allocated_budget(db, key.org_id) - current + new > Decimal(str(org_cap)):
        raise ValidationError(
            f"org budget cap exceeded: allocated + {new} > {org_cap}"
        )



def update_org_key(
    db: Session, caller_id: uuid.UUID, org_id: uuid.UUID, key_id: uuid.UUID,
    data,
) -> object:
    """PATCH org key metadata (name/description/enabled/expires_at).

    Requires ACTIVE membership + ``Keys.Update``. Same PATCH semantics as
    personal keys (omitted untouched, explicit null clears nullable ones);
    the secret (hash/prefix) is never touched. Enabling a budgeted key
    re-checks the org cap so disable → raise-budget → enable cannot bypass
    it. Invalidates the cached gateway context.
    """
    from tollms.models.api_key import ApiKey
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.observability.events import emit

    org, mem = require_org_member(db, org_id, caller_id)
    require_org_perm(db, org, mem, caller_id, "Keys.Update")
    key = db.scalar(
        _org_key_select().where(ApiKey.id == key_id, ApiKey.org_id == org_id)
    )
    if key is None:
        raise NotFoundError("api key not found")
    key_hash = key.key_hash
    fields = data.model_dump(exclude_unset=True)
    if fields.get("name") is not None:
        key.name = fields["name"]
    if "description" in fields:
        key.description = fields["description"]
    if fields.get("enabled") is not None:
        key.enabled = fields["enabled"]
    if "expires_at" in fields:
        keys_service._ensure_future_expires(fields["expires_at"], field="expires_at")
        key.expires_at = fields["expires_at"]
    if key.enabled and key.policy is not None and key.policy.max_budget_usd is not None:
        _check_org_cap_for_budget(db, org, key, key.policy.max_budget_usd)
    _audit(db, org_id, caller_id, "key.updated", key_id=str(key_id),
           user_id=str(key.user_id))
    db.commit()
    key_engine.invalidate_context(key_hash)
    emit("key.updated", key_id=str(key_id), org_id=str(org_id),
         user_id=str(caller_id))
    logger.info("org key updated: %s org=%s", key_id, org_id)
    stored = db.scalar(_org_key_select().where(ApiKey.id == key_id))
    return _read_org_key(db, stored)



def put_org_key_policy(
    db: Session, caller_id: uuid.UUID, org_id: uuid.UUID, key_id: uuid.UUID,
    data,
) -> object:
    """Full-replace the org key policy (absent fields become NULL/unlimited).

    Requires ACTIVE membership + ``Keys.Update``. Never touches the secret.
    The org budget cap is enforced against the new max (see issuance).
    Invalidates the cached gateway context.
    """
    from tollms.models.api_key import ApiKey, ApiKeyPolicy
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.observability.events import emit

    org, mem = require_org_member(db, org_id, caller_id)
    require_org_perm(db, org, mem, caller_id, "Keys.Update")
    key = db.scalar(
        _org_key_select().where(ApiKey.id == key_id, ApiKey.org_id == org_id)
    )
    if key is None:
        raise NotFoundError("api key not found")
    key_hash = key.key_hash
    values = keys_service._validated_policy(data)
    _check_org_cap_for_budget(db, org, key, values.get("max_budget_usd"))
    if key.policy is None:
        key.policy = ApiKeyPolicy(**values)
    else:
        for field, value in values.items():
            setattr(key.policy, field, value)
    _audit(db, org_id, caller_id, "key.policy_updated", key_id=str(key_id),
           user_id=str(key.user_id))
    db.commit()
    key_engine.invalidate_context(key_hash)
    emit("key.policy_updated", key_id=str(key_id), org_id=str(org_id),
         user_id=str(caller_id))
    logger.info("org key policy updated: %s org=%s", key_id, org_id)
    stored = db.scalar(_org_key_select().where(ApiKey.id == key_id))
    return _read_org_key(db, stored)



def put_org_key_ip_rules(
    db: Session, caller_id: uuid.UUID, org_id: uuid.UUID, key_id: uuid.UUID,
    items: list,
) -> object:
    """Replace every IP rule on the org key (empty list = no restriction).

    Requires ACTIVE membership + ``Keys.Update``. Never touches the secret.
    Invalidates the cached gateway context.
    """
    from tollms.models.api_key import ApiKey, ApiKeyIpRule
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.observability.events import emit

    org, mem = require_org_member(db, org_id, caller_id)
    require_org_perm(db, org, mem, caller_id, "Keys.Update")
    key = db.scalar(
        _org_key_select().where(ApiKey.id == key_id, ApiKey.org_id == org_id)
    )
    if key is None:
        raise NotFoundError("api key not found")
    key_hash = key.key_hash
    rules = keys_service._validated_ip_rules(items)
    key.ip_rules.clear()
    db.flush()
    key.ip_rules.extend(ApiKeyIpRule(**rule) for rule in rules)
    _audit(db, org_id, caller_id, "key.ip_rules_updated", key_id=str(key_id),
           user_id=str(key.user_id))
    db.commit()
    key_engine.invalidate_context(key_hash)
    emit("key.ip_rules_updated", key_id=str(key_id), org_id=str(org_id),
         user_id=str(caller_id))
    logger.info("org key ip rules replaced: %s org=%s (%d rules)", key_id, org_id, len(rules))
    stored = db.scalar(_org_key_select().where(ApiKey.id == key_id))
    return _read_org_key(db, stored)



def put_org_key_model_permissions(
    db: Session, caller_id: uuid.UUID, org_id: uuid.UUID, key_id: uuid.UUID,
    items: list,
) -> object:
    """Replace every model permission on the org key (empty = unrestricted).

    Requires ACTIVE membership + ``Keys.Update``. Models/providers must
    belong to the key's own org (same escalation rule as issuance).
    Never touches the secret. Invalidates the cached gateway context.
    """
    from tollms.models.api_key import ApiKey, ApiKeyModelPermission
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.observability.events import emit

    org, mem = require_org_member(db, org_id, caller_id)
    require_org_perm(db, org, mem, caller_id, "Keys.Update")
    key = db.scalar(
        _org_key_select().where(ApiKey.id == key_id, ApiKey.org_id == org_id)
    )
    if key is None:
        raise NotFoundError("api key not found")
    key_hash = key.key_hash
    permissions = keys_service._validated_model_permissions(
        db, items, caller_id, visible_org_ids=list_active_org_ids(db, caller_id),
        require_org_id=org_id,
    )
    key.model_permissions.clear()
    db.flush()
    key.model_permissions.extend(ApiKeyModelPermission(**perm) for perm in permissions)
    _audit(db, org_id, caller_id, "key.models_updated", key_id=str(key_id),
           user_id=str(key.user_id))
    db.commit()
    key_engine.invalidate_context(key_hash)
    emit("key.models_updated", key_id=str(key_id), org_id=str(org_id),
         user_id=str(caller_id))
    logger.info("org key model permissions replaced: %s org=%s (%d rows)",
                key_id, org_id, len(permissions))
    stored = db.scalar(_org_key_select().where(ApiKey.id == key_id))
    return _read_org_key(db, stored)



def rotate_org_key(
    db: Session, caller_id: uuid.UUID, org_id: uuid.UUID, key_id: uuid.UUID,
) -> tuple:
    """Replace the org key's stored hash/prefix; the old raw key dies now.

    Requires ACTIVE membership + ``Keys.Rotate``. The ONLY org operation
    that changes the secret. Tombstones the old hash so no cached context
    can resurrect it.
    """
    from tollms.models.api_key import ApiKey
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.observability.events import emit

    org, mem = require_org_member(db, org_id, caller_id)
    require_org_perm(db, org, mem, caller_id, "Keys.Rotate")
    key = db.scalar(
        _org_key_select().where(ApiKey.id == key_id, ApiKey.org_id == org_id)
    )
    if key is None:
        raise NotFoundError("api key not found")
    old_hash = key.key_hash
    raw_key, key_prefix, key_hash = key_engine.generate_key()
    key.key_hash = key_hash
    key.key_prefix = key_prefix
    key.rotation_count += 1
    _audit(db, org_id, caller_id, "key.rotated", key_id=str(key_id),
           user_id=str(key.user_id))
    db.commit()
    key_engine.invalidate_context(old_hash)
    key_engine.write_tombstone(old_hash)
    emit("key.rotated", key_id=str(key_id), org_id=str(org_id),
         user_id=str(caller_id))
    logger.info("org key rotated: %s org=%s (rotation %d)",
                key_id, org_id, key.rotation_count)
    stored = db.scalar(_org_key_select().where(ApiKey.id == key_id))
    return _read_org_key(db, stored), raw_key

