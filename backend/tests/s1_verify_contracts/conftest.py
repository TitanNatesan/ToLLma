"""CONTRACTS cell fixtures: all Stage-1 internal routers on one bare app.

Mounts the exact router objects the platform deployable serves
(`apps/platform_app/main.py`), plus the canonical exception handlers so
status codes and error envelopes match production. Same-process TestClient:
no sockets, no schedulers. DB comes from the suite `db` fixture (isolated
test database); Valkey from the suite default (DB 15, flushed per test).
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

TEST_TOKEN = "contracts-pytest-token"


@pytest.fixture()
def iclient(db: Session, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Contract suite proves open-oracle behavior behind a valid token; the
    # no/wrong/unset-token 401/503 polarity lives in
    # tests/test_internal_auth_gates.py. Test-only token, never a secret.
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    app = FastAPI()
    register_handlers(app)
    for r in (keys_router, budgets_router, providers_router, repository_router,
              ledger_router, guardrail_router, summarize_router):
        app.include_router(r)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as client:
        yield client


@pytest.fixture()
def live_key(db: Session, user_factory) -> dict:
    """Real key row via the canonical service path; returns raw key + ids."""
    from tollms.api.keys import service as key_service
    from tollms.api.keys.schemas import ApiKeyCreate

    user = user_factory()
    _, raw = key_service.create_key(db, ApiKeyCreate(name="contracts"), uuid.UUID(user["id"]))
    return {"raw": raw, "user_id": user["id"]}


@pytest.fixture()
def live_provider(db: Session, user_factory) -> dict:
    """Real provider row (OPENAI type: no egress on create, no network)."""
    from tollms.api.providers import service as provider_service
    from tollms.api.providers.schemas import ProviderCreate
    from tollms.models.provider import ProviderType

    user = user_factory()
    row = provider_service.create_provider(
        db, ProviderCreate(name="contracts-prov", provider_type=ProviderType.OPENAI,
                           credentials={"api_key": "stub"}),
        user_id=uuid.UUID(user["id"]),
    )
    return {"id": str(row.id), "user_id": user["id"]}
