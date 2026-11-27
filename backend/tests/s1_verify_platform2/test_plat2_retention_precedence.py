"""Part 8 PLATFORM-GAPS: retention precedence follow-ups.

Existing `tests/test_privacy_retention.py` pins personal CRUD, forever-null,
category validation, zero-retention helper, org-member write + stranger 404,
and org zero short-circuit. This file pins the F9 precedence contract that
was only documented in docstrings (`resolve_retention`):

* most-restrictive TTL wins regardless of which scope holds it
  (personal 365 + org 30 -> 30 AND personal 30 + org 365 -> 30);
* a member with no org policy falls back to the personal policy;
* zero_retention at EITHER scope short-circuits the other scope's TTL;
* retention updates bump the version (optimistic-concurrency signal);
* a forever personal policy (NULL days) still yields to an org TTL.
"""

import uuid

import tollms.models.privacy  # noqa: F401 — register tables before create_all
from tollms.api.privacy import service as privacy_service
from tests.test_privacy_helpers import privacy_client


def _uid(user: dict) -> uuid.UUID:
    return uuid.UUID(user["id"])


def _org(client, name: str) -> str:
    r = client.post("/api/v1/orgs", json={"name": name})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def test_most_restrictive_ttl_wins_both_directions(client, db, user_factory):
    user = user_factory("p2-ret-min@tollma.ai")
    uid = _uid(user)
    pc = privacy_client(db, uid)
    oid = _org(client, "Min Wins Org")

    pc.put("/api/v1/privacy/retention",
           json={"data_category": "prompt_logs", "retention_days": 365})
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "prompt_logs", "retention_days": 30, "org_id": oid})
    assert privacy_service.resolve_retention(db, uid, "prompt_logs", uuid.UUID(oid)) == (30, False)

    # Flip: the personal policy is now the stricter one — it must still win.
    # Same category upsert keeps one row per scope.
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "messages", "retention_days": 30})
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "messages", "retention_days": 365, "org_id": oid})
    assert privacy_service.resolve_retention(db, uid, "messages", uuid.UUID(oid)) == (30, False)


def test_member_without_org_policy_falls_back_to_personal(client, db, user_factory):
    user = user_factory("p2-ret-fb@tollma.ai")
    uid = _uid(user)
    pc = privacy_client(db, uid)
    oid = _org(client, "Fallback Org")
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "attachments", "retention_days": 90})
    assert privacy_service.resolve_retention(db, uid, "attachments", uuid.UUID(oid)) == (90, False)


def test_zero_retention_either_scope_short_circuits(client, db, user_factory):
    user = user_factory("p2-ret-zero@tollma.ai")
    uid = _uid(user)
    pc = privacy_client(db, uid)
    oid = _org(client, "Zero Either Org")
    # Personal zero beats an org TTL.
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "guardrail_triggers", "retention_days": 365, "org_id": oid})
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "guardrail_triggers", "zero_retention": True})
    assert privacy_service.resolve_retention(db, uid, "guardrail_triggers", uuid.UUID(oid)) == (None, True)
    # And org zero beats a personal TTL.
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "request_logs", "retention_days": 90})
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "request_logs", "zero_retention": True, "org_id": oid})
    assert privacy_service.resolve_retention(db, uid, "request_logs", uuid.UUID(oid)) == (None, True)
    assert privacy_service.is_zero_retention(db, uid, uuid.UUID(oid), "request_logs") is True
    assert privacy_service.is_zero_retention(db, uid, uuid.UUID(oid), "guardrail_triggers") is True


def test_retention_update_bumps_version(client, db, user_factory):
    user = user_factory("p2-ret-ver@tollma.ai")
    pc = privacy_client(db, _uid(user))
    first = pc.put("/api/v1/privacy/retention",
                   json={"data_category": "conversations", "retention_days": 90}).json()
    assert first["version"] == 1
    second = pc.put("/api/v1/privacy/retention",
                    json={"data_category": "conversations", "retention_days": 30}).json()
    assert second["id"] == first["id"]
    assert second["version"] == 2
    assert second["retention_days"] == 30


def test_forever_personal_yields_to_org_ttl(client, db, user_factory):
    user = user_factory("p2-ret-forever@tollma.ai")
    uid = _uid(user)
    pc = privacy_client(db, uid)
    oid = _org(client, "Forever Org")
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "api_request_logs", "retention_days": None})
    assert privacy_service.resolve_retention(db, uid, "api_request_logs") == (None, False)
    pc.put("/api/v1/privacy/retention",
           json={"data_category": "api_request_logs", "retention_days": 30, "org_id": oid})
    assert privacy_service.resolve_retention(db, uid, "api_request_logs", uuid.UUID(oid)) == (30, False)


def test_personal_policies_never_leak_across_users(client, db, user_factory):
    a = user_factory("p2-ret-a@tollma.ai")
    b = user_factory("p2-ret-b@tollma.ai")
    pa = privacy_client(db, _uid(a))
    pa.put("/api/v1/privacy/retention",
           json={"data_category": "messages", "retention_days": 45})
    rows_b = privacy_client(db, _uid(b)).get("/api/v1/privacy/retention").json()
    assert all(r["data_category"] != "messages" for r in rows_b)
    assert privacy_service.resolve_retention(db, _uid(b), "messages") == (None, False)
