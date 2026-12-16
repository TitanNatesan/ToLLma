"""R-6 analytics edge coverage (AC-06).

Baseline (read before writing, per test.md):
* Ownership: ``_require_readable_key`` (api/analytics_api/service.py:135)
  tries the personal-owner path first — org keys never match it
  (services/analytics/apikeys.py:62 ``org_id IS NULL``) — then falls back to
  ``organization_service.get_org_key`` (api/keys/organization_service.py:175),
  which requires ACTIVE membership via ``require_org_member``
  (services/orgs/guards.py:358, 404 oracle) plus ``Keys.Read`` for
  non-assignees (organization_service.py:188). Root holds every code
  implicitly (guards.py:315); team-attached sets count only through the
  caller's own ACTIVE membership (guards.py:322).
* Compact (``GET /api/v1/keys/{id}/analytics``) re-checks ownership BEFORE
  the Valkey cache (service.py:292), so a membership flip denies even a
  cached 200. The ``/api/analytics`` detail pages check ownership INSIDE
  the cached loader (service.py:262-279 via aggregations.cached_dict:485),
  so a warm cache can outlive a revocation for the 60s TTL — probed by
  ``test_suspended_assignee_cached_detail_revoked`` /
  ``test_deleted_key_cached_detail_revoked`` below.
* ``top_countries`` is an exact per-country grouping, NULL excluded,
  count-desc, limit 5, gateway-only (services/analytics/network.py:180).
  Chat ``request_logs`` rows merge into totals/models/endpoints
  (aggregations.py:311) but never into countries (no geo columns).
* Windows are half-open ``[start, end)`` on ``created_at``
  (aggregations.py:266-267 scope); ``custom`` ends at the midnight after
  the end date (aggregations.py:199); keys presets are UTC midnights
  (aggregations.py:586). ``retry`` = rows - distinct request_ids
  (aggregations.py:285); chat ``regenerated`` folds into ``cancelled``
  (aggregations.py:70).
* No analytics surface exposes pagination params; ranked lists use fixed
  TOP limits (compact 5, engine TOP_LIMIT 10) — truncation is asserted
  instead of page params.

Authoritative expected values are computed with direct SQL over the two
ledgers (``api_request_logs`` + ``request_logs``) — never a second source
of truth.
"""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from tollms.models.accounting import UsageLedger
from tollms.models.api_key import ApiKey
from tollms.models.organization import (
    Membership,
    MembershipPermissionSet,
    MembershipState,
    Organization,
    OrgStatus,
    PermissionSet,
    PermissionSetPermission,
    Team,
    TeamMembership,
    TeamPermissionSet,
)

from tollms.models.user import User
from tollms.services.analytics.aggregations import resolve_keys_window

WINDOW = {"preset": "7d", "timezone": "UTC"}


# --- helpers -------------------------------------------------------------------


def _login(client: TestClient, email: str) -> None:
    r = client.post("/auth/login", json={"email": email, "password": "Password123"})
    assert r.status_code == 200, r.text


def _make_key(
    db: Session,
    user_id: uuid.UUID,
    name: str = "Key",
    *,
    org_id: uuid.UUID | None = None,
    enabled: bool = True,
) -> ApiKey:
    key = ApiKey(
        user_id=user_id,
        org_id=org_id,
        name=name,
        key_prefix=f"tma_sk_live_{uuid.uuid4().hex[:8]}",
        key_hash=uuid.uuid4().hex + uuid.uuid4().hex,
        enabled=enabled,
    )
    db.add(key)
    db.commit()
    db.refresh(key)
    return key


def _seed_gw(
    db: Session,
    key: ApiKey,
    when: datetime,
    *,
    country: str | None = None,
    city: str | None = None,
    model: str = "gpt-test",
    provider: str = "openai",
    endpoint: str = "/v1/chat/completions",
    status: str = "success",
    cost: str = "0.01",
    tokens: int = 100,
    request_id: str | None = None,
    latency: float = 100.0,
) -> UsageLedger:
    # Phase 3: canonical ledger is the read surface (synonyms keep names).
    row = UsageLedger(
        request_id=request_id or f"req-{uuid.uuid4().hex[:12]}",
        source="public",
        api_key_id=key.id,
        user_id=key.user_id,
        organization_id=getattr(key, "org_id", None),
        provider_label=provider,
        model_label=model,
        endpoint=endpoint,
        status=status,
        latency_ms=latency,
        total_cost=Decimal(cost),
        prompt_tokens=tokens // 2,
        completion_tokens=tokens - tokens // 2,
        total_tokens=tokens,
        country=country,
        city=city,
        created_at=when,
    )
    db.add(row)
    db.commit()
    return row


def _seed_chat(
    db: Session,
    key: ApiKey,
    when: datetime,
    *,
    status: str = "success",
    cost: str = "0.01",
    tokens: int = 100,
    latency: float = 100.0,
) -> UsageLedger:
    row = UsageLedger(
        request_id=f"chat-{uuid.uuid4().hex[:16]}",
        source="internal_chat",
        endpoint="chat",
        # Real chat finalize carries registry labels (executor/accounting
        # context); dimension grouping separates endpoint rows by them.
        provider_label="openai",
        model_label="gpt-test",
        user_id=key.user_id,
        api_key_id=key.id,
        organization_id=getattr(key, "org_id", None),
        status=status,
        latency_ms=latency,
        prompt_tokens=tokens // 2,
        completion_tokens=tokens - tokens // 2,
        total_tokens=tokens,
        total_cost=Decimal(cost),
        created_at=when,
    )
    db.add(row)
    db.commit()
    return row


def _setup_org(
    db: Session, owner_id: uuid.UUID, member_ids: list[uuid.UUID]
) -> tuple[Organization, dict[uuid.UUID, Membership]]:
    org = Organization(
        name=f"R6E-{uuid.uuid4().hex[:6]}",
        slug=f"r6e-{uuid.uuid4().hex[:8]}",
        root_user_id=owner_id,
    )
    db.add(org)
    db.flush()
    root_mem = Membership(
        org_id=org.id, user_id=owner_id, is_root=True,
        state=MembershipState.ACTIVE.value,
    )
    db.add(root_mem)
    memberships = {owner_id: root_mem}
    for uid in member_ids:
        mem = Membership(org_id=org.id, user_id=uid, state=MembershipState.ACTIVE.value)
        db.add(mem)
        memberships[uid] = mem
    db.commit()
    return org, memberships


def _grant(
    db: Session, org_id: uuid.UUID, creator_id: uuid.UUID, code: str = "Keys.Read"
) -> PermissionSet:
    pset = PermissionSet(
        org_id=org_id, name=f"R6E-{uuid.uuid4().hex[:6]}", created_by=creator_id
    )
    db.add(pset)
    db.flush()
    db.add(PermissionSetPermission(set_id=pset.id, code=code))
    db.commit()
    return pset


def _ledger(db: Session, key_id: uuid.UUID, start: datetime, end: datetime) -> dict:
    """Authoritative sums straight off the canonical ledger (Phase 3:
    gateway rows carry source="public", chat rows source="internal_chat")."""

    def _agg(source: str):
        return db.execute(
            select(
                func.count(UsageLedger.id),
                func.coalesce(func.sum(UsageLedger.total_cost), 0),
                func.coalesce(func.sum(UsageLedger.total_tokens), 0),
            ).where(
                UsageLedger.api_key_id == key_id,
                UsageLedger.source == source,
                UsageLedger.created_at >= start,
                UsageLedger.created_at < end,
            )
        ).one()

    def _status_count(source: str, status):  # noqa: ANN202 - tiny SQL helper
        matches = status if isinstance(status, tuple) else (status,)
        return int(
            db.scalar(
                select(func.count(UsageLedger.id)).where(
                    UsageLedger.api_key_id == key_id,
                    UsageLedger.source == source,
                    UsageLedger.status.in_(matches),
                    UsageLedger.created_at >= start,
                    UsageLedger.created_at < end,
                )
            )
            or 0
        )

    gw = _agg("public")
    ch = _agg("internal_chat")
    return {
        "gw_requests": int(gw[0] or 0),
        "gw_cost": Decimal(str(gw[1] or 0)),
        "gw_tokens": int(gw[2] or 0),
        "chat_requests": int(ch[0] or 0),
        "chat_cost": Decimal(str(ch[1] or 0)),
        "chat_tokens": int(ch[2] or 0),
        "requests": int(gw[0] or 0) + int(ch[0] or 0),
        "cost": Decimal(str(gw[1] or 0)) + Decimal(str(ch[1] or 0)),
        "tokens": int(gw[2] or 0) + int(ch[2] or 0),
        "success": _status_count("public", "success")
        + _status_count("internal_chat", "success"),
        "failed": _status_count("public", "failed")
        + _status_count("internal_chat", "failed"),
        "cancelled": _status_count("public", "cancelled")
        + _status_count("internal_chat", ("cancelled", "regenerated")),
    }


def _compact_url(key_id: uuid.UUID, preset: str = "last_7d") -> str:
    return f"/api/v1/keys/{key_id}/analytics?preset={preset}"


def _detail_url(key_id: uuid.UUID) -> str:
    return f"/api/analytics/api-keys/{key_id}"


# --- org assignee / Keys.Read / team gating -------------------------------------


def test_org_assignee_reads_every_surface(client: TestClient, db: Session, user_factory) -> None:
    owner = user_factory("r6e-assignee-owner@tollma.ai")
    assignee = user_factory("r6e-assignee@tollma.ai")
    owner_id, assignee_id = uuid.UUID(owner["id"]), uuid.UUID(assignee["id"])
    org, _ = _setup_org(db, owner_id, [assignee_id])
    key = _make_key(db, assignee_id, "Org key A", org_id=org.id)
    now = datetime.now(timezone.utc)
    _seed_gw(db, key, now - timedelta(hours=1), country="US", cost="0.02", tokens=120)

    _login(client, assignee["email"])
    compact = client.get(_compact_url(key.id))
    assert compact.status_code == 200, compact.text
    assert compact.json()["requests"] == 1
    assert compact.json()["top_countries"] == [{"country": "US", "requests": 1}]

    detail = client.get(_detail_url(key.id), params=WINDOW)
    assert detail.status_code == 200, detail.text
    assert detail.json()["requests"]["total"] == 1
    assert detail.json()["key"]["name"] == "Org key A"

    for suffix in ("timeseries", "network", "insights"):
        r = client.get(f"/api/analytics/api-keys/{key.id}/{suffix}", params=WINDOW)
        assert r.status_code == 200, (suffix, r.text)

    export = client.get(
        f"/api/analytics/api-keys/{key.id}/export",
        params={**WINDOW, "dataset": "summary", "format": "json"},
    )
    assert export.status_code == 200, export.text


def test_org_nonassignee_without_keys_read_404_everywhere(
    client: TestClient, db: Session, user_factory
) -> None:
    owner = user_factory("r6e-noowner@tollma.ai")
    assignee = user_factory("r6e-noassignee@tollma.ai")
    viewer = user_factory("r6e-noviewer@tollma.ai")
    owner_id, assignee_id = uuid.UUID(owner["id"]), uuid.UUID(assignee["id"])
    org, _ = _setup_org(db, owner_id, [assignee_id, uuid.UUID(viewer["id"])])
    key = _make_key(db, assignee_id, "Org key B", org_id=org.id)

    _login(client, viewer["email"])  # ACTIVE member, no Keys.Read, not assignee
    assert client.get(_compact_url(key.id)).status_code == 404
    assert client.get(_detail_url(key.id), params=WINDOW).status_code == 404
    for suffix in ("timeseries", "network", "insights"):
        r = client.get(f"/api/analytics/api-keys/{key.id}/{suffix}", params=WINDOW)
        assert r.status_code == 404, suffix
    export = client.get(
        f"/api/analytics/api-keys/{key.id}/export",
        params={**WINDOW, "dataset": "summary", "format": "json"},
    )
    assert export.status_code == 404


def test_org_keys_read_holder_and_root_read(client: TestClient, db: Session, user_factory) -> None:
    owner = user_factory("r6e-holder-owner@tollma.ai")
    assignee = user_factory("r6e-holder-assignee@tollma.ai")
    holder = user_factory("r6e-holder@tollma.ai")
    owner_id, assignee_id, holder_id = (
        uuid.UUID(owner["id"]), uuid.UUID(assignee["id"]), uuid.UUID(holder["id"])
    )
    org, memberships = _setup_org(db, owner_id, [assignee_id, holder_id])
    pset = _grant(db, org.id, owner_id)
    db.add(MembershipPermissionSet(membership_id=memberships[holder_id].id, set_id=pset.id))
    db.commit()
    key = _make_key(db, assignee_id, "Org key C", org_id=org.id)
    now = datetime.now(timezone.utc)
    _seed_gw(db, key, now - timedelta(hours=1), cost="0.03", tokens=150)
    _seed_chat(db, key, now - timedelta(hours=2), cost="0.04", tokens=50)

    start, end, _ = resolve_keys_window("last_7d")
    expected = _ledger(db, key.id, start, end)

    _login(client, holder["email"])  # Keys.Read holder, not the assignee
    compact = client.get(_compact_url(key.id))
    assert compact.status_code == 200, compact.text
    assert compact.json()["requests"] == expected["requests"] == 2
    assert Decimal(str(compact.json()["cost"])) == expected["cost"]

    detail = client.get(_detail_url(key.id), params=WINDOW)
    assert detail.status_code == 200, detail.text
    assert detail.json()["requests"]["total"] == 2

    _login(client, owner["email"])  # root: implicit Keys.Read (guards.py:315)
    assert client.get(_compact_url(key.id)).status_code == 200
    assert client.get(_detail_url(key.id), params=WINDOW).status_code == 200


def test_org_team_granted_read_then_revoked(client: TestClient, db: Session, user_factory) -> None:
    owner = user_factory("r6e-team-owner@tollma.ai")
    assignee = user_factory("r6e-team-assignee@tollma.ai")
    viewer = user_factory("r6e-team-viewer@tollma.ai")
    owner_id, assignee_id, viewer_id = (
        uuid.UUID(owner["id"]), uuid.UUID(assignee["id"]), uuid.UUID(viewer["id"])
    )
    org, memberships = _setup_org(db, owner_id, [assignee_id, viewer_id])
    pset = _grant(db, org.id, owner_id)
    team = Team(org_id=org.id, name=f"R6E-{uuid.uuid4().hex[:6]}")
    db.add(team)
    db.flush()
    link = TeamMembership(team_id=team.id, membership_id=memberships[viewer_id].id)
    db.add(link)
    db.add(TeamPermissionSet(team_id=team.id, set_id=pset.id))
    db.commit()
    key = _make_key(db, assignee_id, "Org key D", org_id=org.id)

    _login(client, viewer["email"])  # access only via the team leg
    assert client.get(_compact_url(key.id)).status_code == 200

    db.delete(link)  # leaving the team drops the grant immediately
    db.commit()
    assert client.get(_compact_url(key.id)).status_code == 404

    db.add(TeamMembership(team_id=team.id, membership_id=memberships[viewer_id].id))
    memberships[viewer_id].state = MembershipState.SUSPENDED.value
    db.commit()
    db.expire_all()
    assert client.get(_compact_url(key.id)).status_code == 404  # ACTIVE required


def test_org_isolation_cross_org_and_personal_hidden(
    client: TestClient, db: Session, user_factory
) -> None:
    owner_a = user_factory("r6e-iso-ownera@tollma.ai")
    assignee = user_factory("r6e-iso-assignee@tollma.ai")
    owner_b = user_factory("r6e-iso-ownerb@tollma.ai")
    outsider = user_factory("r6e-iso-outsider@tollma.ai")
    a_id, assignee_id = uuid.UUID(owner_a["id"]), uuid.UUID(assignee["id"])
    b_id, outsider_id = uuid.UUID(owner_b["id"]), uuid.UUID(outsider["id"])
    org_a, _ = _setup_org(db, a_id, [assignee_id])
    org_b, mem_b = _setup_org(db, b_id, [outsider_id])
    pset_b = _grant(db, org_b.id, b_id)
    db.add(MembershipPermissionSet(membership_id=mem_b[outsider_id].id, set_id=pset_b.id))
    db.commit()
    org_key = _make_key(db, assignee_id, "Org A key", org_id=org_a.id)
    personal_key = _make_key(db, assignee_id, "Assignee personal")

    _login(client, outsider["email"])  # Keys.Read in Org B only
    assert client.get(_compact_url(org_key.id)).status_code == 404
    assert client.get(_detail_url(org_key.id), params=WINDOW).status_code == 404

    _login(client, owner_a["email"])  # Org A root must not see personal keys
    assert client.get(_compact_url(personal_key.id)).status_code == 404
    assert client.get(_detail_url(personal_key.id), params=WINDOW).status_code == 404

    _login(client, assignee["email"])  # owner still reads own personal key
    assert client.get(_compact_url(personal_key.id)).status_code == 200


def test_org_membership_missing_soft_deleted_and_org_disabled(
    client: TestClient, db: Session, user_factory
) -> None:
    owner = user_factory("r6e-del-owner@tollma.ai")
    assignee = user_factory("r6e-del-assignee@tollma.ai")
    owner_id, assignee_id = uuid.UUID(owner["id"]), uuid.UUID(assignee["id"])
    org, memberships = _setup_org(db, owner_id, [assignee_id])
    membership = memberships[assignee_id]
    key = _make_key(db, assignee_id, "Org key E", org_id=org.id)

    _login(client, assignee["email"])
    assert client.get(_compact_url(key.id)).status_code == 200  # baseline

    membership.is_deleted = True  # soft-deleted membership = no live member
    db.commit()
    db.expire_all()
    assert client.get(_compact_url(key.id)).status_code == 404
    assert client.get(_detail_url(key.id), params=WINDOW).status_code == 404

    membership.is_deleted = False
    db.commit()
    db.expire_all()
    assert client.get(_compact_url(key.id)).status_code == 200

    db.delete(membership)  # hard-deleted membership row
    db.commit()
    db.expire_all()
    assert client.get(_compact_url(key.id)).status_code == 404

    db.add(Membership(org_id=org.id, user_id=assignee_id, state=MembershipState.ACTIVE.value))
    db.commit()
    assert client.get(_compact_url(key.id)).status_code == 200

    org.status = OrgStatus.DISABLED.value  # disabled org gates everyone (guards.py:352)
    db.commit()
    db.expire_all()
    assert client.get(_compact_url(key.id)).status_code == 404

    org.status = OrgStatus.ACTIVE.value
    user_row = db.get(User, assignee_id)
    assert user_row is not None
    user_row.is_deleted = True  # deleted account is unauthenticated (dependencies.py:85)
    db.commit()
    db.expire_all()
    assert client.get(_compact_url(key.id)).status_code == 401


def test_suspended_assignee_cached_detail_revoked(
    client: TestClient, db: Session, user_factory
) -> None:
    """Compact re-checks before cache; detail must not serve stale 200s.

    Probe for service.py:262-279: ``api_key_detail`` wraps the ownership
    check inside the cached loader, so a warm 60s cache entry outlives a
    suspension. Expected behavior (ACTIVE required): 404 without a flush.
    """
    owner = user_factory("r6e-cache-owner@tollma.ai")
    assignee = user_factory("r6e-cache-assignee@tollma.ai")
    owner_id, assignee_id = uuid.UUID(owner["id"]), uuid.UUID(assignee["id"])
    org, memberships = _setup_org(db, owner_id, [assignee_id])
    key = _make_key(db, assignee_id, "Org key F", org_id=org.id)

    _login(client, assignee["email"])
    assert client.get(_compact_url(key.id)).status_code == 200
    assert client.get(_detail_url(key.id), params=WINDOW).status_code == 200

    memberships[assignee_id].state = MembershipState.SUSPENDED.value
    db.commit()
    db.expire_all()
    # No _flush(): revocation must win over the warm cache on both surfaces.
    assert client.get(_compact_url(key.id)).status_code == 404
    detail = client.get(_detail_url(key.id), params=WINDOW)
    assert detail.status_code == 404, detail.text


def test_deleted_key_cached_detail_revoked(client: TestClient, db: Session, user_factory) -> None:
    """Soft-deleted personal key: cached detail must not outlive the delete.

    Same probe shape as the suspended-member case (service.py:262-279).
    """
    user = user_factory("r6e-delkey@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Doomed key")
    assert client.get(_detail_url(key.id), params=WINDOW).status_code == 200
    assert client.get(_compact_url(key.id)).status_code == 200

    key.is_deleted = True
    db.commit()
    db.expire_all()
    assert client.get(_compact_url(key.id)).status_code == 404
    detail = client.get(_detail_url(key.id), params=WINDOW)
    assert detail.status_code == 404, detail.text


# --- exact per-country counts / TOP limits --------------------------------------


def test_top_countries_limit_five_exact_and_sql_consistent(
    client: TestClient, db: Session, user_factory
) -> None:
    user = user_factory("r6e-countries@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Geo key")
    now = datetime.now(timezone.utc)
    counts = {"US": 7, "DE": 6, "FR": 5, "JP": 4, "BR": 3, "IN": 2, "GB": 1}
    minute = 0
    for country, n in counts.items():
        for _ in range(n):
            _seed_gw(db, key, now - timedelta(minutes=1 + minute), country=country)
            minute += 1
    for _ in range(3):  # NULL-country rows count in requests, never countries
        _seed_gw(db, key, now - timedelta(minutes=1 + minute))
        minute += 1

    start, end, _ = resolve_keys_window("last_7d")
    sql_top = db.execute(
        select(UsageLedger.country, func.count(UsageLedger.id))
        .where(
            UsageLedger.api_key_id == key.id,
            UsageLedger.source == "public",
            UsageLedger.created_at >= start,
            UsageLedger.created_at < end,
            UsageLedger.country.is_not(None),
        )
        .group_by(UsageLedger.country)
        .order_by(func.count(UsageLedger.id).desc())
        .limit(5)
    ).all()

    r = client.get(_compact_url(key.id))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["requests"] == 31
    assert data["top_countries"] == [
        {"country": row[0], "requests": int(row[1])} for row in sql_top
    ]
    assert data["top_countries"] == [
        {"country": "US", "requests": 7},
        {"country": "DE", "requests": 6},
        {"country": "FR", "requests": 5},
        {"country": "JP", "requests": 4},
        {"country": "BR", "requests": 3},
    ]
    assert datetime.fromisoformat(data["range_start"]) == start
    assert abs((datetime.fromisoformat(data["range_end"]) - end).total_seconds()) < 120


def test_top_lists_capped_at_five_models_and_endpoints(
    client: TestClient, db: Session, user_factory
) -> None:
    user = user_factory("r6e-top5@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Top key")
    now = datetime.now(timezone.utc)
    for i in range(6):  # distinct costs -> deterministic spend-desc order
        _seed_gw(
            db, key, now - timedelta(hours=1 + i),
            model=f"model-{i}", endpoint=f"/v1/ep{i}", cost=f"0.0{i + 1}",
        )

    data = client.get(_compact_url(key.id)).json()
    assert len(data["top_models"]) == 5
    assert data["top_models"][0]["model"] == "model-5"  # highest spend first
    assert len(data["top_endpoints"]) == 5
    assert {row["endpoint"] for row in data["top_endpoints"]} <= {f"/v1/ep{i}" for i in range(6)}
    assert all(row["requests"] == 1 for row in data["top_endpoints"])
    assert data["requests"] == 6  # truncation never drops the total


def test_chat_and_foreign_key_rows_excluded_from_countries(
    client: TestClient, db: Session, user_factory
) -> None:
    user = user_factory("r6e-chatgeo@tollma.ai")
    uid = uuid.UUID(user["id"])
    key = _make_key(db, uid, "Geo chat key")
    other = _make_key(db, uid, "Other key")
    now = datetime.now(timezone.utc)
    _seed_gw(db, key, now - timedelta(hours=1), country="US", cost="0.01", tokens=100)
    _seed_gw(db, key, now - timedelta(hours=2), country="US", cost="0.01", tokens=100)
    _seed_gw(db, key, now - timedelta(hours=3), country="DE", cost="0.01", tokens=100)
    _seed_chat(db, key, now - timedelta(hours=4), cost="0.50", tokens=500)
    for i in range(5):
        _seed_gw(db, other, now - timedelta(hours=1 + i), country="US")

    start, end, _ = resolve_keys_window("last_7d")
    expected = _ledger(db, key.id, start, end)
    assert expected["gw_requests"] == 3 and expected["chat_requests"] == 1

    data = client.get(_compact_url(key.id)).json()
    assert data["requests"] == expected["requests"] == 4
    assert Decimal(str(data["cost"])) == expected["cost"] == Decimal("0.53")
    assert data["tokens"] == expected["tokens"] == 800
    # Chat rows carry no country; the other key's US rows never leak in.
    assert data["top_countries"] == [
        {"country": "US", "requests": 2},
        {"country": "DE", "requests": 1},
    ]


def test_out_of_window_and_null_country_empty_downstream(
    client: TestClient, db: Session, user_factory
) -> None:
    user = user_factory("r6e-empty@tollma.ai")
    uid = uuid.UUID(user["id"])
    stale = _make_key(db, uid, "Stale key")
    nullkey = _make_key(db, uid, "Null country key")
    now = datetime.now(timezone.utc)
    _seed_gw(db, stale, now - timedelta(days=30), country="US")
    _seed_gw(db, stale, now - timedelta(days=20), country="DE")
    _seed_gw(db, nullkey, now - timedelta(hours=1))
    _seed_gw(db, nullkey, now - timedelta(hours=2))

    stale_data = client.get(_compact_url(stale.id)).json()
    assert stale_data["requests"] == 0
    assert stale_data["series"] == [] and stale_data["top_models"] == []
    assert stale_data["top_endpoints"] == [] and stale_data["top_countries"] == []
    assert Decimal(str(stale_data["cost"])) == 0

    detail = client.get(_detail_url(stale.id), params=WINDOW).json()
    assert detail["requests"]["total"] == 0
    assert detail["providers"] == [] and detail["models"] == []

    null_data = client.get(_compact_url(nullkey.id)).json()
    assert null_data["requests"] == 2
    assert null_data["top_countries"] == []


# --- time boundaries ------------------------------------------------------------


def test_custom_range_half_open_boundaries(client: TestClient, db: Session, user_factory) -> None:
    user = user_factory("r6e-bounds@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Bounds key")
    utc = timezone.utc
    _seed_gw(db, key, datetime(2026, 1, 5, 0, 0, 0, tzinfo=utc))          # == start: in
    _seed_gw(db, key, datetime(2026, 1, 4, 23, 59, 59, tzinfo=utc))        # start-1s: out
    _seed_gw(db, key, datetime(2026, 1, 6, 12, 0, 0, tzinfo=utc))          # inside
    _seed_gw(db, key, datetime(2026, 1, 7, 23, 59, 59, tzinfo=utc))        # last day: in
    _seed_gw(db, key, datetime(2026, 1, 8, 0, 0, 0, tzinfo=utc))           # == end: out

    r = client.get(
        _detail_url(key.id),
        params={"preset": "custom", "start": "2026-01-05", "end": "2026-01-07", "timezone": "UTC"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["requests"]["total"] == 3
    start, end = datetime(2026, 1, 5, tzinfo=utc), datetime(2026, 1, 8, tzinfo=utc)
    assert _ledger(db, key.id, start, end)["requests"] == 3


def test_keys_preset_start_boundary(client: TestClient, db: Session, user_factory) -> None:
    user = user_factory("r6e-keybounds@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Keys bounds key")
    start, end, _ = resolve_keys_window("last_7d")
    now = datetime.now(timezone.utc)
    _seed_gw(db, key, start)                                               # == start: in
    _seed_gw(db, key, start - timedelta(seconds=1))                        # start-1s: out
    _seed_gw(db, key, start + timedelta(seconds=1))                        # in
    _seed_gw(db, key, now - timedelta(minutes=1))                          # in

    data = client.get(_compact_url(key.id)).json()
    assert data["requests"] == 3
    assert _ledger(db, key.id, start, end)["requests"] == 3


# --- duplicates / ledger consistency / interleaved writers ----------------------


def test_duplicate_request_id_canonical_dedupe(client: TestClient, db: Session, user_factory) -> None:
    """Phase 3: request_id is the canonical idempotency key (UNIQUE). The
    legacy spec counted duplicate legacy rows (total=3, retry=1); under the
    canonical ledger a retry with the same request_id + payload dedupes to
    ONE row (finalize replay), so totals count distinct requests."""
    from tollms.services import accounting as accounting_service

    user = user_factory("r6e-dup@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Dup key")
    now = datetime.now(timezone.utc)
    _seed_gw(db, key, now - timedelta(hours=1), request_id="dup-1")
    _seed_gw(db, key, now - timedelta(hours=2), request_id="dup-2")

    replay = accounting_service.finalize(
        db, request_id="dup-1", source="public", status="success",
        user_id=key.user_id, api_key_id=key.id,
        organization_id=getattr(key, "org_id", None),
        provider_label="openai", model_label="gpt-test",
        endpoint="/v1/chat/completions",
        prompt_tokens=50, completion_tokens=50, total_tokens=100,
        total_cost=Decimal("0.01"),
    )
    assert replay.deduped is True

    detail = client.get(_detail_url(key.id), params=WINDOW).json()
    assert detail["requests"]["total"] == 2  # distinct canonical requests
    assert detail["requests"]["retry"] == 0  # rows - distinct request_ids

    assert client.get(_compact_url(key.id)).json()["requests"] == 2


def test_both_ledger_consistency_compact_detail_and_list(
    client: TestClient, db: Session, user_factory
) -> None:
    user = user_factory("r6e-ledger@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Ledger key")
    now = datetime.now(timezone.utc)
    _seed_gw(db, key, now - timedelta(hours=1), status="success", cost="0.01", tokens=100)
    _seed_gw(db, key, now - timedelta(hours=2), status="success", cost="0.02", tokens=200)
    _seed_gw(db, key, now - timedelta(hours=3), status="failed", cost="0.03", tokens=300)
    _seed_gw(db, key, now - timedelta(hours=4), status="cancelled", cost="0.04", tokens=400)
    _seed_chat(db, key, now - timedelta(hours=5), status="success", cost="0.05", tokens=500)
    _seed_chat(db, key, now - timedelta(hours=6), status="failed", cost="0.06", tokens=60)
    # Chat "regenerated" folds into cancelled (aggregations.py:70).
    _seed_chat(db, key, now - timedelta(hours=7), status="regenerated", cost="0.07", tokens=70)

    start, end, _ = resolve_keys_window("last_7d")
    expected = _ledger(db, key.id, start, end)
    assert expected["requests"] == 7 and expected["success"] == 3
    assert expected["failed"] == 2 and expected["cancelled"] == 2
    compact = client.get(_compact_url(key.id)).json()
    assert compact["requests"] == expected["requests"]
    assert compact["tokens"] == expected["tokens"] == 1630
    assert Decimal(str(compact["cost"])) == expected["cost"] == Decimal("0.28")
    assert compact["error_rate"] == pytest.approx(round(4 / 7, 4))
    detail = client.get(_detail_url(key.id), params=WINDOW).json()
    assert detail["requests"]["total"] == 7
    assert detail["requests"]["success"] == 3
    assert detail["requests"]["failed"] == 2
    assert detail["requests"]["cancelled"] == 2
    assert Decimal(str(detail["cost"]["total"])) == Decimal("0.28")
    assert detail["tokens"]["total"] == 1630

    # The list surface is gateway-only by design (apikeys.py:239 outer join):
    # its spend/tokens must equal the gateway ledger alone, never the merge.
    rows = {row["key_id"]: row for row in client.get("/api/analytics/api-keys", params=WINDOW).json()["keys"]}
    listed = rows[str(key.id)]
    assert listed["requests"] == expected["gw_requests"] == 4
    assert Decimal(str(listed["spend"])) == expected["gw_cost"] == Decimal("0.10")
    assert listed["tokens"] == expected["gw_tokens"] == 1000


def test_interleaved_writers_and_enabled_flip_consistent(
    client: TestClient, db: Session, user_factory
) -> None:
    user = user_factory("r6e-interleave@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Interleave key")
    now = datetime.now(timezone.utc)

    other_session = sessionmaker(bind=db.get_bind())()
    try:
        _seed_gw(other_session, key, now - timedelta(hours=1), cost="0.10", tokens=10)
        _seed_gw(db, key, now - timedelta(hours=2), cost="0.20", tokens=20)
        _seed_chat(other_session, key, now - timedelta(hours=3), cost="0.30", tokens=30)
        _seed_gw(db, key, now - timedelta(hours=4), cost="0.40", tokens=40)
    finally:
        other_session.close()

    start, end, _ = resolve_keys_window("last_7d")
    expected = _ledger(db, key.id, start, end)
    assert expected["requests"] == 4
    compact = client.get(_compact_url(key.id)).json()
    assert compact["requests"] == expected["requests"]
    assert Decimal(str(compact["cost"])) == expected["cost"] == Decimal("1.00")
    assert compact["tokens"] == expected["tokens"] == 100

    key.enabled = False  # disabled (not deleted) keys stay readable
    db.commit()
    db.expire_all()
    detail = client.get(_detail_url(key.id), params=WINDOW).json()
    assert detail["key"]["enabled"] is False  # noqa: SIM202 - direct bool assert
    assert detail["requests"]["total"] == 4


# --- unauthorized / invalid filters ----------------------------------------------


def test_unauthorized_malformed_and_missing_key(
    client: TestClient, db: Session, user_factory
) -> None:
    user = user_factory("r6e-unauth@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Owned key")

    client.cookies.clear()
    assert client.get(_compact_url(key.id)).status_code == 401
    assert client.get(_detail_url(key.id), params=WINDOW).status_code == 401
    assert client.get("/api/analytics/api-keys", params=WINDOW).status_code == 401

    _login(client, user["email"])
    assert client.get("/api/v1/keys/not-a-uuid/analytics").status_code == 422
    assert client.get("/api/analytics/api-keys/not-a-uuid", params=WINDOW).status_code == 422
    missing = uuid.uuid4()
    assert client.get(_compact_url(missing)).status_code == 404
    assert client.get(_detail_url(missing), params=WINDOW).status_code == 404
    assert client.get("/api/analytics/platform/export").status_code == 403  # non-admin


def test_invalid_filters_and_presets(client: TestClient, db: Session, user_factory) -> None:
    user = user_factory("r6e-invalid@tollma.ai")
    key = _make_key(db, uuid.UUID(user["id"]), "Filter key")

    # Keys family is fail-closed: unknown/custom presets are 422, never a fallback.
    for preset in ("custom", "banana", ""):
        r = client.get(_compact_url(key.id, preset))
        assert r.status_code == 422, (preset, r.text)

    # Gateway router bounds: preset length, group_by/dataset/format literals.
    r = client.get("/api/analytics/api-keys", params={"preset": "x" * 20})
    assert r.status_code == 422
    r = client.get(
        f"/api/analytics/api-keys/{key.id}/timeseries",
        params={**WINDOW, "group_by": "banana"},
    )
    assert r.status_code == 422
    r = client.get(
        f"/api/analytics/api-keys/{key.id}/export",
        params={**WINDOW, "dataset": "banana", "format": "csv"},
    )
    assert r.status_code == 422
    r = client.get(
        f"/api/analytics/api-keys/{key.id}/export",
        params={**WINDOW, "dataset": "summary", "format": "banana"},
    )
    assert r.status_code == 422
    r = client.get(
        _detail_url(key.id),
        params={"preset": "custom", "start": "2026-13-40", "end": "2026-01-01"},
    )
    assert r.status_code == 422

    # Unknown timezone degrades to UTC math with a 200 (aggregations.py:127).
    r = client.get(_detail_url(key.id), params={"preset": "7d", "timezone": "Mars/Olympus"})
    assert r.status_code == 200, r.text
    assert r.json()["range"]["preset"] == "7d"
