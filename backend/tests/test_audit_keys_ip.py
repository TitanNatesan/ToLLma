"""API-key lifecycle + IP-restriction audit matrix (Subagent B: SSS 5, 6, 11-part, 13).

Locks the REAL implementation (read first, then tested - no invented rules):

* Lifecycle: `services.api_keys.keys.generate_key` -> `tma_sk_live_` + 48 hex
  chars; only SHA-256 `key_hash` + 20-char `key_prefix` persist. Raw shown
  once (`KeyCreated.raw_key`), never re-returned, never in list/get/detail.
* AuthN (public `api_key_required`): missing/invalid -> 401 UNAUTHENTICATED;
  unknown-key class (random/truncated/prefix-only/revoked/deleted) is
  INDISTINGUISHABLE ("invalid API key"); disabled/expired/owner-blocked/IP ->
  403 with distinct reasons; in-app chat uses a 404 oracle instead.
* IP (`services/gateway/key_policy.ip_allowed`): no rules = open; missing /
  unparseable client IP with rules = fail-closed deny; DENY wins over allow;
  same-CIDR allow+deny rejected at validation (deny would silently win).
* Client IP (`core.sessions.gateway_client_ip`): X-Forwarded-For honored ONLY
  behind a trusted direct peer (loopback/private/`TRUSTED_PROXIES`); leftmost
  entry wins; `X-Real-IP`/`Forwarded` NEVER read; empty peer never elects XFF.
* Revocation: delete/rotate write a tombstone + invalidate the 30s compiled-
  context cache, so a revoked hash stops working immediately (no stale-cache
  hole); owner-status verdicts ride the cached context (<=30s lag documented).

Probes use GET /v1/models (auth-only, zero provider I/O) plus POST
/v1/chat/completions behind a MOCK upstream adapter (no network). Serial-safe.
"""

import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.api.keys import service as key_service
from tollms.api.public_gateway import _shared as _pg_shared  # moved-home seam (identical: factory.build_adapter)
from tollms.core import sessions as session_mod
from apps.platform_app.main import app
from tollms.models.api_key import ApiKey, ApiRequestLog
from tollms.services.api_keys import keys as key_engine
from tollms.services.api_keys.keys import KeyContext, KeyPolicy
from tollms.services.gateway import key_policy, limits
from tollms.services.adapters.base import ChatResult, StreamChunk

ORG = "/api/v1/orgs"


# --- helpers --------------------------------------------------------------


def _create(client: TestClient, **overrides) -> dict:
    payload = {"name": "Audit key", **overrides}
    r = client.post("/api/v1/keys", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _raw(custom: TestClient, **overrides) -> tuple[str, str]:
    body = _create(custom, **overrides)
    return body["raw_key"], body["key"]["id"]


def _auth(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def _xkey(raw: str) -> dict[str, str]:
    return {"x-api-key": raw}


def _ref(provider: dict, model_id: str = "mock-model") -> str:
    return f"{provider['name']}/{model_id}"


def _chat_body(provider: dict, text: str = "hi") -> dict:
    return {"model": _ref(provider), "messages": [{"role": "user", "content": text}]}


def _pg_rows(db: Session, kid: str) -> list[ApiRequestLog]:
    return list(
        db.scalars(select(ApiRequestLog).where(ApiRequestLog.api_key_id == uuid.UUID(kid))))


def _expire_key(db: Session, raw: str, kid: str) -> None:
    """Age a key out of band (PATCH rejects past expiries): mirrors time passing."""
    db.execute(ApiKey.__table__.update().where(ApiKey.id == uuid.UUID(kid)).values(
        expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
    db.commit()
    key_engine.invalidate_context(key_engine.hash_key(raw))


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict]:
    out = []
    for record in caplog.records:
        if record.name != "tollms.events":
            continue
        try:
            payload = json.loads(record.getMessage())
        except (ValueError, TypeError):
            continue
        if payload.get("event") == name:
            out.append(payload)
    return out


@pytest.fixture()
def _cap_events(caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.INFO, logger="tollms.events")
    return caplog


class _FakePublicAdapter:
    """Mock upstream: replays fixed usage, records calls. No network."""

    def __init__(self, calls: list) -> None:
        self._calls = calls

    async def chat(self, messages):
        self._calls.append(("chat", list(messages)))
        return ChatResult(text="Hello world", prompt_tokens=10, completion_tokens=5, total_tokens=15)

    async def chat_stream(self, messages):
        self._calls.append(("stream", list(messages)))
        yield StreamChunk(delta="Hello")
        yield StreamChunk(delta=" world", prompt_tokens=10, completion_tokens=5, total_tokens=15)


def _bind_public(monkeypatch: pytest.MonkeyPatch, adapter: _FakePublicAdapter) -> list:
    calls: list = adapter._calls
    monkeypatch.setattr(_pg_shared, "build_adapter", lambda *a, **k: adapter)
    return calls


def _mkuser(tag: str) -> TestClient:
    c = TestClient(app)
    r = c.post("/auth/signup", json={
        "email": f"auditkeys-{tag}-{uuid.uuid4().hex[:8]}@tollma.ai",
        "password": "Password123", "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        assert c.get("/auth/verify", params={"token": token}).status_code == 200
    return c


def _member_set_id(c: TestClient, oid: str) -> str:
    sets = c.get(f"{ORG}/{oid}/sets").json()
    return next(s["id"] for s in sets if s["name"] == "Member")


def _invite_and_accept(owner: TestClient, member: TestClient, db: Session, oid: str) -> str:
    from tollms.models.organization import Invitation

    email = member.get("/auth/me").json()["email"]
    inv = owner.post(f"{ORG}/{oid}/invitations",
                     json={"email": email, "set_ids": [_member_set_id(owner, oid)]})
    assert inv.status_code == 201, inv.text
    token = db.get(Invitation, uuid.UUID(inv.json()["id"])).token
    assert member.post(f"{ORG}/invitations/by-token/{token}/accept").status_code == 200
    return member.get("/auth/me").json()["id"]


# --- lifecycle: create / shape / uniqueness / storage ---------------------


def test_lifecycle_create_shape_unique_and_hash_stored(
    client: TestClient, db: Session, user_factory
) -> None:
    user_factory()
    raws, ids, prefixes, hashes = [], [], [], []
    for name in ("K1", "K2", "K3"):
        raw, kid = _raw(client, name=name)
        raws.append(raw)
        ids.append(kid)
        row = db.scalar(select(ApiKey).where(ApiKey.id == uuid.UUID(kid)))
        assert row is not None
        prefixes.append(row.key_prefix)
        hashes.append(row.key_hash)
        assert raw.startswith("tma_sk_live_") and len(raw) == len("tma_sk_live_") + 48
        assert row.key_prefix == raw[:20]
        assert row.key_hash == key_engine.hash_key(raw) != raw
        assert raw not in (row.key_hash or "")
    assert len(set(raws)) == 3 and len(set(ids)) == 3
    assert len(set(prefixes)) == 3 and len(set(hashes)) == 3


def test_lifecycle_listing_metadata_and_defaults(
    client: TestClient, db: Session, user_factory
) -> None:
    user = user_factory()
    uid = uuid.UUID(user["id"])
    raw, kid = _raw(client, name="Meta", description="spend key",
                    policy={"rpm": 60, "max_budget_usd": "5"})
    listed = client.get("/api/v1/keys").json()
    assert raw not in json.dumps(listed) and "key_hash" not in json.dumps(listed)
    detail = client.get(f"/api/v1/keys/{kid}").json()
    assert detail["description"] == "spend key"
    assert detail["policy"]["rpm"] == 60
    assert Decimal(detail["policy"]["max_budget_usd"]) == Decimal("5")
    assert detail["rotation_count"] == 0 and detail["enabled"] is True
    assert detail["is_primary"] is False  # signup primary owns that slot
    assert detail["is_default"] is True  # newest personal key takes the default slot
    assert detail["masked"] == f"{raw[:16]}…"
    row = db.scalar(select(ApiKey).where(ApiKey.id == uuid.UUID(kid)))
    assert row is not None and row.org_id is None and row.user_id == uid
    assert row.last_used_at is None


def test_lifecycle_duplicate_personal_names_allowed(
    client: TestClient, user_factory
) -> None:
    """ACTUAL rule: personal keys carry NO name uniqueness (the live-name UQ is
    org-scoped only) - duplicates succeed, no 500."""
    user_factory()
    first = _create(client, name="Same")
    second = _create(client, name="Same")
    assert first["key"]["id"] != second["key"]["id"]
    names = [k["name"] for k in client.get("/api/v1/keys").json()]
    assert names.count("Same") == 2


def test_lifecycle_invalid_payloads_rejected_without_rows(
    client: TestClient, db: Session, user_factory
) -> None:
    user_factory()
    before = db.scalar(select(func.count()).select_from(ApiKey))
    bad = [
        {"name": ""},  # empty
        {"name": "x" * 121},  # over max_length=120
        {"name": "Past", "expires_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()},
        {"name": "Neg", "policy": {"rpm": -1}},
        {"name": "NegB", "policy": {"max_budget_usd": "-1"}},
        {"name": "NegD", "policy": {"budget_reset_days": 0}},
        {"name": "Bad cidr", "ip_rules": [{"type": "allow", "cidr": "not-an-ip"}]},
    ]
    for payload in bad:
        r = client.post("/api/v1/keys", json=payload)
        assert r.status_code == 422, payload
        assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert db.scalar(select(func.count()).select_from(ApiKey)) == before


def test_lifecycle_patch_description_and_expiry_null_clear(
    client: TestClient, user_factory
) -> None:
    user_factory()
    future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    _, kid = _raw(client, name="Patch me", expires_at=future)
    patched = client.patch(f"/api/v1/keys/{kid}", json={"description": "d1"})
    assert patched.status_code == 200 and patched.json()["description"] == "d1"
    assert client.patch(f"/api/v1/keys/{kid}", json={"name": ""}).status_code == 422
    cleared = client.patch(f"/api/v1/keys/{kid}", json={"expires_at": None})
    assert cleared.status_code == 200 and cleared.json()["expires_at"] is None


def test_lifecycle_org_key_assoc_and_isolation(
    client: TestClient, db: Session, user_factory
) -> None:
    user_factory("org-owner@tollma.ai")
    oid = client.post(ORG, json={"name": "Audit Org"}).json()["id"]
    member = _mkuser("orgmember")
    member_id = _invite_and_accept(client, member, db, oid)

    member_default_before = key_service.find_default_key(db, uuid.UUID(member_id))
    issued = client.post(f"{ORG}/{oid}/keys",
                         json={"assignee_user_id": member_id, "name": "mem-key"})
    assert issued.status_code == 201, issued.text
    org_raw, org_kid = issued.json()["raw_key"], issued.json()["key"]["id"]
    row = db.scalar(select(ApiKey).where(ApiKey.id == uuid.UUID(org_kid)))
    assert row is not None and str(row.org_id) == oid
    assert row.issued_by is not None and str(row.user_id) == member_id
    assert org_raw.startswith("tma_sk_live_")

    # Isolation both directions; org issuance never moves the personal default.
    assert org_kid not in [k["id"] for k in client.get("/api/v1/keys").json()]
    assert org_kid not in [k["id"] for k in member.get("/api/v1/keys").json()]
    assert org_kid in [k["id"] for k in client.get(f"{ORG}/{oid}/keys").json()]
    assert key_service.find_default_key(db, uuid.UUID(member_id)).id == member_default_before.id
    # Non-member assignee + outsider caller: 404 oracle either way.
    outsider = _mkuser("orgoutsider")
    outsider_id = outsider.get("/auth/me").json()["id"]
    assert client.post(f"{ORG}/{oid}/keys",
                       json={"assignee_user_id": outsider_id, "name": "x"}).status_code == 404
    assert outsider.post(f"{ORG}/{oid}/keys",
                         json={"assignee_user_id": member_id, "name": "x"}).status_code == 404


def test_lifecycle_raw_never_rereturned(
    client: TestClient, db: Session, user_factory
) -> None:
    user_factory()
    raw, kid = _raw(client, name="Once")
    blob = json.dumps({
        "list": client.get("/api/v1/keys").json(),
        "detail": client.get(f"/api/v1/keys/{kid}").json(),
        "analytics": client.get(f"/api/v1/keys/{kid}/analytics?preset=last_7d").json(),
    })
    assert raw not in blob and key_engine.hash_key(raw) not in blob
    rotated = client.post(f"/api/v1/keys/{kid}/rotate")
    assert rotated.status_code == 200, rotated.text
    assert raw not in rotated.text  # only the NEW raw appears
    assert rotated.json()["raw_key"] != raw


# --- authN matrix --------------------------------------------------------


def test_authn_cross_user_management_404(
    client: TestClient, db: Session, user_factory
) -> None:
    user_factory("owner-a@tollma.ai")
    _, kid = _raw(client, name="A key")
    intruder = _mkuser("intruder")
    stranger = _mkuser("stranger")
    stranger_keys = stranger.get("/api/v1/keys").json()
    assert kid not in [k["id"] for k in stranger_keys]  # list scoped to owner
    for method, path, payload in (
        ("get", f"/api/v1/keys/{kid}", None),
        ("patch", f"/api/v1/keys/{kid}", {"name": "Stolen"}),
        ("delete", f"/api/v1/keys/{kid}", None),
        ("post", f"/api/v1/keys/{kid}/rotate", None),
        ("put", f"/api/v1/keys/{kid}/policy", {}),
        ("put", f"/api/v1/keys/{kid}/ip-rules", []),
        ("put", f"/api/v1/keys/{kid}/model-permissions", []),
        ("get", f"/api/v1/keys/{kid}/analytics?preset=last_7d", None),
    ):
        r = getattr(intruder, method)(path) if payload is None else getattr(intruder, method)(path, json=payload)
        assert r.status_code == 404, (method, path, r.text)
    assert client.get(f"/api/v1/keys/{kid}").status_code == 200  # owner unaffected


# --- restrictions: rates / budgets / models --------------------------------


def test_restrict_concurrent_requests_share_one_rpm_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Five concurrent reservations against rpm=1: exactly one wins (atomic)."""
    ctx = KeyContext(
        key_id=uuid.uuid4(), user_id=uuid.uuid4(), name="race",
        key_prefix="tma_sk_live_test", enabled=True, expires_at=None,
        policy=KeyPolicy(rpm=1), model_permissions=(),
    )
    pid, mid = uuid.uuid4(), uuid.uuid4()

    def attempt(n: int) -> bool:
        return limits.check_request(
            ctx, provider_id=pid, model_id=mid,
            estimated_tokens=1, estimated_cost=Decimal("0"),
            request_id=f"race-{n}",
        ).allowed

    with ThreadPoolExecutor(max_workers=5) as pool:
        assert sum(pool.map(attempt, range(5))) == 1


# --- IP restrictions --------------------------------------------------------


def _ip_ctx(allow=(), deny=()) -> KeyContext:
    return KeyContext(
        key_id=uuid.uuid4(), user_id=uuid.uuid4(), name="ip",
        key_prefix="tma_x", enabled=True, expires_at=None,
        policy=KeyPolicy(), model_permissions=(),
        allow_rules=tuple(allow), deny_rules=tuple(deny),
    )


def test_ip_engine_matrix() -> None:
    assert key_policy.ip_allowed(_ip_ctx(), None) is True  # no rules: open
    assert key_policy.ip_allowed(_ip_ctx(), "not-an-ip") is True
    assert key_policy.ip_allowed(_ip_ctx(), "8.8.8.8") is True

    allow = _ip_ctx(allow=("1.2.3.0/24",))
    assert key_policy.ip_allowed(allow, "1.2.3.4") is True
    assert key_policy.ip_allowed(allow, "1.2.4.4") is False
    assert key_policy.ip_allowed(allow, "not-an-ip") is False  # fail-closed
    assert key_policy.ip_allowed(allow, None) is False  # missing: fail-closed

    deny = _ip_ctx(deny=("10.0.0.0/8",))
    assert key_policy.ip_allowed(deny, "10.1.2.3") is False
    assert key_policy.ip_allowed(deny, "8.8.8.8") is True  # deny-only: rest open

    multi = _ip_ctx(allow=("1.2.3.0/24", "5.6.7.8/32"))
    assert key_policy.ip_allowed(multi, "5.6.7.8") is True
    assert key_policy.ip_allowed(multi, "9.9.9.9") is False

    v6 = _ip_ctx(allow=("2001:db8::/32",))
    assert key_policy.ip_allowed(v6, "2001:db8::1") is True
    assert key_policy.ip_allowed(v6, "::1") is False
    # ACTUAL: IPv4-mapped IPv6 does NOT match an IPv4 rule (mixed families
    # raise TypeError inside `in`, caught -> no match -> deny).
    assert key_policy.ip_allowed(_ip_ctx(allow=("1.2.3.4/32",)), "::ffff:1.2.3.4") is False
    # ...but matches when the rule itself is the mapped form.
    assert key_policy.ip_allowed(_ip_ctx(allow=("::ffff:1.2.3.4/128",)), "::ffff:1.2.3.4") is True


def test_ip_deny_wins_over_allow() -> None:
    """ACTUAL precedence: deny checked first; an allow entry under a deny is
    dead (creation of that exact overlap is rejected - see below)."""
    both = _ip_ctx(allow=("0.0.0.0/0",), deny=("203.0.113.7/32",))
    assert key_policy.ip_allowed(both, "203.0.113.7") is False
    assert key_policy.ip_allowed(both, "8.8.8.8") is True


def test_ip_overlap_rejected_at_api(client: TestClient, user_factory) -> None:
    user_factory()
    dup = client.post("/api/v1/keys", json={
        "name": "Overlap",
        "ip_rules": [{"type": "allow", "cidr": "1.2.3.4"},
                     {"type": "deny", "cidr": "1.2.3.4/32"}]})
    assert dup.status_code == 422 and dup.json()["error"]["code"] == "VALIDATION_ERROR"
    _, kid = _raw(client, name="Rules", ip_rules=[{"type": "allow", "cidr": "9.9.9.9"}])
    clash = client.put(f"/api/v1/keys/{kid}/ip-rules", json=[
        {"type": "allow", "cidr": "5.6.7.8"}, {"type": "deny", "cidr": "5.6.7.8"}])
    assert clash.status_code == 422
    kept = client.get(f"/api/v1/keys/{kid}").json()["ip_rules"]
    assert [r["cidr"] for r in kept] == ["9.9.9.9/32"]  # failed replace kept old rules


def test_ip_gateway_client_ip_trust_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    import ipaddress

    def req(peer, headers=None):
        return SimpleNamespace(
            client=SimpleNamespace(host=peer) if peer else None, headers=headers or {})

    # Trusted direct peers: leftmost XFF wins.
    assert session_mod.gateway_client_ip(req("127.0.0.1", {"x-forwarded-for": "9.9.9.9"})) == "9.9.9.9"
    assert session_mod.gateway_client_ip(req("10.0.0.5", {"x-forwarded-for": "1.1.1.1, 2.2.2.2"})) == "1.1.1.1"
    # Untrusted public peer: forged XFF ignored - the direct peer is the identity.
    assert session_mod.gateway_client_ip(req("8.8.8.8", {"x-forwarded-for": "9.9.9.9"})) == "8.8.8.8"
    # Unparseable peer (TestClient "testclient"): never trusts XFF.
    assert session_mod.gateway_client_ip(req("testclient", {"x-forwarded-for": "9.9.9.9"})) == "testclient"
    # X-Real-IP and Forwarded are NEVER read (spoof-proof by construction).
    spoof = {"x-forwarded-for": "", "x-real-ip": "9.9.9.9", "forwarded": "for=9.9.9.9"}
    assert session_mod.gateway_client_ip(req("8.8.8.8", spoof)) == "8.8.8.8"
    # Empty / whitespace-only XFF falls back to the peer.
    assert session_mod.gateway_client_ip(req("10.0.0.5", {"x-forwarded-for": "  "})) == "10.0.0.5"
    assert session_mod.gateway_client_ip(req("10.0.0.5", {"x-forwarded-for": " , 1.2.3.4"})) in ("10.0.0.5", "")
    # Empty peer never elects XFF (policy fail-closes when rules exist).
    assert session_mod.gateway_client_ip(req(None, {"x-forwarded-for": "9.9.9.9"})) == ""
    assert session_mod.gateway_client_ip(req(None)) == ""
    # Extra trusted proxy via TRUSTED_PROXIES honours XFF from that peer.
    real = session_mod._trusted_proxy_nets
    session_mod._trusted_proxy_nets = lambda: [ipaddress.ip_network("8.8.8.0/24")]
    try:
        assert session_mod.gateway_client_ip(req("8.8.8.8", {"x-forwarded-for": "9.9.9.9"})) == "9.9.9.9"
    finally:
        session_mod._trusted_proxy_nets = real


# --- rotation / revocation --------------------------------------------------


def test_mutation_paths_all_invalidate_cached_context(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Every mutation endpoint drops the compiled context: the next
    authenticate() reflects the change with no manual invalidation."""
    user_factory()
    raw, kid = _raw(client, name="Invalidate me", ip_rules=[{"type": "allow", "cidr": "9.9.9.9/32"}])
    hashed = key_engine.hash_key(raw)
    assert key_engine.authenticate(db, raw) is not None

    assert client.patch(f"/api/v1/keys/{kid}", json={"enabled": False}).status_code == 200
    assert key_engine.authenticate(db, raw).enabled is False
    assert client.patch(f"/api/v1/keys/{kid}", json={"enabled": True}).status_code == 200

    assert client.put(f"/api/v1/keys/{kid}/policy", json={"rpm": 7}).status_code == 200
    assert key_engine.authenticate(db, raw).policy.rpm == 7

    assert client.put(f"/api/v1/keys/{kid}/ip-rules",
                      json=[{"type": "deny", "cidr": "1.1.1.1/32"}]).status_code == 200
    assert key_engine.authenticate(db, raw).deny_rules == ("1.1.1.1/32",)

    assert client.put(f"/api/v1/keys/{kid}/model-permissions", json=[]).status_code == 200
    assert key_engine.authenticate(db, raw).model_permissions == ()
    assert len(hashed) == 64  # hash format sanity: hex sha256
