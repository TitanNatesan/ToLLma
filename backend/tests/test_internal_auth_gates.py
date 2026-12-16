"""SEC-01 negative-auth suite: all 11 surviving /internal/v1 routes require the service token.

Baseline (backend bundle, never test without a baseline — test.md):
- ``backend/src/tollms/api/internal_auth.py:28-36``: empty
  ``INTERNAL_SERVICE_TOKEN`` -> 503 fail-closed (``ServiceUnavailableError``,
  ``core/exceptions.py:179-183``); mismatch -> 401 (``AuthenticationError``,
  ``core/exceptions.py:104-106``); valid Bearer or X-Internal-Token passes.
- 11 gated routes (Phase 1 removed GET key-context / provider-entry /
  GET model-entry / pricing-snapshot / POST summarize): keys 4
  (``api/keys/internal.py`` key-context POST, credential-mint,
  credential/redeem, credential/resolve), budgets 4
  (``api/budgets/internal.py``), repository 1 (POST model-entry,
  ``api/repository/internal.py``), request_logs 1
  (``api/request_logs/internal.py``), evals 1
  (``api/evals/internal.py``).
- Transport sends ``Authorization: Bearer`` when set
  (``services/clients/transport.py``). Removed routes pin 404 in
  ``test_removed_internal_routes_404`` below.

Patterns follow ``tests/s1_verify_authz/test_authz_service_tokens.py:32-35``
(matrix shape) and ``tests/s1_verify_contracts/test_contract_internal_routes.py
:206-245`` (route-level 401/503 pins). Test-only tokens via
``monkeypatch.setenv`` — never real secrets. Graphify index treated as stale;
route list verified by grep over ``backend/src/tollms/api/**/internal.py``.
"""

import base64
import json
import time
import uuid

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.api.budgets.internal import internal_router as budgets_router
from tollms.api.evals.internal import internal_router as guardrail_router
from tollms.api.keys.internal import internal_router as keys_router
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
    for r in (keys_router, budgets_router, repository_router,
              ledger_router, guardrail_router):
        app.include_router(r)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as c:
        yield c


def _matrix(uid: str) -> list:
    """All 11 surviving routes with valid-shaped payloads; the 3rd item is the exact
    status a correctly-authed call must return (200 / 201 / 404-oracle /
    422-validation-oracle for unknown-model lookups)."""
    hold = str(uuid.uuid4())
    conv = str(uuid.uuid4())
    prov = str(uuid.uuid4())
    return [
        ("POST", "/internal/v1/key-context",
         {"json": {"key_hash": "0" * 64}}, 200),
        ("POST", "/internal/v1/credential-mint",
         {"json": {"provider_id": prov, "request_id": RID,
                   "purpose": "sec01"},
          "headers": {"X-Service-Name": "gateway"}}, 200),
        ("POST", "/internal/v1/credential/redeem",
         {"json": {"credential_ref": "vault:s3-cred:" + "a" * 32,
                   "request_id": RID, "purpose": "sec01"},
          "headers": {"X-Service-Name": "provider-runtime"}}, 404),
        ("POST", "/internal/v1/credential/resolve",
         {"json": {"provider_id": prov, "request_id": RID,
                   "purpose": "sec01"},
          "headers": {"X-Service-Name": "provider-runtime"}}, 404),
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
        ("POST", "/internal/v1/model-entry",
         {"json": {"provider_type": "OPENAI", "model": UNKNOWN_MODEL},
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
    ]


def _call(client: TestClient, method: str, path: str, kwargs: dict,
          headers: dict | None = None):
    kw = dict(kwargs)
    # Caller headers first; per-route headers win (credential redeem/resolve
    # carry provider-runtime identity overriding the gateway default).
    merged = dict(headers or {})
    merged.update(kwargs.get("headers", {}))
    if merged:
        kw["headers"] = merged
    return client.request(method, path, **kw)


def test_no_token_401_all_routes(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Server configured, no credentials -> 401 on every route."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    uid = user_factory()["id"]
    assert len(_matrix(uid)) == 11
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
    # Phase 4/5: gateway-allowed routes additionally require the exact
    # X-Service-Name identity header (credential redeem/resolve entries in
    # the matrix carry their provider-runtime identity per-route).
    good = {"Authorization": f"Bearer {TOKEN}", "X-Service-Name": "gateway"}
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
        headers={"X-Internal-Token": TOKEN, "X-Service-Name": "gateway"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["credential_ref"].startswith("vault:s3-cred:")


def test_removed_internal_routes_404(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 1 removed route forms are gone even authed (404/405):
    GET key-context, GET provider-entry, GET model-entry,
    GET pricing-snapshot, POST summarize. POST key-context/model-entry
    survive (covered by the matrix above)."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    uid = user_factory()["id"]
    good = {"Authorization": f"Bearer {TOKEN}", "X-Request-ID": RID,
            "X-User-ID": uid}
    # Fully removed paths 404; key-context/model-entry keep a POST form, so
    # GET there is 405 (path mounted, GET form removed) — never the old 200.
    removed = [
        ("GET", "/internal/v1/key-context", {}, 405),
        ("GET", "/internal/v1/provider-entry",
         {"params": {"provider_id": str(uuid.uuid4())}}, 404),
        ("GET", "/internal/v1/model-entry",
         {"params": {"model_id": UNKNOWN_MODEL}}, 405),
        ("GET", "/internal/v1/pricing-snapshot",
         {"params": {"model_id": UNKNOWN_MODEL}}, 404),
        ("POST", "/internal/v1/summarize",
         {"json": {"conversation_id": str(uuid.uuid4()), "trigger": "manual"}}, 404),
    ]
    for method, path, kwargs, expected in removed:
        r = _call(gates_client, method, path, kwargs, headers=good)
        assert r.status_code == expected, (method, path, r.status_code, r.text)


# ---------------------------------------------------------------------------
# Service-JWT branch: ``tollms/api/internal_auth.py:69-106`` accepts short-lived
# HS256 JWTs minted by the Rust edge (``SERVICE_JWT_SECRET``, claims ``{sub,
# exp}``, 60s TTL, 60s leeway -- parity with ``rust/gateway/src/service_auth.rs``)
# in addition to the shared token. Every case below is hermetic: test-only
# secrets via ``monkeypatch.setenv`` and tokens minted with PyJWT.
# ---------------------------------------------------------------------------

SERVICE_SECRET = "sec01-service-jwt-secret"
JWT_SUB = "gateway/0.1.0"
_MISSING = object()


def _mint_body() -> dict:
    return {"provider_id": str(uuid.uuid4()), "request_id": RID,
            "purpose": "sec01"}


def _mint(client: TestClient, headers: dict):
    base = {"X-Service-Name": "gateway"}
    base.update(headers or {})
    return client.post("/internal/v1/credential-mint", json=_mint_body(),
                       headers=base)


def _service_jwt(
    secret: str = SERVICE_SECRET,
    *,
    alg: str = "HS256",
    sub: object = JWT_SUB,
    exp: object = 60,
) -> str:
    """Mint the Rust edge's ``{sub, exp}`` service JWT shape for gate tests."""
    claims: dict = {}
    if sub is not _MISSING:
        claims["sub"] = sub
    if exp is not _MISSING:
        claims["exp"] = int(time.time()) + exp
    return jwt.encode(claims, secret, algorithm=alg)


def _b64url(part: dict) -> str:
    raw = json.dumps(part, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _alg_none_jwt() -> str:
    """Unsigned token with a non-empty signature part so it stays JWT-shaped
    (``internal_auth.py:69-71`` requires all three segments non-empty)."""
    header = _b64url({"alg": "none", "typ": "JWT"})
    payload = _b64url({"sub": JWT_SUB, "exp": int(time.time()) + 60})
    return f"{header}.{payload}.unsigned"


def test_service_jwt_accepted_bearer_and_x_internal_token(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid HS256 service JWT (sub gateway/0.1.0, exp now+60) passes the gate
    through both header channels, with no shared token configured."""
    monkeypatch.setenv("SERVICE_JWT_SECRET", SERVICE_SECRET)
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    user_factory()
    token = _service_jwt()
    for headers in ({"Authorization": f"Bearer {token}"},
                    {"X-Internal-Token": token}):
        r = _mint(gates_client, headers)
        assert r.status_code == 200, (headers, r.status_code, r.text)


def test_service_jwt_exp_leeway(
    gates_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """exp 120s past -> 401 (beyond leeway); exp 30s past -> 200 (inside the
    60s skew allowance, ``internal_auth.py:32-34,86``)."""
    monkeypatch.setenv("SERVICE_JWT_SECRET", SERVICE_SECRET)
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    r = _mint(gates_client, {"Authorization": f"Bearer {_service_jwt(exp=-120)}"})
    assert r.status_code == 401, r.text
    r = _mint(gates_client, {"Authorization": f"Bearer {_service_jwt(exp=-30)}"})
    assert r.status_code == 200, r.text


def test_service_jwt_wrong_secret_401(
    gates_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """JWT signed with a different secret -> 401."""
    monkeypatch.setenv("SERVICE_JWT_SECRET", SERVICE_SECRET)
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    token = _service_jwt(secret="not-the-configured-secret")
    r = _mint(gates_client, {"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.text


def test_service_jwt_rejects_alg_none_and_hs512(
    gates_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only HS256 is allowed: alg none and HS512 -> 401."""
    monkeypatch.setenv("SERVICE_JWT_SECRET", SERVICE_SECRET)
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    for token in (_alg_none_jwt(), _service_jwt(alg="HS512")):
        r = _mint(gates_client, {"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, (token, r.status_code, r.text)


def test_service_jwt_requires_exp_and_nonempty_sub(
    gates_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing exp, missing sub, empty sub, whitespace-only sub -> 401."""
    monkeypatch.setenv("SERVICE_JWT_SECRET", SERVICE_SECRET)
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    tokens = (_service_jwt(exp=_MISSING), _service_jwt(sub=_MISSING),
              _service_jwt(sub=""), _service_jwt(sub="   "))
    for token in tokens:
        r = _mint(gates_client, {"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, (token, r.status_code, r.text)


def test_invalid_jwt_never_falls_through_to_shared_token(
    gates_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A JWT-shaped token that fails JWT verification is 401 even when a
    shared token is configured - it is never compared as the shared token."""
    monkeypatch.setenv("SERVICE_JWT_SECRET", SERVICE_SECRET)
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    bad = _service_jwt(secret="wrong-secret")
    r = _mint(gates_client, {"Authorization": f"Bearer {bad}"})
    assert r.status_code == 401, r.text
    # Sharpest form: even when the shared token IS the presented JWT string,
    # the failed JWT branch must not fall through to the shared compare.
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", bad)
    r = _mint(gates_client, {"Authorization": f"Bearer {bad}"})
    assert r.status_code == 401, r.text


def test_jwt_shaped_token_without_service_secret(
    gates_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SERVICE_JWT_SECRET unset: JWT-shaped input is only a shared-token
    candidate -> 401 on mismatch, 503 when no shared token is configured."""
    monkeypatch.delenv("SERVICE_JWT_SECRET", raising=False)
    garbage = _alg_none_jwt()
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    r = _mint(gates_client, {"Authorization": f"Bearer {garbage}"})
    assert r.status_code == 401, r.text
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN")
    r = _mint(gates_client, {"Authorization": f"Bearer {garbage}"})
    assert r.status_code == 503, r.text


def test_blank_service_jwt_secret_behaves_as_unset(
    gates_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blank/whitespace SERVICE_JWT_SECRET is unset (``internal_auth.py:41-44``):
    a token signed with that literal whitespace secret must NOT verify."""
    whitespace_secret = "  \t "
    monkeypatch.setenv("SERVICE_JWT_SECRET", whitespace_secret)
    token = _service_jwt(secret=whitespace_secret)
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    r = _mint(gates_client, {"Authorization": f"Bearer {token}"})
    assert r.status_code == 503, r.text
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    r = _mint(gates_client, {"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.text


def test_shared_token_still_accepted_with_service_secret_configured(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: the shared token keeps working (both channels) even when
    SERVICE_JWT_SECRET is configured - it is not JWT-shaped."""
    monkeypatch.setenv("SERVICE_JWT_SECRET", SERVICE_SECRET)
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    user_factory()
    for headers in ({"Authorization": f"Bearer {TOKEN}"},
                    {"X-Internal-Token": TOKEN}):
        r = _mint(gates_client, headers)
        assert r.status_code == 200, (headers, r.status_code, r.text)


def test_mint_caller_gate_403(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """N-01 gate: mint requires gateway/s1- identity; missing or unknown -> 403.

    401/503 precedence preserved (require_internal_auth runs first)."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    user_factory()
    good = {"Authorization": f"Bearer {TOKEN}"}
    # no X-Service-Name -> 403 (gate fires, ref never minted)
    # NOTE: bypass _mint helper here (it defaults to gateway); raw post
    # carries auth only.
    r = gates_client.post("/internal/v1/credential-mint", json=_mint_body(),
                          headers=good)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "FORBIDDEN"
    # unknown service -> 403
    evil = {"Authorization": f"Bearer {TOKEN}", "X-Service-Name": "evil/9.9"}
    r = _mint(gates_client, evil)
    assert r.status_code == 403, r.text
    # wrong-service (provider-runtime is redeem-only) -> 403 on mint
    rt = {"Authorization": f"Bearer {TOKEN}",
          "X-Service-Name": "provider-runtime/1.0"}
    r = _mint(gates_client, rt)
    assert r.status_code == 403, r.text
    # 401 precedence: gateway identity but no/wrong token still 401
    gw_only = {"X-Service-Name": "gateway"}
    r = _mint(gates_client, gw_only)
    assert r.status_code == 401, r.text
    r = _mint(gates_client, {"Authorization": "Bearer wrong",
                             "X-Service-Name": "gateway"})
    assert r.status_code == 401, r.text


def test_redeem_caller_gate_403_and_gate_before_store(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """N-01: redeem accepts provider-runtime callers only; gate before store.

    401/503 precedence preserved (require_internal_auth runs first). The
    wrong-service 403s must not burn the ref: a correct-identity redeem with
    a mismatched request_id still yields 403 binding (not 404), proving the
    ref survived the gate.
    """
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    user_factory()
    minted = gates_client.post(
        "/internal/v1/credential-mint",
        json={"provider_id": str(uuid.uuid4()), "request_id": RID,
              "purpose": "sec01"},
        headers={"Authorization": f"Bearer {TOKEN}",
                 "X-Service-Name": "gateway"},
    )
    assert minted.status_code == 200, minted.text
    ref = minted.json()["credential_ref"]
    payload = {"credential_ref": ref, "request_id": RID, "purpose": "sec01"}
    good = {"Authorization": f"Bearer {TOKEN}"}
    # no X-Service-Name -> 403 (gate fires, ref never consumed)
    r = gates_client.post("/internal/v1/credential/redeem", json=payload,
                          headers=good)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "FORBIDDEN"
    # unknown service -> 403
    evil = {"Authorization": f"Bearer {TOKEN}", "X-Service-Name": "evil/9.9"}
    r = gates_client.post("/internal/v1/credential/redeem", json=payload,
                          headers=evil)
    assert r.status_code == 403, r.text
    # wrong-service (gateway is mint-only) -> 403 on redeem
    gw = {"Authorization": f"Bearer {TOKEN}",
          "X-Service-Name": "gateway/0.1.0"}
    r = gates_client.post("/internal/v1/credential/redeem", json=payload,
                          headers=gw)
    assert r.status_code == 403, r.text
    # 401 precedence: provider-runtime identity but no/wrong token still 401
    r = gates_client.post(
        "/internal/v1/credential/redeem", json=payload,
        headers={"X-Service-Name": "provider-runtime"})
    assert r.status_code == 401, r.text
    r = gates_client.post(
        "/internal/v1/credential/redeem", json=payload,
        headers={"Authorization": "Bearer wrong",
                 "X-Service-Name": "provider-runtime"})
    assert r.status_code == 401, r.text
    # gate-before-store: the 403s above did not burn the ref -- correct
    # identity with a mismatched request_id yields 403 binding (entry found),
    # not 404.
    rt = {"Authorization": f"Bearer {TOKEN}",
          "X-Service-Name": "provider-runtime/1.0"}
    bad_binding = {"credential_ref": ref, "request_id": "sec01-wrong",
                   "purpose": "sec01"}
    r = gates_client.post("/internal/v1/credential/redeem", json=bad_binding,
                          headers=rt)
    assert r.status_code == 403, r.text
    # the binding violation burned the single-use ref: correct redeem now 404s
    r = gates_client.post("/internal/v1/credential/redeem", json=payload,
                          headers=rt)
    assert r.status_code == 404, r.text
    assert "credentials" not in r.json()
    # 503 precedence: token unset -> fail closed even with correct identity
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN")
    r = gates_client.post("/internal/v1/credential/redeem", json=payload,
                          headers=rt)
    assert r.status_code == 503, r.text


def test_resolve_caller_gate_403_and_gate_first(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """N-01: resolve accepts provider-runtime callers only; gate before lookup.

    Gate-first ordering is intentional: without a provider-runtime identity
    the unknown-provider payload is 403 (gate) before 404 (lookup).
    """
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    user_factory()
    payload = {"provider_id": str(uuid.uuid4()), "request_id": RID,
               "purpose": "sec01"}
    good = {"Authorization": f"Bearer {TOKEN}"}
    # no X-Service-Name -> 403 (gate fires before the provider lookup)
    r = gates_client.post("/internal/v1/credential/resolve", json=payload,
                          headers=good)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "FORBIDDEN"
    # unknown service -> 403
    evil = {"Authorization": f"Bearer {TOKEN}", "X-Service-Name": "evil/9.9"}
    r = gates_client.post("/internal/v1/credential/resolve", json=payload,
                          headers=evil)
    assert r.status_code == 403, r.text
    # wrong-service (gateway is mint-only) -> 403 on resolve
    gw = {"Authorization": f"Bearer {TOKEN}", "X-Service-Name": "gateway"}
    r = gates_client.post("/internal/v1/credential/resolve", json=payload,
                          headers=gw)
    assert r.status_code == 403, r.text
    # 401 precedence: provider-runtime identity but no/wrong token still 401
    r = gates_client.post(
        "/internal/v1/credential/resolve", json=payload,
        headers={"X-Service-Name": "provider-runtime"})
    assert r.status_code == 401, r.text
    r = gates_client.post(
        "/internal/v1/credential/resolve", json=payload,
        headers={"Authorization": "Bearer wrong",
                 "X-Service-Name": "provider-runtime"})
    assert r.status_code == 401, r.text
    # gate-first: correct identity reaches the lookup -> 404 unknown provider
    rt = {"Authorization": f"Bearer {TOKEN}",
          "X-Service-Name": "provider-runtime/1.0"}
    r = gates_client.post("/internal/v1/credential/resolve", json=payload,
                          headers=rt)
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "NOT_FOUND"
    assert "credentials" not in r.json()
    # 503 precedence: token unset -> fail closed even with correct identity
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN")
    r = gates_client.post("/internal/v1/credential/resolve", json=payload,
                          headers=rt)
    assert r.status_code == 503, r.text


def test_mint_gateway_positive_pin(
    gates_client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive pin: canonical gateway identity mints 200; s1- legacy 403."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    user_factory()
    r = gates_client.post(
        "/internal/v1/credential-mint",
        json={"provider_id": str(uuid.uuid4()),
              "request_id": "sec01-positive-gateway",
              "purpose": "sec01-positive"},
        headers={"Authorization": f"Bearer {TOKEN}",
                 "X-Service-Name": "gateway/0.1.0"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["credential_ref"].startswith("vault:s3-cred:")
    # s1- legacy prefix is now 403 (canonical-only, distinct request_id)
    r = gates_client.post(
        "/internal/v1/credential-mint",
        json={"provider_id": str(uuid.uuid4()),
              "request_id": "sec01-positive-s1",
              "purpose": "sec01-positive"},
        headers={"Authorization": f"Bearer {TOKEN}",
                 "X-Service-Name": "s1-gateway/0.1.0"},
    )
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "FORBIDDEN"
    assert "gateway" in r.json()["error"]["message"]


def test_runtime_app_reexports_canonical_require_internal_auth() -> None:
    """``apps/runtime_app/auth.py:10`` re-exports the same function object."""
    from apps.runtime_app import auth as runtime_auth
    from tollms.api import internal_auth

    assert (runtime_auth.require_internal_auth
            is internal_auth.require_internal_auth)
