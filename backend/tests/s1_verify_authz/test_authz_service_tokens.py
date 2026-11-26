"""Service-token matrix (AUTHZ gap: service-token matrix).

Inter-service endpoints (`/internal/v1/*`, S3-owned) authenticate with a
shared service token, never session JWTs and never API keys:
unset token -> fail-closed 503, wrong token -> 401, session JWT -> 401,
correct token via Bearer or X-Internal-Token -> pass. The main app must not
mount internal routes at all (404), and minted credential refs are single-use.
"""

import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.main import app


def test_internal_routes_absent_from_main_app(client: TestClient) -> None:
    paths = [r.path for r in app.routes if hasattr(r, "path")]
    assert not any(p.startswith("/internal/v1") for p in paths), paths
    assert client.get("/internal/v1/key-context").status_code == 404
    assert client.post("/internal/v1/credential-mint", json={
        "provider_id": str(uuid.uuid4()), "request_id": "x", "purpose": "t"}).status_code == 404


def test_require_mint_token_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    from tollms.api.keys.internal import _require_mint_token
    from tollms.core.exceptions import AuthenticationError, ServiceUnavailableError

    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    with pytest.raises(ServiceUnavailableError):
        _require_mint_token("Bearer s3cr3t", None)  # fail CLOSED when unset
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "s3cr3t")
    with pytest.raises(AuthenticationError):
        _require_mint_token(None, None)
    with pytest.raises(AuthenticationError):
        _require_mint_token("Bearer wrong", None)
    with pytest.raises(AuthenticationError):
        _require_mint_token("Bearer ", "   ")
    # A session JWT is not the service token.
    with pytest.raises(AuthenticationError):
        _require_mint_token("Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig", None)
    # Correct token passes via either header (constant-time compare).
    assert _require_mint_token("Bearer s3cr3t", None) is None
    assert _require_mint_token(None, "s3cr3t") is None
    assert _require_mint_token("Bearer s3cr3t", "wrong") is None  # Bearer wins


def test_credential_ref_single_use_and_ttl(
    client: TestClient, db: Session, user_factory, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Minted refs redeem once; a second consume returns None (never material
    twice). TTL is 60s. NOTE: `consume_credential_ref` is get-then-delete
    (non-atomic) — concurrent redeemers could both read before either deletes;
    reported as a defect, pinned here at the sequential level."""
    import datetime

    from tollms.api.keys.internal import (
        CREDENTIAL_REF_TTL_SECONDS,
        credref_cache_key,
    )
    from tollms.services.cache.manager import call_sync_strict, get_manager

    user_factory()
    pid = uuid.uuid4()
    ref, expires_at = _mint(pid)
    assert ref.startswith("vault:s3-cred:")
    assert (expires_at - datetime.datetime.now(datetime.timezone.utc)).total_seconds() <= CREDENTIAL_REF_TTL_SECONDS
    ttl = call_sync_strict(get_manager().ttl(credref_cache_key(ref)))
    assert ttl is not None and 0 < ttl <= CREDENTIAL_REF_TTL_SECONDS, ttl
    first = _consume(ref)
    assert first is not None and first.get("provider_id") == str(pid)
    assert _consume(ref) is None  # single-use: never redeemed twice
    assert _consume("vault:s3-cred:" + "0" * 32) is None


def _mint(pid):
    from tollms.api.keys.internal import mint_credential_ref
    from tollms.services.cache.manager import call_sync_strict

    async def _go():
        return await mint_credential_ref(pid, request_id="authz-t")

    return call_sync_strict(_go())


def _consume(ref):
    from tollms.api.keys.internal import consume_credential_ref
    from tollms.services.cache.manager import call_sync_strict

    async def _go():
        return await consume_credential_ref(ref)

    return call_sync_strict(_go())
