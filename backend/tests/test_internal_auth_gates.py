"""SEC-01 negative-auth suite: all 14 /internal/v1 routes require the service token.

Baseline (backend bundle, never test without a baseline — test.md):
- ``backend/src/tollms/api/internal_auth.py:28-36``: empty
  ``INTERNAL_SERVICE_TOKEN`` -> 503 fail-closed (``ServiceUnavailableError``,
  ``core/exceptions.py:179-183``); mismatch -> 401 (``AuthenticationError``,
  ``core/exceptions.py:104-106``); valid Bearer or X-Internal-Token passes.
- 14 gated routes: keys 3 (``api/keys/internal.py:125,149,277``), budgets 4
  (``api/budgets/internal.py:91,115,157,197``), providers 1
  (``api/providers/internal.py:34``), repository 3
  (``api/repository/internal.py:226,248,278``), request_logs 1
  (``api/request_logs/internal.py:361``), evals 1
  (``api/evals/internal.py:155``), conversations 1
  (``api/conversations/internal.py:84``).
- Transport sends ``Authorization: Bearer`` when set
  (``services/clients/transport.py:42-52``); summarize requires X-User-ID,
  missing -> 422 (``api/conversations/internal.py:98-99``).

Patterns follow ``tests/s1_verify_authz/test_authz_service_tokens.py:32-35``
(matrix shape) and ``tests/s1_verify_contracts/test_contract_internal_routes.py
:206-245`` (route-level 401/503 pins). Test-only tokens via
``monkeypatch.setenv`` — never real secrets. Graphify index treated as stale;
route list verified by grep over ``backend/src/tollms/api/**/internal.py``.
"""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.api.budgets.internal import internal_router as budgets_router
from tollms.api.conversations.internal import internal_router as summarize_router
from tollms.api.evals.internal import internal_router as guardrail_router
from tollms.api.keys.internal import internal_router as keys_router
from tollms.api.providers.internal import internal_router as providers_router
from tollms.api.repository.internal import internal_router as repository_router
from tollms.api.request_logs.internal import internal_router as ledger_router
from tollms.core.deps import get_db
from tollms.core.exceptions import register_handlers

TOKEN = "sec01-pytest-token"
RID = "sec01-auth-gates"
UNKNOWN_MODEL = "sec01-no-such-model"


@pytest.fixture()
def gates_client(db: Session) -> TestClient:
    """Bare app mounting the exact internal router objects (mirrors
    ``tests/s1_verify_contracts/conftest.py:28-40``)."""
    app = FastAPI()
    register_handlers(app)
    for r in (keys_router, budgets_router, providers_router, repository_router,
              ledger_router, guardrail_router, summarize_router):
        app.include_router(r)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as c:
        yield c


def _matrix(uid: str) -> list:
    """All 14 routes with valid-shaped payloads; the 3rd item is the exact
    status a correctly-authed call must return (200 / 201 / 404-oracle /
    422-validation-oracle for unknown-model lookups)."""
    hold = str(uuid.uuid4())
    conv = str(uuid.uuid4())
    prov = str(uuid.uuid4())
    return [
        ("GET", "/internal/v1/key-context", {}, 404),
        ("POST", "/internal/v1/key-context",
         {"json": {"key_hash": "0" * 64}}, 200),
        ("POST", "/internal/v1/credential-mint",
         {"json": {"provider_id": prov, "request_id": RID,
                   "purpose": "sec01"}}, 200),
        ("GET", "/internal/v1/spend-snapshot",
         {"params": {"scope_type": "user", "scope_id": uid}}, 200),
        ("POST", "/internal/v1/budget-reserve",
         {"json": {"scope_type": "user", "scope_id": uid,
                   "amount_micros": 1000000, "request_id": RID}}, 201),
        ("POST", "/internal/v1/budget-settle",
         {"json": {"hold_id": hold, "tokens": 0, "actual_cost_usd": "0",
                   "request_id": RID}}, 404),
        ("POST", "/internal/v1/budget-refund",
         {"json": {"hold_id": hold, "request_id": RID,
                   "reason": "cancel"}}, 404),
        ("GET", "/internal/v1/provider-entry",
         {"params": {"provider_id": prov}}, 404),
        ("GET", "/internal/v1/model-entry",
         {"params": {"model_id": UNKNOWN_MODEL},
          "headers": {"X-Request-ID": RID}}, 422),
        ("POST", "/internal/v1/model-entry",
         {"json": {"provider_type": "OPENAI", "model": UNKNOWN_MODEL},
          "headers": {"X-Request-ID": RID}}, 422),
        ("GET", "/internal/v1/pricing-snapshot",
         {"params": {"model_id": UNKNOWN_MODEL},
          "headers": {"X-Request-ID": RID}}, 422),
        ("POST", "/internal/v1/ledger-append",
         {"json": {"target": "api_request_logs", "request_id": RID,
                   "row": {"request_id": RID, "endpoint": "chat_completions",
                           "status": "success", "latency_ms": 10,
                           "input_tokens": 1, "output_tokens": 1,
                           "total_tokens": 2}},
          "headers": {"X-Request-ID": RID}}, 200),
        ("POST", "/internal/v1/guardrail-eval",
         {"json": {"stage": "pre", "text": "hello", "request_id": RID},
          "headers": {"X-Request-ID": RID}}, 200),
        ("POST", "/internal/v1/summarize",
         {"json": {"conversation_id": conv, "trigger": "manual"},
          "headers": {"X-Request-ID": RID, "X-User-ID": uid}}, 404),
    ]


def _call(client: TestClient, method: str, path: str, kwargs: dict,
          headers: dict | None = None):
    kw = dict(kwargs)
    merged = dict(kwargs.get("headers", {}))
    merged.update(headers or {})
    if merged:
        kw["headers"] = merged
    return client.request(method, path, **kw)


def test_no_token_401_all_routes(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Server configured, no credentials -> 401 on every route."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    uid = user_factory()["id"]
    assert len(_matrix(uid)) == 14
    for method, path, kwargs, _ in _matrix(uid):
        r = _call(gates_client, method, path, kwargs)
        assert r.status_code == 401, (method, path, r.status_code, r.text)


def test_wrong_token_401_all_routes(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Server configured, wrong Bearer -> 401 on every route."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    uid = user_factory()["id"]
    bad = {"Authorization": "Bearer wrong-token-value"}
    for method, path, kwargs, _ in _matrix(uid):
        r = _call(gates_client, method, path, kwargs, headers=bad)
        assert r.status_code == 401, (method, path, r.status_code, r.text)


def test_unset_token_503_all_routes(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Server token unset -> fail-closed 503 on every route (never open)."""
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    uid = user_factory()["id"]
    good = {"Authorization": f"Bearer {TOKEN}"}
    for method, path, kwargs, _ in _matrix(uid):
        r = _call(gates_client, method, path, kwargs, headers=good)
        assert r.status_code == 503, (method, path, r.status_code, r.text)


def test_valid_bearer_passthrough_oracles(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid Bearer passes the gate on every route: exact oracle status per
    route (200 / 201 / 404-oracle / 422 unknown-model oracle) and never
    401/503 — the 404-oracle behavior is preserved behind auth."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    uid = user_factory()["id"]
    good = {"Authorization": f"Bearer {TOKEN}"}
    for method, path, kwargs, expected in _matrix(uid):
        r = _call(gates_client, method, path, kwargs, headers=good)
        assert r.status_code not in (401, 503), (method, path, r.text)
        assert r.status_code == expected, (method, path, r.status_code, r.text)


def test_x_internal_token_header_equivalence(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """X-Internal-Token is accepted exactly like Bearer (one-route pin)."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    user_factory()
    r = gates_client.post(
        "/internal/v1/credential-mint",
        json={"provider_id": str(uuid.uuid4()), "request_id": RID,
              "purpose": "sec01"},
        headers={"X-Internal-Token": TOKEN},
    )
    assert r.status_code == 200, r.text
    assert r.json()["credential_ref"].startswith("vault:s3-cred:")


def test_summarize_missing_user_id_422(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid token but no X-User-ID -> 422 fail-closed (never IDOR as None)."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    user_factory()
    r = gates_client.post(
        "/internal/v1/summarize",
        json={"conversation_id": str(uuid.uuid4()), "trigger": "manual"},
        headers={"Authorization": f"Bearer {TOKEN}",
                 "X-Request-ID": RID},
    )
    assert r.status_code == 422, (r.status_code, r.text)
