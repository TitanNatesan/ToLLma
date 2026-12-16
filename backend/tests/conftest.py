"""Pytest fixtures: isolated tollms_test database on the compose postgres."""

import hashlib
import os
import uuid

# Test Valkey isolation: the dev server and live users share Valkey DB 0
# (sessions, verify nonces, cache), and the compose environment pins
# VALKEY_DB=0, so setdefault would be a no-op. An explicit non-zero
# VALKEY_DB always wins. Otherwise derive the DB (stable 1..15) from the
# test database name, so an isolated TOLLMS_TEST_DB run never forces the
# shared DB 15: parallel runs get distinct Valkey DBs by construction.
if not os.environ.get("VALKEY_DB") or os.environ["VALKEY_DB"] == "0":
    _test_db = os.environ.get("TOLLMS_TEST_DB", "tollms_test")
    _digest = hashlib.sha256(_test_db.encode()).hexdigest()
    os.environ["VALKEY_DB"] = str(1 + int(_digest, 16) % 15)

# Provider-runtime boot gate (fail-fast): platform create_app refuses to boot
# without PROVIDER_RUNTIME_BASE_URL unless the embedded offline transport is
# explicitly opted in. The suite runs offline (same-process execution core),
# so opt in BEFORE any tollms/app import below instantiates Settings.
# setdefault: an explicitly armed run (URL set by the harness) still wins via
# _runtime_mode precedence (URL checked first); monkeypatch restores this
# value after any test that toggles the flag.
os.environ.setdefault("PROVIDER_RUNTIME_ALLOW_EMBEDDED", "true")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from tollms.core.config import get_settings
from tollms.core.deps import get_db
from tollms.db.base import Base
from apps.platform_app.main import app as platform_app


def _test_db_name() -> str:
    # Isolated runs (parallel agents) set TOLLMS_TEST_DB to avoid sharing the
    # default tollms_test database. Defaults preserve existing behavior.
    return os.environ.get("TOLLMS_TEST_DB", "tollms_test")


def _test_url() -> str:
    s = get_settings()
    return f"postgresql+psycopg://{s.postgres_user}:{s.postgres_password}@{s.postgres_host}:{s.postgres_port}/{_test_db_name()}"


def _admin_url() -> str:
    return _test_url().rsplit("/", 1)[0] + "/postgres"


@pytest.fixture(scope="session")
def _database() -> str:
    admin = create_engine(_admin_url(), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        name = _test_db_name()
        conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    url = _test_url()
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    return url


@pytest.fixture()
def db(_database: str):
    engine = create_engine(_database)
    TestingSession = sessionmaker(bind=engine)
    session: Session = TestingSession()
    yield session
    session.close()
    # Soft-deletes linger but are filtered; hard-clean tables between tests.
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
    engine.dispose()


@pytest.fixture()
def client(db: Session):
    def _override():
        yield db

    # Boot the platform app (superset of the retired monolith surface).
    platform_app.dependency_overrides[get_db] = _override
    with TestClient(platform_app) as c:
        yield c
    platform_app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _flush_cache():
    """Keep cache-using tests hermetic: Valkey never leaks state between tests."""
    yield
    try:
        from tollms.services.cache.manager import cache_invalidate_sync
        from tollms.services.cache.metrics import metrics

        cache_invalidate_sync("tollma:*")
        metrics.reset()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _reset_summarizer_global():
    """Suite-wide summarizer hygiene: compaction's injectable summarizer is
    module-global mutable state, and per-file reset fixtures are opt-in — one
    forgetful module would silently redirect every later summary through its
    fake. Resetting here (pre- and post-test) makes cross-module isolation
    the default instead of a per-file convention."""
    from tollms.api.conversations import compaction

    compaction.reset_summarizer()
    yield
    compaction.reset_summarizer()


@pytest.fixture(autouse=True)
def _generation_test_sessions(db: Session):
    """Background generation tasks must write to the test database, not the
    real one: bind the generation engine to the test engine for each test."""
    from sqlalchemy.orm import sessionmaker

    from tollms.services import generation as generation_engine

    maker = sessionmaker(bind=db.get_bind())
    previous = generation_engine.manager._sessions
    generation_engine.manager.configure(maker)
    yield
    generation_engine.manager.configure(previous)


@pytest.fixture()
def user_factory(client: TestClient):
    def _make(email: str = "u@tollma.ai", password: str = "Password123", **kw) -> dict:
        kw.setdefault("age_confirmed", True)
        r = client.post("/auth/signup", json={"email": email, "password": password, **kw})
        assert r.status_code == 200, r.text
        body = r.json()
        # Feature suites exercise gated routes, not verification itself: hand
        # back a verified user. The signup response body is unchanged, so
        # tests asserting the unverified signup payload still pass.
        token = body.get("debug_verification_token")
        if token:
            v = client.get("/auth/verify", params={"token": token})
            assert v.status_code == 200, v.text
            client._authed = True  # type: ignore[attr-defined]
            return v.json()["user"]
        client._authed = True  # type: ignore[attr-defined]
        return body["user"]

    return _make


def _ensure_authed(client: TestClient, user_factory) -> None:
    if not getattr(client, "_authed", False):
        user_factory()
        client._authed = True  # type: ignore[attr-defined]


@pytest.fixture()
def provider_factory(client: TestClient, user_factory):
    def _make(name: str = "P", ptype: str = "CUSTOM", creds: dict | None = None, **kw) -> dict:
        _ensure_authed(client, user_factory)
        r = client.post(
            "/api/v1/providers",
            json={"name": name, "provider_type": ptype, "credentials": creds or {"base_url": "http://mock"}, **kw},
        )
        assert r.status_code == 201, r.text
        return r.json()

    return _make


@pytest.fixture()
def model_factory(client: TestClient, user_factory):
    def _make(provider_id: str, **kw) -> dict:
        _ensure_authed(client, user_factory)
        payload = {
            "provider_id": provider_id,
            "model_id": "mock-model",
            "name": "Mock",
            "endpoint_type": "chat_completions",
            "input_price": "2.5",
            "output_price": "10",
            **kw,
        }
        r = client.post("/api/v1/models", json=payload)
        assert r.status_code == 201, r.text
        return r.json()

    return _make


def seed_kb_chunk_id(db: Session, embedding_model_id) -> "uuid.UUID":
    """Real chunk row for mapping-table tests.

    ``kb_chunk_embeddings.chunk_id`` is a CASCADE FK to ``kb_chunks.id``
    (Phase 4 tightened the P3 bare UUID), so mapping tests must seed a live
    KB -> document -> chunk chain instead of random UUIDs.
    """
    import uuid as _uuid

    from tollms.models.kb import KbChunk, KbDocument, KnowledgeBase
    from tollms.models.user import User

    user = User(email=f"seed-{_uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.flush()
    kb = KnowledgeBase(owner_user_id=user.id, name="seed",
                       embedding_model_id=embedding_model_id)
    db.add(kb)
    db.flush()
    doc = KbDocument(kb_id=kb.id, filename="s.txt", mime="text/plain",
                     size_bytes=1, storage_uri="kb://seed",
                     content_hash=_uuid.uuid4().hex, version_no=1)
    db.add(doc)
    db.flush()
    chunk = KbChunk(doc_id=doc.id, chunk_no=0, chars="seed", token_count=1)
    db.add(chunk)
    db.flush()
    return chunk.id


def seed_memory_fact_id(db: Session) -> "uuid.UUID":
    """Real fact row for mapping-table tests.

    ``memory_fact_embeddings.fact_id`` is a CASCADE FK to ``memory_facts.id``
    (Phase 6 tightened the P3 bare UUID), so mapping tests must seed a live
    fact instead of random UUIDs.
    """
    import uuid as _uuid

    from tollms.models.memory import MemoryFact
    from tollms.models.user import User

    user = User(email=f"seed-{_uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.flush()
    fact = MemoryFact(scope_type="user", scope_id=user.id,
                      content_cipher="seed", provenance={})
    db.add(fact)
    db.flush()
    return fact.id
