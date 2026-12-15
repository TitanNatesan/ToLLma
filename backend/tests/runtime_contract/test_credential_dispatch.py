"""Credential ref dispatch: broker refs redeem, local refs resolve, garbage fails closed.

Hermetic: fakes only, no network, no DB, no Valkey.
"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from tollms.core.exceptions import ValidationError

from apps.runtime_app.credentials import (
    CredentialProviderRouter,
    LocalCredentialProvider,
    ResolvedCredentials,
)
from apps.runtime_app.main import create_app
from apps.runtime_app.schemas import CredentialRef

from .conftest import FakeCredentialProvider, PROVIDER_ID


def _ref(ref: str) -> CredentialRef:
    return CredentialRef(
        ref=ref,
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    )


class _RecordingProvider:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def resolve(self, ref, *, request_id, purpose):
        self.calls.append({"ref": ref.ref, "request_id": request_id, "purpose": purpose})
        return ResolvedCredentials(
            credentials={"api_key": "fake"},
            provider_type="OPENAI",
            provider_id=PROVIDER_ID,
        )


def _resolve(router, ref: str):
    return asyncio.run(
        router.resolve(_ref(ref), request_id="req-1", purpose="invoke")
    )


def test_broker_ref_routes_to_broker_only():
    local, broker = _RecordingProvider(), _RecordingProvider()
    router = CredentialProviderRouter(local=local, broker=broker)
    resolved = _resolve(router, "vault:s3-cred:abc")
    assert isinstance(resolved, ResolvedCredentials)
    assert [c["ref"] for c in broker.calls] == ["vault:s3-cred:abc"]
    assert broker.calls[0]["request_id"] == "req-1"
    assert broker.calls[0]["purpose"] == "invoke"
    assert local.calls == []


def test_local_ref_routes_to_local_only():
    local, broker = _RecordingProvider(), _RecordingProvider()
    router = CredentialProviderRouter(local=local, broker=broker)
    ref = f"provider:{PROVIDER_ID}"
    resolved = _resolve(router, ref)
    assert isinstance(resolved, ResolvedCredentials)
    assert [c["ref"] for c in local.calls] == [ref]
    assert broker.calls == []


def test_garbage_ref_routes_to_local_validation_error():
    broker = _RecordingProvider()
    router = CredentialProviderRouter(
        local=LocalCredentialProvider(platform_base_url=""),
        broker=broker,
    )
    with pytest.raises(ValidationError, match="unsupported credential ref"):
        _resolve(router, "not-a-credential-ref")
    assert broker.calls == []


def test_create_app_wires_router_as_default():
    app = create_app()
    assert isinstance(app.state.credential_provider, CredentialProviderRouter)


def test_injected_provider_overrides_router():
    injected = FakeCredentialProvider()
    app = create_app(credential_provider=injected)
    assert app.state.credential_provider is injected
