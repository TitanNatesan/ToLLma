"""Rate/budget bypass attempts (AUTHZ gap: budget bypass).

Both planes must enforce the same spend truth: an exhausted key denies on the
public gateway AND in-app chat, including when the Valkey counters are cold
(Postgres stored-spend fallback). Denials happen before any upstream dispatch.
"""

import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.exceptions import ForbiddenError
from tollms.services.api_keys import keys as key_engine
from tollms.services.adapters.base import ChatResult, StreamChunk

from ._helpers import raw_key


class _FakeAdapter:
    def __init__(self, calls: list) -> None:
        self._calls = calls

    async def chat(self, messages):
        self._calls.append(("chat", list(messages)))
        return ChatResult(text="ok", prompt_tokens=10, completion_tokens=5, total_tokens=15)

    async def chat_stream(self, messages):
        self._calls.append(("stream", list(messages)))
        yield StreamChunk(delta="ok", prompt_tokens=10, completion_tokens=5, total_tokens=15)


def _bind(monkeypatch: pytest.MonkeyPatch) -> list:
    # Canonical home: service.execute_unified delegates to
    # _shared.execute_unified, and the adapter is built via the _shared
    # module-global build_adapter (_shared.py:494). Patching
    # service.build_adapter misses the executing path (same object today —
    # service.build_adapter is _shared.build_adapter — but only _shared's
    # binding is read at call time), leaking to real DNS egress.
    from tollms.api.public_gateway import _shared as pg_shared
    from tollms.services.adapters import factory as gateway_factory

    assert pg_shared.build_adapter is gateway_factory.build_adapter
    adapter = _FakeAdapter([])
    monkeypatch.setattr(pg_shared, "build_adapter", lambda *a, **k: adapter)
    return adapter._calls


def _ref(p: dict) -> str:
    return f"{p['name']}/mock-model"


def _body(p: dict) -> dict:
    return {"model": _ref(p), "messages": [{"role": "user", "content": "hi"}]}


def test_chat_plane_enforces_same_budget_truth(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    """The in-app gate (`enforce_chat_policy`) denies exhausted keys with 403 —
    the historical gap where chat never wrote Valkey usage and exhausted keys
    kept generating."""
    from tollms.models.api_key import ApiKey
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel
    from tollms.services.gateway import key_policy as policy_engine

    user_factory()
    p = provider_factory("ChatB")
    m = model_factory(p["id"])
    _, kid = raw_key(client, name="ChatZero", policy={"max_budget_usd": "0"})
    key = db.get(ApiKey, uuid.UUID(kid))
    ctx = policy_engine.chat_key_context(db, key)
    provider = db.get(Provider, uuid.UUID(p["id"]))
    model = db.get(AIModel, uuid.UUID(m["id"]))
    with pytest.raises(ForbiddenError, match="budget"):
        policy_engine.enforce_chat_policy(
            db, ctx, provider, model, 10, Decimal("0.0001"),
            request_id=f"authz-{uuid.uuid4().hex[:8]}", client_ip="127.0.0.1",
            org_cap=policy_engine.org_cap_usd(db, ctx),
        )
    live_raw, _ = raw_key(client, name="ChatLive")
    live_key = db.scalars(select(ApiKey).where(
        ApiKey.key_hash == key_engine.hash_key(live_raw))).one()
    live_ctx = policy_engine.chat_key_context(db, live_key)
    policy_engine.enforce_chat_policy(
        db, live_ctx, provider, model, 10, Decimal("0.000001"),
        request_id=f"authz-{uuid.uuid4().hex[:8]}", client_ip="127.0.0.1",
        org_cap=policy_engine.org_cap_usd(db, live_ctx),
    )  # uncapped key passes the same gate
