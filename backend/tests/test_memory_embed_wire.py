"""Memory default-key -> deployment-ref wire rule (defect-a regression).

Live failure: ``test_wf_f_memory_eval_traces_live`` died in setup with
``EmbeddingModelNotFoundError: embedding model 'baai-bge-small-en-v1.5'
not found`` -- the sanitized registry key went on the embd wire, but embd
serves the raw deployment id case-sensitively (``BAAI/bge-small-en-v1.5``).

Rule (KB-consistent, 3 production sites: ``kb/service._embd_model_id``,
``embedding_models/service.test_embedding``, ``embedding_service/_resolve_target``):
the embd wire id is ``deployment_ref or model_key`` -- the bare registry key
is for rows/collections only, never the wire.

Hermetic: strict fake embd serves ONLY the deployment ref (404 otherwise,
mirroring live case-sensitivity). No live calls.
"""

import uuid

import httpx
import pytest
from sqlalchemy.orm import Session

from tollms.api.memory import service as memory_service
from tollms.api.memory.schemas import MemoryCreate
from tollms.core.config import get_settings
from tollms.core.exceptions import ValidationError
from tollms.models.embedding_mappings import MemoryFactEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.services.embeddings.client import EmbdClient
from tollms.services.embeddings.errors import EmbeddingModelNotFoundError
from tollms.services.embedding_mappings.mapping import collection_name_for

RAW_REF = "TestOrg/test-raw-deploy-id"  # deployment id, != sanitized key
DIMS = 384


@pytest.fixture()
def platform_default_row(db: Session) -> EmbeddingModel:
    row = EmbeddingModel(
        model_key=get_settings().embedding_platform_default,
        provider="local", deployment_ref=RAW_REF,
        dimensions=DIMS, status="active")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _strict_fake_embd(**kw) -> tuple[EmbdClient, dict]:
    """Fake embd with live case-sensitivity: only RAW_REF embeds, else 404."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = __import__("json").loads(request.content.decode())
        seen["model"] = body.get("model")
        if body.get("model") != RAW_REF:
            return httpx.Response(404, json={"error": {"code": "MODEL_NOT_FOUND"}})
        vec = [0.01] * DIMS
        return httpx.Response(200, json={"embeddings": [vec], "dimensions": DIMS})

    transport = httpx.MockTransport(handler)
    return EmbdClient(base_url="http://fake-embd:8002", transport=transport,
                      **kw), seen


def test_memory_queue_resolves_default_key_to_deployment_ref(
        client, db: Session, user_factory, platform_default_row) -> None:
    """End-to-end pin: memory fact -> queued row for the default space ->
    registry maps the default key to the deployment ref -> fake embd wire
    carries the ref, and the bare key 404s (the live failure mode)."""
    from sqlalchemy import select

    user = user_factory()
    uid = uuid.UUID(user["id"])

    # 1. Memory write resolves the platform default through the registry.
    out = memory_service.create_memory(
        db, MemoryCreate(
            scope_type="user", scope_id=uid, content="wire rule fact"),
        uid)
    row = db.scalar(select(MemoryFactEmbedding).where(
        MemoryFactEmbedding.fact_id == out["id"]))
    assert row is not None and row.indexing_status == "queued"
    assert row.embedding_model_id == platform_default_row.id
    # Queue collections keep the sanitized key (Qdrant-safe), never the ref.
    assert row.collection_name == collection_name_for(
        platform_default_row.model_key, "memory_facts")

    # 2. Canonical registry resolution maps default key -> deployment ref.
    from tollms.api.embedding_service import service as mgmt_service
    reg_key, embd_id = mgmt_service._resolve_target(
        db, get_settings().embedding_platform_default)
    assert reg_key == platform_default_row.model_key
    assert embd_id == RAW_REF != platform_default_row.model_key

    # 3. The resolved wire id embeds cleanly on a strict (live-like) fake.
    import asyncio
    fake, seen = _strict_fake_embd()
    res = asyncio.run(fake.embed_texts(embd_id, ["ok"], kind="query"))
    assert res["dimensions"] == DIMS
    assert seen["model"] == RAW_REF

    # 4. The bare registry key 404s on the same fake (live failure mode).
    with pytest.raises(EmbeddingModelNotFoundError):
        asyncio.run(fake.embed_texts(platform_default_row.model_key,
                                     ["ok"], kind="query"))


def test_resolve_memory_model_rejects_missing_default(db: Session) -> None:
    """No default row -> fail closed (never silently switch spaces)."""
    uid = uuid.uuid4()
    with pytest.raises(ValidationError):
        memory_service.resolve_memory_model(db, "user", uid)
