"""Part 8 PLATFORM-GAPS: provider-policy registry follow-ups.

Existing `tests/test_governance_policies.py` pins seed content, global-write
perms, update-freshness + delete, org member/stranger visibility and the stale
view. This file pins the registry gaps:

* seed is idempotent (same row identities across reads, no duplicates);
* deleting a seeded global policy is durable (no silent resurrection);
* org-scope duplicate (key, org) is a 409;
* review-cadence bounds are enforced on create AND update;
* a reviewed policy leaves the stale view; re-deleting keeps it gone.
"""

import uuid
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import tollms.models.governance  # noqa: F401 — register tables
from tollms.api.governance.router import router as _gov_router  # noqa: F401 — keep import parity
from apps.platform_app.main import app

if not any(
    getattr(r, "path", None) == "/api/v1/governance/provider-policies"
    for r in app.routes
):
    app.include_router(_gov_router)

G = "/api/v1/governance/provider-policies"


def _promote(db: Session, user_id: str) -> None:
    from tollms.models.user import PlatformRole, User

    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def test_seed_idempotent_same_identities(client: TestClient, user_factory) -> None:
    user_factory()
    first = {r["provider_key"]: r["id"] for r in client.get(G).json()}
    assert len(first) == 6
    second = {r["provider_key"]: r["id"] for r in client.get(G).json()}
    assert first == second


def test_deleted_seed_policy_stays_deleted(client: TestClient, db: Session, user_factory) -> None:
    me = user_factory()
    _promote(db, me["id"])
    pid = next(r["id"] for r in client.get(G).json() if r["provider_key"] == "CUSTOM")
    assert client.delete(f"{G}/{pid}").status_code == 204
    assert client.get(f"{G}/{pid}").status_code == 404
    # A subsequent list (which re-runs the seed) must NOT resurrect the row:
    # the admin's delete is an explicit curation decision.
    keys = [r["provider_key"] for r in client.get(G).json()]
    assert "CUSTOM" not in keys
    assert len(keys) == 5
    stale_keys = [r["provider_key"] for r in client.get(f"{G}/stale").json()]
    assert "CUSTOM" not in stale_keys


def test_org_duplicate_key_409(client: TestClient, db: Session, user_factory) -> None:
    me = user_factory()
    _promote(db, me["id"])
    oid = client.post("/api/v1/orgs", json={"name": "Dup Pol Org"}).json()["id"]
    body = {"provider_key": "OPENAI", "display_name": "Org OpenAI",
            "scope": "organization", "org_id": oid}
    assert client.post(G, json=body).status_code == 201
    assert client.post(G, json=body).status_code == 409


def test_review_cadence_bounds_create_and_update(client: TestClient, db: Session, user_factory) -> None:
    me = user_factory()
    _promote(db, me["id"])
    base = {"provider_key": "NEWPROV", "display_name": "New",
            "scope": "global", "training_on_inputs": "unknown"}
    assert client.post(G, json={**base, "review_cadence_days": 0}).status_code == 422
    assert client.post(G, json={**base, "review_cadence_days": 731}).status_code == 422
    pid = next(r["id"] for r in client.get(G).json() if r["provider_key"] == "GEMINI")
    assert client.patch(f"{G}/{pid}", json={"review_cadence_days": 0}).status_code == 422
    assert client.patch(f"{G}/{pid}", json={"review_cadence_days": -5}).status_code == 422


def test_reviewed_policy_leaves_stale_view(client: TestClient, db: Session, user_factory) -> None:
    me = user_factory()
    _promote(db, me["id"])
    pid = next(r["id"] for r in client.get(G).json() if r["provider_key"] == "ANTHROPIC_MESSAGES")
    assert any(r["id"] == pid for r in client.get(f"{G}/stale").json())
    r = client.patch(f"{G}/{pid}", json={"last_reviewed_at": date.today().isoformat()})
    assert r.status_code == 200, r.text
    assert r.json()["stale"] is False
    assert all(p["id"] != pid for p in client.get(f"{G}/stale").json())


def test_member_sees_global_and_own_org_only(client: TestClient, db: Session, user_factory) -> None:
    from tollms.models.organization import Membership, MembershipState

    admin = user_factory(email="p2-gov-admin@tollma.ai")
    _promote(db, admin["id"])
    org_a = client.post("/api/v1/orgs", json={"name": "Gov Org A"}).json()["id"]
    org_b = client.post("/api/v1/orgs", json={"name": "Gov Org B"}).json()["id"]
    for oid in (org_a, org_b):
        r = client.post(G, json={"provider_key": "OPENAI", "display_name": f"Org {oid[:4]}",
                                 "scope": "organization", "org_id": oid})
        assert r.status_code == 201, r.text
    pid_a = next(p["id"] for p in client.get(G).json()
                 if p["scope"] == "organization" and p["org_id"] == org_a)

    member = TestClient(app)
    r = member.post("/auth/signup", json={"email": "p2-gov-member@tollma.ai",
                                          "password": "Password123", "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        assert member.get("/auth/verify", params={"token": token}).status_code == 200
    member_id = member.get("/auth/me").json()["id"]
    db.add(Membership(org_id=uuid.UUID(org_a), user_id=uuid.UUID(member_id),
                      state=MembershipState.ACTIVE.value))
    db.commit()

    visible = member.get(G).json()
    assert any(p["id"] == pid_a for p in visible)  # own org row visible
    assert all(p["org_id"] != org_b for p in visible)  # other org row hidden
    assert any(p["scope"] == "global" for p in visible)  # globals visible
    assert member.get(f"{G}/{pid_a}").status_code == 200
