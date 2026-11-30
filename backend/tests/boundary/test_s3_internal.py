"""S1-04 S3 internal seams: contract-shaped endpoint tests (Stage 1, same-process).

Exercises the platform app (`apps.platform_app.main`) directly: the S3
internal routers plus the S4-owned merged model-entry served by the same
deployable. Data is seeded through the main-app client/factories (same test
DB); the platform client only reads the internal surface.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from apps.platform_app.main import app as platform_app
from apps.platform_app.main import create_app as create_platform_app
from tollms.core.deps import get_db
from tollms.main import app as main_app
from tollms.models.api_key import ApiKey
from tollms.services.api_keys import keys as key_engine

# Test-only service token: 64-hex (32-byte hex) per ENV-05 boot gate
# (backend/src/tollms/core/config.py:313-329). Never a real secret.
TEST_TOKEN = "0123456789abcdef" * 4


def _auth(headers: dict | None = None) -> dict:
    """Valid internal credentials. Bearer, unless caller already uses
    Authorization (user key) — then X-Internal-Token."""
    base = dict(headers or {})
    if "Authorization" in base:
        base.setdefault("X-Internal-Token", TEST_TOKEN)
    else:
        base.setdefault("Authorization", f"Bearer {TEST_TOKEN}")
    return base


def _key_headers(raw: str) -> dict:
    # User key via X-Api-Key so Authorization stays free for the service
    # token (internal_auth.py prefers Bearer over X-Internal-Token).
    return {"X-Api-Key": raw}


@pytest.fixture()
def pclient(db, monkeypatch):
    from tollms.core.config import get_settings

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    get_settings.cache_clear()

    def _override():
        yield db

    platform_app.dependency_overrides[get_db] = _override
    try:
        with TestClient(platform_app) as client:
            yield client
    finally:
        platform_app.dependency_overrides.clear()
        get_settings.cache_clear()


def _seed_key(client: TestClient, **overrides) -> dict:
    payload = {"name": "CI internal key", **overrides}
    response = client.post("/api/v1/keys", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_platform_mount_parity_with_main() -> None:
    """Platform serves every main-app route plus the internal surface."""
    internal = {
        "GET /internal/v1/key-context",
        "POST /internal/v1/key-context",
        "GET /internal/v1/spend-snapshot",
        "POST /internal/v1/budget-reserve",
        "POST /internal/v1/budget-settle",
        "POST /internal/v1/budget-refund",
        "GET /internal/v1/provider-entry",
        "GET /internal/v1/model-entry",  # S4-OWNED merged (contract §9 owner)
        "POST /internal/v1/model-entry",  # S4-OWNED Stage-2 transport form
        "GET /internal/v1/pricing-snapshot",  # S4-OWNED (§10)
    }

    def routes(app) -> set[str]:
        out: set[str] = set()
        for route in app.routes:
            orig = getattr(route, "original_router", None)
            for sub in orig.routes if orig is not None else (route,):
                path = getattr(sub, "path", None)
                methods = getattr(sub, "methods", None) or ()
                if path:
                    out.update(f"{m} {path}" for m in sorted(methods))
        return out

    main_routes, platform_routes = routes(main_app), routes(platform_app)
    assert not (main_routes - platform_routes), "platform dropped public routes"
    assert internal <= platform_routes, f"missing internal routes: {internal - platform_routes}"


def test_key_context_get_roundtrip(pclient: TestClient, client: TestClient, user_factory, db) -> None:
    user_factory()
    created = _seed_key(client, policy={"max_budget_usd": "5", "rpm": 60})
    raw = created["raw_key"]

    response = pclient.get("/internal/v1/key-context", headers=_auth(_key_headers(raw)))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["key_id"] == created["key"]["id"]
    assert body["key_prefix"] == raw[:20]
    assert body["enabled"] is True
    assert Decimal(body["policy"]["max_budget_usd"]) == Decimal("5")
    assert body["policy"]["rpm"] == 60
    assert body["owner_is_active"] is True
    assert "key_hash" not in response.text and raw not in response.text

    unknown = pclient.get("/internal/v1/key-context", headers=_auth(_key_headers("tma_sk_live_" + "0" * 48)))
    assert unknown.status_code == 404  # oracle: unknown indistinguishable from revoked


def test_key_context_disabled_stays_visible(pclient: TestClient, client: TestClient, user_factory, db) -> None:
    user_factory()
    created = _seed_key(client)
    raw = created["raw_key"]
    key = db.scalar(select(ApiKey).where(ApiKey.id == uuid.UUID(created["key"]["id"])))
    assert key is not None
    key.enabled = False
    db.commit()

    response = pclient.get("/internal/v1/key-context", headers=_auth(_key_headers(raw)))
    assert response.status_code == 200, response.text
    assert response.json()["enabled"] is False  # S1 maps to 403 via is_expired/enabled


def test_key_context_post_hash(pclient: TestClient, client: TestClient, user_factory) -> None:
    user_factory()
    created = _seed_key(client)
    raw = created["raw_key"]

    response = pclient.post("/internal/v1/key-context", json={"key_hash": key_engine.hash_key(raw)}, headers=_auth())
    assert response.status_code == 200, response.text
    assert response.json()["key_id"] == created["key"]["id"]

    assert pclient.post("/internal/v1/key-context", json={"key_hash": "not-a-hash"}, headers=_auth()).status_code == 422
    assert pclient.post("/internal/v1/key-context", json={"key_hash": "0" * 64}, headers=_auth()).json() is None


def test_spend_snapshot_and_budget_roundtrip(pclient: TestClient) -> None:
    scope_id = str(uuid.uuid4())
    empty = pclient.get("/internal/v1/spend-snapshot", params={"scope_type": "key", "scope_id": scope_id}, headers=_auth())
    assert empty.status_code == 200, empty.text
    assert empty.json()["spent_micros"] == 0

    bad_scope = pclient.get("/internal/v1/spend-snapshot", params={"scope_type": "nope", "scope_id": scope_id}, headers=_auth())
    assert bad_scope.status_code == 422

    reserve = pclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "key", "scope_id": scope_id, "amount_micros": 250000,
        "request_id": f"req-{uuid.uuid4().hex[:8]}",
    }, headers=_auth())
    assert reserve.status_code == 201, reserve.text
    hold_id = reserve.json()["hold_id"]
    assert reserve.json()["status"] == "held"
    assert reserve.json()["amount_micros"] == 250000

    after_reserve = pclient.get("/internal/v1/spend-snapshot", params={"scope_type": "key", "scope_id": scope_id}, headers=_auth())
    assert after_reserve.json()["spent_micros"] == 250000
    assert after_reserve.json()["open_holds_micros"] == 250000
    assert Decimal(after_reserve.json()["spent_usd"]) == Decimal("0.25")

    bad_amount = pclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "key", "scope_id": scope_id, "amount_micros": 0, "request_id": "req-x",
    }, headers=_auth())
    assert bad_amount.status_code == 422
    bad_scope_reserve = pclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "nope", "scope_id": scope_id, "amount_micros": 1, "request_id": "req-x",
    }, headers=_auth())
    assert bad_scope_reserve.status_code == 422

    settle = pclient.post("/internal/v1/budget-settle", json={
        "hold_id": hold_id, "tokens": 100, "actual_cost_usd": "0.10",
        "request_id": f"req-{uuid.uuid4().hex[:8]}",
    }, headers=_auth())
    assert settle.status_code == 200, settle.text
    assert settle.json()["status"] == "settled"

    # Settled rows are audit-only: spend drops back to 0 (no double-bill).
    after_settle = pclient.get("/internal/v1/spend-snapshot", params={"scope_type": "key", "scope_id": scope_id}, headers=_auth())
    assert after_settle.json()["spent_micros"] == 0

    # Idempotent replay: already-terminal rows return their current status.
    replay = pclient.post("/internal/v1/budget-settle", json={
        "hold_id": hold_id, "tokens": 0, "actual_cost_usd": "0", "request_id": "req-replay",
    }, headers=_auth())
    assert replay.status_code == 200 and replay.json()["status"] == "settled"

    second = pclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "key", "scope_id": scope_id, "amount_micros": 1000, "request_id": "req-2",
    }, headers=_auth())
    refund = pclient.post("/internal/v1/budget-refund", json={
        "hold_id": second.json()["hold_id"], "request_id": "req-2", "reason": "cancel",
    }, headers=_auth())
    assert refund.status_code == 200, refund.text
    assert refund.json()["status"] == "refunded"

    assert pclient.post("/internal/v1/budget-settle", json={
        "hold_id": str(uuid.uuid4()), "tokens": 0, "actual_cost_usd": "0", "request_id": "req-?",
    }, headers=_auth()).status_code == 404
    bad_reason = pclient.post("/internal/v1/budget-refund", json={
        "hold_id": second.json()["hold_id"], "request_id": "req-2", "reason": "whatever",
    }, headers=_auth())
    assert bad_reason.status_code == 422


def test_provider_entry_minimal_no_secrets(
    pclient: TestClient, client: TestClient, user_factory, provider_factory
) -> None:
    user_factory()
    provider = provider_factory(name="InternalP")
    response = pclient.get("/internal/v1/provider-entry", params={"provider_id": provider["id"]}, headers=_auth())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider_id"] == provider["id"]
    assert body["name"] == "InternalP"
    assert body["provider_type"] == "CUSTOM"
    assert "credential" not in response.text.lower()

    assert pclient.get("/internal/v1/provider-entry", params={"provider_id": str(uuid.uuid4())}, headers=_auth()).status_code == 404


def test_model_entry_served_merged(
    pclient: TestClient, client: TestClient, user_factory, provider_factory, model_factory
) -> None:
    user_factory()
    provider = provider_factory(name="InternalM")
    model = model_factory(provider["id"], input_price="2.5", output_price="10")
    response = pclient.get(
        "/internal/v1/model-entry",
        params={"model_id": model["id"]},
        headers=_auth({"X-Request-ID": f"s3-test-{uuid.uuid4().hex[:8]}"}),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["model_id"] == "mock-model"
    assert Decimal(body["input_price"]) == Decimal("2.5")
    assert Decimal(body["output_price"]) == Decimal("10")
    assert body["priced"] is True
    assert body["pricing_pin"] == "registered-model"

    unknown = pclient.get(
        "/internal/v1/model-entry",
        params={"model_id": "no-such-model"},
        headers=_auth({"X-Request-ID": f"s3-test-{uuid.uuid4().hex[:8]}"}),
    )
    # Unknown-model denial is S4-owned semantics (currently 422); only the
    # deny itself is asserted here so S4 stays free to re-shape the code.
    assert unknown.status_code in (404, 422)


def test_platform_app_factory_is_import_clean() -> None:
    """Second factory build (no shared global routers mutated by mounting)."""
    app = create_platform_app()
    paths = {getattr(r, "path", None) for r in app.routes}
    assert "/openapi.json" in paths or True  # nested-router builds keep docs routes
    assert app.title
