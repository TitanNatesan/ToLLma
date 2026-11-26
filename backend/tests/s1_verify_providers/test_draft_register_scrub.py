"""PRV-DEF-001 regression: draft-validate + register scrub secret material.

Defect: api/providers/service.draft_validate returned the adapter message
verbatim (no sanitize_validation_message), and register_provider persisted
the caller-supplied validation_message verbatim — while check_provider and
the S2 probe path both sanitized. An adapter/transport error echoing the
credential would round-trip into the response and into the stored row.
Fix: sanitize on both paths. Fakes only.
"""

import asyncio

from tollms.models.provider import ProviderType
from tollms.api.providers import service as providers_service


class _EchoAdapter:
    """Adapter whose failure text echoes the credential (worst case)."""

    def __init__(self, credentials=None, *a, **k):
        self._creds = credentials or {}

    async def validate_credentials(self):
        raise RuntimeError(f"dial failed with key sk-ECHOSECRET1 ({self._creds.get('api_key')})")

    async def discover_models(self):
        return []


def test_draft_validate_scrubs_echoed_secret(monkeypatch) -> None:
    monkeypatch.setattr(providers_service, "build_adapter",
                        lambda *a, **k: _EchoAdapter(a[2] if len(a) > 2 else {}))
    valid, message, _, _ = asyncio.run(providers_service.draft_validate(
        ProviderType.CUSTOM, {"api_key": "sk-ECHOSECRET1", "base_url": "http://mock"}))
    assert valid is False
    assert "sk-ECHOSECRET1" not in message and "[redacted]" in message


def test_register_scrubs_validation_message(db, provider_factory) -> None:
    from tollms.api.providers.schemas import ProviderRegister
    from tollms.models.provider import Provider
    from tollms.models.user import User
    import uuid

    user = User(email=f"scrub-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.flush()
    data = ProviderRegister(
        name=f"scrub-{uuid.uuid4().hex[:6]}", provider_type=ProviderType.CUSTOM,
        credentials={"api_key": "k", "base_url": "http://mock"},
        validation_status="valid",
        validation_message="ok but leaked sk-ECHOSECRET2 here",
        models=[],
    )
    provider, _, _ = providers_service.register_provider(db, data, user_id=user.id)
    row = db.get(Provider, provider.id)
    assert "sk-ECHOSECRET2" not in (row.validation_message or "")
    assert "[redacted]" in (row.validation_message or "")
