"""Credential rotation/revocation (FUN-PRV-003/004): rotation invalidates cache.

Rotation via PATCH resets validation state, clears the cached verdict so
the next validate re-probes (no stale valid), and the old secret is
unrecoverable. Delete soft-deletes with 404-oracle on every read path.
Fakes only.
"""

import asyncio
import uuid

from sqlalchemy.orm import Session

from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import cache_invalidate_sync, get_manager


class _CountingOK:
    calls = 0

    def __init__(self, *a, **k):
        pass

    async def validate_credentials(self):
        type(self).calls += 1
        return True, "credentials valid", 1.0


def _row(db, name):
    from tollms.core.crypto import encrypt
    from tollms.models.provider import Provider, ProviderType
    from tollms.models.user import User
    import json

    user = User(email=f"{name}-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.flush()
    p = Provider(user_id=user.id, name=name, provider_type=ProviderType.CUSTOM,
                 credentials_encrypted=encrypt(json.dumps({"api_key": "sk-OLD", "base_url": "http://mock"})))
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def test_rotation_clears_validation_cache_forces_reprobe(db: Session):
    from tollms.api.providers.service import update_provider
    from tollms.api.providers.schemas import ProviderUpdate
    from tollms.models.provider import Provider
    from tollms.services.provider_health import check_provider

    p = _row(db, f"rot-{uuid.uuid4().hex[:6]}")
    _CountingOK.calls = 0
    try:
        ok, _, _ = asyncio.run(check_provider(db, p, adapter_factory=_CountingOK))
        assert ok is True and _CountingOK.calls == 1
        cached = asyncio.run(get_manager().get(cache_keys.provider_validation(p.id)))
        assert isinstance(cached, dict) and cached["valid"] is True

        update_provider(db, p.id, ProviderUpdate(credentials={"api_key": "sk-NEW", "base_url": "http://mock"}))
        row = db.get(Provider, p.id)
        assert row.validation_status == "unknown"  # stale verdict wiped
        assert asyncio.run(get_manager().get(cache_keys.provider_validation(p.id))) is None  # cache invalidated

        ok2, _, _ = asyncio.run(check_provider(db, row, adapter_factory=_CountingOK))
        assert ok2 is True and _CountingOK.calls == 2  # re-probed, not served stale
    finally:
        cache_invalidate_sync(cache_keys.provider_validation(p.id))


def test_revoked_provider_validate_oracles_404(db: Session, provider_factory):
    import asyncio as _aio
    from tollms.api.providers.service import delete_provider, validate_provider
    from tollms.core.exceptions import NotFoundError
    import pytest as _pytest

    p = provider_factory(f"del-{uuid.uuid4().hex[:6]}", creds={"api_key": "k", "base_url": "http://mock"})
    delete_provider(db, uuid.UUID(p["id"]))
    with _pytest.raises(NotFoundError):
        _aio.run(validate_provider(db, uuid.UUID(p["id"])))
