"""Phase 2 routing (2.1/2.2) + budgets (2.5): selector, audit, pools, holds."""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.keys import routing as routing_service
from tollms.core.exceptions import TooManyRequestsError, ValidationError
from tollms.models.api_key import ApiKey
from tollms.models.budgets import BudgetEvent, BudgetHold, BudgetPool
from tollms.models.routing import RoutingDecision
from tollms.services.budgets import holds as hold_engine
from tollms.services.budgets import pools as pool_engine
from tollms.services.gateway import key_policy
from tollms.services.routing import selector as routing_selector
AllowEntry = routing_selector.AllowEntry
CatalogModel = routing_selector.CatalogModel
select_selector = routing_selector.select


def _cat(pid: str, mid: str, **kw) -> CatalogModel:
    base = {"input_price": Decimal("1"), "output_price": Decimal("2"),
            "context_window": 8000, "capabilities": frozenset({"supports_text"})}
    base.update(kw)
    return CatalogModel(provider_id=pid, model_id=mid, **base)


def _key_id(client: TestClient, user_factory) -> tuple[uuid.UUID, uuid.UUID]:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    r = client.get("/api/v1/keys")
    assert r.status_code == 200, r.text
    keys = [k for k in r.json() if k["is_primary"]]
    assert keys, "primary key auto-provisioned on signup"
    return uid, uuid.UUID(keys[0]["id"])


# --- selector determinism ----------------------------------------------------


def test_selector_deterministic_tie_break() -> None:
    catalog = [_cat("p-b", "m"), _cat("p-a", "m"), _cat("p-a", "m2", input_price=Decimal("0.5"))]
    first = select_selector(catalog, strategy="cost")
    second = select_selector(catalog, strategy="cost")
    assert first.selected is not None and second.selected is not None
    assert (first.selected.provider_id, first.selected.model_id) == ("p-a", "m2")
    assert (second.selected.provider_id, second.selected.model_id) == ("p-a", "m2")
    assert [c["model_id"] for c in first.candidates] == [c["model_id"] for c in second.candidates]


def test_selector_order_allow_list_then_capability_then_strategy() -> None:
    catalog = [
        _cat("p", "cheap", capabilities=frozenset()),
        _cat("p", "rich", input_price=Decimal("5"), capabilities=frozenset({"supports_vision"})),
    ]
    allow = [AllowEntry(provider_id="p", model_id="cheap"), AllowEntry(provider_id="p", model_id="rich")]
    result = select_selector(catalog, allow_list=allow, required_capabilities=frozenset({"supports_vision"}),
                    strategy="cost")
    assert result.selected is not None and result.selected.model_id == "rich"
    assert any(e["model_id"] == "cheap" and "missing_capability" in e["reason"] for e in result.excluded)


def test_override_wins_and_is_logged() -> None:
    catalog = [_cat("p", "cheap"), _cat("p", "pricey", input_price=Decimal("9"))]
    allow = [AllowEntry(provider_id="p", model_id="cheap"), AllowEntry(provider_id="p", model_id="pricey")]
    result = select_selector(catalog, allow_list=allow, strategy="cost",
                    override={"provider_id": "p", "model_id": "pricey"})
    assert result.selected is not None and result.selected.model_id == "pricey"
    assert result.override_applied is True
    assert result.reasons["override"]["applied"] is True


def test_override_outside_allow_list_rejected_never_selected() -> None:
    catalog = [_cat("p", "cheap"), _cat("p", "secret")]
    allow = [AllowEntry(provider_id="p", model_id="cheap")]
    result = select_selector(catalog, allow_list=allow,
                    override={"provider_id": "p", "model_id": "secret"})
    assert result.selected is None
    assert result.override_applied is False
    assert any("override_rejected" in e["reason"] for e in result.excluded)


# --- routing API + decision audit --------------------------------------------


def test_routing_config_crud_owner_scoped(client: TestClient, user_factory) -> None:
    _uid, kid = _key_id(client, user_factory)
    r = client.get(f"/api/v1/keys/{kid}/routing")
    assert r.status_code == 200 and r.json() is None
    r = client.patch(f"/api/v1/keys/{kid}/routing",
                     json={"enabled": True, "strategy": "quality", "prefs": {"cost": 0.2}})
    assert r.status_code == 200, r.text
    assert r.json()["strategy"] == "quality" and r.json()["enabled"] is True
    r = client.get(f"/api/v1/keys/{kid}/routing")
    assert r.json()["strategy"] == "quality"

    stranger = user_factory(email="stranger@tollma.ai")
    assert stranger  # second user exists; session is theirs now
    r = client.get(f"/api/v1/keys/{kid}/routing")
    assert r.status_code == 404  # 404-oracle, no existence leak


def test_resolve_route_persists_decision_audit(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    uid, kid = _key_id(client, user_factory)
    p = provider_factory("P1")
    m1 = model_factory(p["id"], model_id="cheap", input_price="1", output_price="2")
    m2 = model_factory(p["id"], model_id="pricey", input_price="9", output_price="9")
    db.execute(
        select(ApiKey).where(ApiKey.id == kid)
    )
    from tollms.api.keys.schemas import ModelPermissionIn
    from tollms.api.keys import service as key_service

    key_service.put_model_permissions(
        db, kid,
        [ModelPermissionIn(provider_id=uuid.UUID(p["id"]), model_id=uuid.UUID(m1["id"])),
         ModelPermissionIn(provider_id=uuid.UUID(p["id"]), model_id=uuid.UUID(m2["id"]))],
        uid,
    )
    client.patch(f"/api/v1/keys/{kid}/routing", json={"enabled": True, "strategy": "cost"})
    selected, decision = routing_service.resolve_route(
        db, kid, uid, request_id="req-audit-1",
        override={"provider_id": p["id"], "model_id": m2["id"]},
    )
    assert selected is not None and selected.model_id == m2["id"]
    row = db.scalar(select(RoutingDecision).where(RoutingDecision.request_id == "req-audit-1"))
    assert row is not None and row.selected_model == m2["id"]
    assert row.strategy == "cost" and row.override == {"provider_id": p["id"], "model_id": m2["id"]}
    assert len(row.candidates) == 2 and row.api_key_id == kid

    # unauthorized override: a key scoped to m1/m2 only rejects "other".
    # (the primary auto-syncs every created model, so use a scoped key here.)
    other = model_factory(p["id"], model_id="other")
    scoped = client.post(
        "/api/v1/keys",
        json={"name": "scoped", "model_permissions": [
            {"provider_id": p["id"], "model_id": m1["id"]},
            {"provider_id": p["id"], "model_id": m2["id"]},
        ]},
    )
    assert scoped.status_code == 201, scoped.text
    scoped_id = uuid.UUID(scoped.json()["key"]["id"])
    client.patch(f"/api/v1/keys/{scoped_id}/routing", json={"enabled": True, "strategy": "cost"})
    selected2, _ = routing_service.resolve_route(
        db, scoped_id, uid, request_id="req-audit-3",
        override={"provider_id": p["id"], "model_id": other["id"]},
    )
    assert selected2 is None
    row2 = db.scalar(select(RoutingDecision).where(RoutingDecision.request_id == "req-audit-3"))
    assert row2 is not None and row2.selected_model is None and row2.api_key_id == scoped_id
    assert any("override_rejected" in e["reason"] for e in row2.excluded)


def test_routing_decisions_endpoint_lists_audit(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    """GET decisions exposes the audit trail (covers the decisions read path)."""
    uid, kid = _key_id(client, user_factory)
    p = provider_factory("PD")
    m1 = model_factory(p["id"], model_id="cheap")
    from tollms.api.keys import service as key_service
    from tollms.api.keys.schemas import ModelPermissionIn as _PermIn

    key_service.put_model_permissions(
        db, kid,
        [_PermIn(provider_id=uuid.UUID(p["id"]), model_id=uuid.UUID(m1["id"]))],
        uid,
    )
    client.patch(f"/api/v1/keys/{kid}/routing", json={"enabled": True, "strategy": "cost"})
    routing_service.resolve_route(db, kid, uid, request_id="dec-ep-1")
    r = client.get(f"/api/v1/keys/{kid}/routing/decisions")
    assert r.status_code == 200, r.text
    assert any(d["request_id"] == "dec-ep-1" for d in r.json())


def test_resolve_route_unknown_capability_fails_closed(
    client: TestClient, db: Session, user_factory,
) -> None:
    uid, kid = _key_id(client, user_factory)
    with pytest.raises(ValidationError):
        routing_service.resolve_route(db, kid, uid, required_capabilities=("supports_telepathy",))


# --- budget pools: CRUD + breach 429 + event ---------------------------------


def _provider_model(client, db, user_factory, provider_factory, model_factory):
    _uid, kid = _key_id(client, user_factory)
    p = provider_factory("PB")
    m = model_factory(p["id"])
    key = db.scalar(select(ApiKey).where(ApiKey.id == kid))
    ctx = key_policy.chat_key_context(db, key)
    return ctx, p, m


def test_pool_crud_and_events_endpoint(client: TestClient, user_factory) -> None:
    user = user_factory()
    uid = user["id"]
    r = client.post("/api/v1/budgets/pools",
                    json={"scope_type": "user", "scope_id": uid, "limit_usd": "10.00"})
    assert r.status_code == 201, r.text
    pool_id = r.json()["id"]
    assert r.json()["balance_micros"] == 10_000_000
    r = client.get("/api/v1/budgets/pools")
    assert r.status_code == 200 and len(r.json()) == 1
    r = client.patch(f"/api/v1/budgets/pools/{pool_id}", json={"limit_usd": "20.00"})
    assert r.status_code == 200 and r.json()["limit_usd"] == "20.00"
    r = client.get(f"/api/v1/budgets/pools/{pool_id}/events")
    assert r.status_code == 200 and r.json() == []
    r = client.delete(f"/api/v1/budgets/pools/{pool_id}")
    assert r.status_code == 204
    r = client.get(f"/api/v1/budgets/pools/{pool_id}")
    assert r.status_code == 404


def test_pool_scope_oracle_and_agent_rejected(client: TestClient, user_factory) -> None:
    user_factory()
    stranger = user_factory(email="other@tollma.ai")
    r = client.post("/api/v1/budgets/pools",
                    json={"scope_type": "user", "scope_id": str(uuid.uuid4()), "limit_usd": "5"})
    assert r.status_code == 404  # foreign user scope: no oracle leak
    r = client.post("/api/v1/budgets/pools",
                    json={"scope_type": "agent", "scope_id": stranger["id"], "limit_usd": "5"})
    assert r.status_code == 422  # agents land in P4


def test_pool_breach_429_and_event_row(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel

    _uid, kid = _key_id(client, user_factory)
    p = provider_factory("PC")
    m = model_factory(p["id"])
    db.add(BudgetPool(scope_type="key", scope_id=kid, window="rolling",
                      limit_usd=Decimal("0.01"), notify_at_pct=80))
    db.commit()
    key = db.scalar(select(ApiKey).where(ApiKey.id == kid))
    ctx = key_policy.chat_key_context(db, key)
    provider = db.scalar(select(Provider).where(Provider.id == uuid.UUID(p["id"])))
    model = db.scalar(select(AIModel).where(AIModel.id == uuid.UUID(m["id"])))
    with pytest.raises(TooManyRequestsError):
        key_policy.enforce_chat_policy(
            db, ctx, provider, model, 10, Decimal("5.00"), "req-breach-1", None, None,
        )
    pool = db.scalar(select(BudgetPool).where(BudgetPool.scope_type == "key"))
    events = list(db.scalars(select(BudgetEvent).where(BudgetEvent.pool_id == pool.id)))
    assert len(events) == 1 and events[0].kind == "threshold_exceeded"
    r = client.get(f"/api/v1/budgets/pools/{pool.id}/events")
    assert r.status_code == 200 and r.json()[0]["kind"] == "threshold_exceeded"


# --- holds: settle/refund/expire + kill-mid-request --------------------------


def test_hold_settle_refund_expire(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    uid, kid = _key_id(client, user_factory)
    p = provider_factory("PH")
    _m = model_factory(p["id"])
    hold = hold_engine.create_hold(
        db, scope_type="key", scope_id=kid, amount_usd=Decimal("1.50"), api_key_id=kid,
    )
    assert hold.status == "held" and hold.amount_micros == 1_500_000
    assert pool_engine.holds_spent_micros(db, "key", kid) == 1_500_000

    settled = hold_engine.settle_hold(db, hold.id)
    assert settled is not None and settled.status == "settled"
    # settling twice is a no-op
    assert hold_engine.settle_hold(db, hold.id).status == "settled"
    # Settled holds are audit-only: excluded from spend (their actuals land
    # in the ledgers), but the row is retained.
    assert pool_engine.holds_spent_micros(db, "key", kid) == 0
    assert db.get(BudgetHold, hold.id) is not None

    hold2 = hold_engine.create_hold(
        db, scope_type="key", scope_id=kid, amount_usd=Decimal("0.50"), api_key_id=kid,
    )
    refunded = hold_engine.refund_hold(db, hold2.id)
    assert refunded is not None and refunded.status == "refunded"
    assert pool_engine.holds_spent_micros(db, "key", kid) == 0  # open holds only

    stale = hold_engine.create_hold(
        db, scope_type="user", scope_id=uid, amount_usd=Decimal("2.00"), ttl_seconds=1,
    )
    stale.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db.commit()
    assert hold_engine.reconcile_expired(db) == 1
    assert db.get(BudgetHold, stale.id).status == "expired"
    assert pool_engine.holds_spent_micros(db, "user", uid) == 0
    assert hold_engine.reconcile_expired(db) == 0  # idempotent


def test_hold_validation(db: Session) -> None:
    with pytest.raises(ValidationError):
        hold_engine.create_hold(db, scope_type="nope", scope_id=uuid.uuid4(), amount_usd="1")
    with pytest.raises(ValidationError):
        hold_engine.create_hold(db, scope_type="user", scope_id=uuid.uuid4(), amount_usd="0")


def test_pool_spend_excludes_settled_and_filters_window(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Spend = ledger actuals in-window + OPEN holds: settled holds never
    double-count, and calendar_month pools ignore out-of-window rows."""
    from tollms.models.accounting import UsageLedger

    _uid, kid = _key_id(client, user_factory)
    pool = BudgetPool(scope_type="key", scope_id=kid, window="calendar_month",
                      limit_usd=Decimal("100.00"), notify_at_pct=80)
    db.add(pool)
    db.commit()

    hold = hold_engine.create_hold(
        db, scope_type="key", scope_id=kid, amount_usd=Decimal("1.00"), api_key_id=kid,
    )
    assert pool_engine.pool_spent_micros(db, pool) == 1_000_000
    hold_engine.settle_hold(db, hold.id)
    # Settled: audit row retained, spend back to zero until ledger actuals land.
    assert pool_engine.pool_spent_micros(db, pool) == 0
    # Canonical ledger actuals count exactly once (no double-count with the
    # settled hold). Phase 3: pool spend reads usage_ledger, not projections.
    db.add(UsageLedger(request_id="req-ledger-1", source="public", api_key_id=kid,
                       endpoint="chat", status="success", total_cost=Decimal("2.00")))
    db.commit()
    assert pool_engine.pool_spent_micros(db, pool) == 2_000_000

    # Out-of-window rows are ignored by calendar_month pools...
    last_month = datetime.now(timezone.utc).replace(day=1) - timedelta(days=1)
    stale_hold = hold_engine.create_hold(
        db, scope_type="key", scope_id=kid, amount_usd=Decimal("5.00"), api_key_id=kid,
    )
    stale_hold.created_at = last_month
    db.add(UsageLedger(request_id="req-ledger-0", source="public", api_key_id=kid,
                       endpoint="chat", status="success", total_cost=Decimal("7.00"),
                       created_at=last_month))
    db.commit()
    assert pool_engine.pool_spent_micros(db, pool) == 2_000_000
    # ...but rolling pools sum all-time.
    rolling = BudgetPool(scope_type="key", scope_id=kid, window="rolling",
                         limit_usd=Decimal("100.00"), notify_at_pct=80)
    db.add(rolling)
    db.commit()
    assert pool_engine.pool_spent_micros(db, rolling) == 2_000_000 + 7_000_000 + 5_000_000


def test_kill_mid_request_balances_to_zero(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    """Crash between acquire and settle: reconciler expires the hold and the
    pool balance returns to the full limit (Valkey counters heal by TTL)."""
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel

    uid, kid = _key_id(client, user_factory)
    p = provider_factory("PK")
    m = model_factory(p["id"])
    pool = BudgetPool(scope_type="key", scope_id=kid, window="rolling",
                      limit_usd=Decimal("100.00"), notify_at_pct=80)
    db.add(pool)
    db.commit()
    assert pool_engine.pool_balance_micros(db, pool) == 100_000_000

    key = db.scalar(select(ApiKey).where(ApiKey.id == kid))
    ctx = key_policy.chat_key_context(db, key)
    provider = db.scalar(select(Provider).where(Provider.id == uuid.UUID(p["id"])))
    model = db.scalar(select(AIModel).where(AIModel.id == uuid.UUID(m["id"])))
    hold = hold_engine.acquire(
        db, ctx, provider, model, scope_type="key", scope_id=kid,
        estimated_tokens=100, estimated_cost=Decimal("3.25"),
        request_id="req-kill-1", client_ip=None, ttl_seconds=1,
    )
    assert pool_engine.pool_balance_micros(db, pool) == 100_000_000 - 3_250_000
    # ... process dies here: no settle/refund, reservation never reconciled ...
    hold.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db.commit()
    assert hold_engine.reconcile_expired(db) == 1
    assert pool_engine.pool_balance_micros(db, pool) == 100_000_000


def test_routing_write_path_oracle_and_bad_strategy(client: TestClient, user_factory) -> None:
    """Write path leaks nothing (stranger PATCH 404s); unknown strategy 422s."""
    _uid, kid = _key_id(client, user_factory)
    r = client.patch(f"/api/v1/keys/{kid}/routing",
                     json={"enabled": True, "strategy": "telepathy"})
    assert r.status_code == 422
    user_factory(email="stranger2@tollma.ai")
    r = client.patch(f"/api/v1/keys/{kid}/routing",
                     json={"enabled": True, "strategy": "cost"})
    assert r.status_code == 404  # 404-oracle on writes too


def test_pool_read_write_oracle_for_stranger(client: TestClient, user_factory) -> None:
    """Every pool read/write 404s for a stranger; their list stays empty."""
    user = user_factory()
    r = client.post("/api/v1/budgets/pools",
                    json={"scope_type": "user", "scope_id": user["id"], "limit_usd": "10.00"})
    assert r.status_code == 201, r.text
    pool_id = r.json()["id"]
    user_factory(email="poolstranger@tollma.ai")
    assert client.get(f"/api/v1/budgets/pools/{pool_id}").status_code == 404
    assert client.patch(f"/api/v1/budgets/pools/{pool_id}",
                        json={"limit_usd": "99"}).status_code == 404
    assert client.get(f"/api/v1/budgets/pools/{pool_id}/events").status_code == 404
    assert client.delete(f"/api/v1/budgets/pools/{pool_id}").status_code == 404
    assert client.get("/api/v1/budgets/pools").json() == []


def test_pool_duplicate_scope_window_rejected(client: TestClient, user_factory) -> None:
    """One pool per scope+window: the second create 422s."""
    user = user_factory()
    payload = {"scope_type": "user", "scope_id": user["id"], "limit_usd": "10.00"}
    assert client.post("/api/v1/budgets/pools", json=payload).status_code == 201
    assert client.post("/api/v1/budgets/pools", json=payload).status_code == 422


# --- Stage 8 H3: org pool writes require Budgets.Update (404-oracle) --------

def _s8_client(tag: str) -> TestClient:
    c = TestClient(__import__("apps.platform_app.main", fromlist=["app"]).app)
    email = f"s8h3-{tag}-{uuid.uuid4().hex[:8]}@tollma.ai"
    r = c.post("/auth/signup", json={"email": email, "password": "Password123",
                                     "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        assert c.get("/auth/verify", params={"token": token}).status_code == 200
    return c


def test_org_pool_write_gate_perm_not_membership(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Org pools: plain members read but cannot write; Budgets.Update can."""
    from tollms.models.organization import Invitation

    user_factory()
    org = client.post("/api/v1/orgs", json={"name": "Pool Org"}).json()
    oid = org["id"]

    member = _s8_client("member")
    mem_email = member.get("/auth/me").json()["email"]
    inv = client.post(f"/api/v1/orgs/{oid}/invitations",
                      json={"email": mem_email, "set_ids": []})
    assert inv.status_code == 201, inv.text
    inv_row = db.get(Invitation, uuid.UUID(inv.json()["id"]))
    assert member.post(
        f"/api/v1/orgs/invitations/by-token/{inv_row.token}/accept"
    ).status_code == 200

    # Root creates; plain member reads fine but writes 404.
    r = client.post("/api/v1/budgets/pools",
                    json={"scope_type": "org", "scope_id": oid,
                          "limit_usd": "10.00"})
    assert r.status_code == 201, r.text
    pool_id = r.json()["id"]
    assert member.get("/api/v1/budgets/pools").status_code == 200
    assert member.get(f"/api/v1/budgets/pools/{pool_id}").status_code == 200
    assert member.get(
        f"/api/v1/budgets/pools/{pool_id}/events").status_code == 200
    assert member.post("/api/v1/budgets/pools",
                       json={"scope_type": "org", "scope_id": oid,
                             "window": "calendar_month",
                             "limit_usd": "5.00"}).status_code == 404
    assert member.patch(f"/api/v1/budgets/pools/{pool_id}",
                        json={"limit_usd": "99"}).status_code == 404
    assert member.delete(
        f"/api/v1/budgets/pools/{pool_id}").status_code == 404

    # Strangers still get the oracle on reads too.
    stranger = _s8_client("outsider")
    assert stranger.get(f"/api/v1/budgets/pools/{pool_id}").status_code == 404

    # Granting Budgets.Update (+Read prerequisite) opens writes.
    budget_set = client.post(
        f"/api/v1/orgs/{oid}/sets",
        json={"name": "BudgetEditors",
              "permissions": ["Budgets.Read", "Budgets.Update"]})
    assert budget_set.status_code == 201, budget_set.text
    mem_id = member.get("/auth/me").json()["id"]
    assign = client.post(f"/api/v1/orgs/{oid}/members/{mem_id}/sets",
                         json={"set_ids": [budget_set.json()["id"]]})
    assert assign.status_code == 200, assign.text
    assert member.patch(f"/api/v1/budgets/pools/{pool_id}",
                        json={"limit_usd": "42"}).status_code == 200
    assert member.delete(
        f"/api/v1/budgets/pools/{pool_id}").status_code == 204
