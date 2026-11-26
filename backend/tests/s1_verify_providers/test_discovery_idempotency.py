"""Discovery idempotency (FUN-PRV-008): refresh caches, registers nothing twice.

Live-fetch path (explicit transport) is idempotent w.r.t. registration;
Valkey-hit path (transport=None) serves the cached payload with zero vendor
calls and recomputes new/registered counts live from the DB. Fakes only.
"""

import asyncio
import uuid

import httpx
from sqlalchemy.orm import Session

from tollms.api.models.schemas import ModelCreate
from tollms.api.models.service import create_model as _create_model
from tollms.api.providers.service import discover_provider_models
from tollms.models.registered_model import EndpointType
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import cache_invalidate_sync, get_manager


def _mock(models):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m} for m in models]})
        return httpx.Response(404, json={"error": "nope"})
    return httpx.MockTransport(handler)


def _info(mid):
    return {"model_id": mid, "name": mid, "endpoint_type": "chat_completions",
            "primary_endpoint": "chat_completions", "supported_endpoints": ["chat_completions"],
            "context_window": None, "max_output_tokens": None,
            "repository_model_key": None, "match_type": "fallback",
            "suggested": {"model_id": mid}, "repository_match": {}}


def test_live_refresh_idempotent_wrt_registration(db: Session, provider_factory) -> None:
    p = provider_factory(f"D-{uuid.uuid4().hex[:6]}", creds={"base_url": "http://mock"})
    pid = uuid.UUID(p["id"])
    cache_invalidate_sync(cache_keys.provider_models(pid))
    try:
        t = _mock(["disc-a", "disc-b"])
        first = asyncio.run(discover_provider_models(db, pid, t))
        assert (first.total, first.new_count, first.registered_count) == (2, 2, 0)
        _create_model(db, ModelCreate(provider_id=pid, model_id="disc-a", name="A",
                                      endpoint_type=EndpointType.CHAT_COMPLETIONS))
        second = asyncio.run(discover_provider_models(db, pid, t))
        assert (second.total, second.new_count, second.registered_count) == (2, 1, 1)
    finally:
        cache_invalidate_sync(cache_keys.provider_models(pid))


def test_cache_hit_serves_without_vendor_and_recomputes_counts(db: Session, provider_factory) -> None:
    p = provider_factory(f"C-{uuid.uuid4().hex[:6]}", creds={"base_url": "http://mock"})
    pid = uuid.UUID(p["id"])
    cache_invalidate_sync(cache_keys.provider_models(pid))
    try:
        payload = {"models": [_info("m1"), _info("m2")], "total": 2,
                   "last_discovery_at": "2026-01-01T00:00:00+00:00"}
        asyncio.run(get_manager().set(cache_keys.provider_models(pid), payload, ttl=900))
        hit = asyncio.run(discover_provider_models(db, pid, None))  # no transport -> cache
        assert (hit.total, hit.new_count, hit.registered_count) == (2, 2, 0)
        assert all("suggested" in str(vars(d)) for d in hit.discovered)
        _create_model(db, ModelCreate(provider_id=pid, model_id="m1", name="M1",
                                      endpoint_type=EndpointType.CHAT_COMPLETIONS))
        hit2 = asyncio.run(discover_provider_models(db, pid, None))
        assert (hit2.total, hit2.new_count, hit2.registered_count) == (2, 1, 1)
    finally:
        cache_invalidate_sync(cache_keys.provider_models(pid))
