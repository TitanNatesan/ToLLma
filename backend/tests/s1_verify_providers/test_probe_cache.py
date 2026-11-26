"""FUN-PRV-012 probe-cache behavior: success + failure cached, secret-free.

Proves at the service seam (check_provider) and the S2 wiring seam
(probe_cache_key): second probe is served from Valkey with zero vendor
calls, explicit transports bypass the cache, and neither cache keys nor
cached values carry secret material. Fakes only.
"""

import asyncio
import uuid

import httpx

from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import get_manager
from tollms.services.provider_health import check_provider


class _OK:
    calls = 0

    def __init__(self, *a, **k):
        pass

    async def validate_credentials(self):
        type(self).calls += 1
        return True, "credentials valid", 12.0


class _BAD:
    calls = 0

    def __init__(self, *a, **k):
        pass

    async def validate_credentials(self):
        type(self).calls += 1
        return False, "bad key sk-SECRET123 invalid", 5.0


def _provider_row(db, secret="sk-SECRET123"):
    from tollms.core.crypto import encrypt
    from tollms.models.provider import Provider, ProviderType
    from tollms.models.user import User
    import json

    user = User(email=f"pc-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.flush()
    p = Provider(user_id=user.id, name=f"pc-{uuid.uuid4().hex[:8]}", provider_type=ProviderType.CUSTOM,
                 credentials_encrypted=encrypt(json.dumps({"api_key": secret, "base_url": "http://mock"})))
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def test_success_cached_second_probe_skips_vendor(db):
    from tollms.services.cache.manager import cache_invalidate_sync
    p = _provider_row(db)
    cache_invalidate_sync(cache_keys.provider_validation(p.id))
    _OK.calls = 0
    try:
        ok1, _, _ = asyncio.run(check_provider(db, p, adapter_factory=_OK))
        ok2, _, _ = asyncio.run(check_provider(db, p, adapter_factory=_OK))
    finally:
        cache_invalidate_sync(cache_keys.provider_validation(p.id))
    assert (ok1, ok2) == (True, True)
    assert _OK.calls == 1  # second served from Valkey


def test_failure_cached_and_scrubbed_no_secret_in_cache(db):
    from tollms.services.cache.manager import cache_invalidate_sync
    p = _provider_row(db, secret="sk-LIVESECRET999")
    cache_invalidate_sync(cache_keys.provider_validation(p.id))
    _BAD.calls = 0
    try:
        ok1, msg1, _ = asyncio.run(check_provider(db, p, adapter_factory=_BAD))
        ok2, _, _ = asyncio.run(check_provider(db, p, adapter_factory=_BAD))
        hit = asyncio.run(get_manager().get(cache_keys.provider_validation(p.id)))
        # Key itself is a UUID (never the secret); value is the scrubbed verdict.
        key = cache_keys.provider_validation(p.id)
    finally:
        cache_invalidate_sync(cache_keys.provider_validation(p.id))
    assert (ok1, ok2) == (False, False)
    assert _BAD.calls == 1  # failure cached: no hammering
    assert "sk-LIVESECRET999" not in msg1 and "[redacted]" in msg1
    blob = str(hit) + str(key)
    assert "sk-LIVESECRET999" not in blob and "SECRET" not in blob


def test_explicit_transport_always_probes_live(db):
    from tollms.services.cache.manager import cache_invalidate_sync
    p = _provider_row(db)
    cache_invalidate_sync(cache_keys.provider_validation(p.id))
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={}))
    _OK.calls = 0
    try:
        asyncio.run(check_provider(db, p, transport, adapter_factory=_OK))
        asyncio.run(check_provider(db, p, transport, adapter_factory=_OK))
    finally:
        cache_invalidate_sync(cache_keys.provider_validation(p.id))
    assert _OK.calls == 2


def test_s2_probe_cache_key_is_sha_and_carries_no_secret():
    from apps.runtime_app.wiring import probe_cache_key
    k = probe_cache_key("CUSTOM", 'inline:{"api_key": "sk-TOPSECRET"}')
    assert k.startswith("tollma:s2:probe:")
    assert "sk-TOPSECRET" not in k and "api_key" not in k
    # Same inputs -> same key (cache hits); different secret -> different key.
    assert probe_cache_key("CUSTOM", "inline:a") == probe_cache_key("CUSTOM", "inline:a")
    assert probe_cache_key("CUSTOM", "inline:a") != probe_cache_key("CUSTOM", "inline:b")
