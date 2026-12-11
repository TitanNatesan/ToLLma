"""RAG local pipeline: Qwen3-VL-Embedding-2B (2048d) + PaddleOCR provenance.

Hermetic (no live embd/ocr/qdrant): the guard transport below only answers
for the internal hosts (embd:8002, ocr:8003) and the store is in-memory.
Completion of the ingest -> embed -> upsert -> retrieve run through these
fakes proves the RAG path makes zero calls to any non-embd/ocr endpoint
(LLM isolation: gateway/OpenWebUI adapters are never touched).
"""

import asyncio
import re
from types import SimpleNamespace

import httpx
import pytest

from tollms.core.config import get_settings
from tollms.core.exceptions import ValidationError
from tollms.services.embeddings.client import EmbdClient
from tollms.services.embeddings.errors import (
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
)
from tollms.services.kb import chunking as C
from tollms.services.kb import ingestion as I
from tollms.services.kb import indexing as X
from tollms.services.kb import retrieval as RV
from tollms.services.kb.qdrant_store import (
    InMemoryQdrantStore,
    check_space,
    collection_name,
)
from tollms.services.ocr.client import OcrClient

QWEN_KEY = "qwen3-vl-embedding-2b"
QWEN_DIMS = 2048
# Explicit legacy-space fakes above: the old 2048d/768d collections coexist
# untouched. The platform default below is the only default assertion.
BGE_KEY = "baai-bge-small-en-v1.5"
QWEN = SimpleNamespace(model_key=QWEN_KEY, dimensions=QWEN_DIMS,
                       metric="cosine")
LEGACY768 = SimpleNamespace(model_key="legacy-768", dimensions=768,
                            metric="cosine")
OCR_BUNDLE = "pp-ocrv5-mobile"

OCR_TEXT = ("paddle extraction result alpha beta gamma delta epsilon zeta "
            "eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau "
            "upsilon phi chi psi omega " * 6)


def qwen_vec(seed: float = 0.5) -> list[float]:
    return [float(seed)] * QWEN_DIMS


# ---------------------------------------------------------------- registry/config


def test_platform_default_is_bge_small_key():
    # Dynamic: the code default is the bge-small registry key (operator
    # .env overrides still win at runtime via the Settings alias chain).
    from tollms.core.config import Settings
    assert (Settings.model_fields["embedding_platform_default"].default
            == BGE_KEY)


def test_backend_rag_defaults_are_internal(monkeypatch):
    # The shared .env carries a legacy empty OCR_BASE_URL (third-party slot
    # on the ocr service): empty must fall back to the internal default.
    monkeypatch.setenv("OCR_BASE_URL", "")
    from tollms.core.config import Settings

    s = Settings()
    assert s.embedding_provider == "internal"
    assert s.embedding_base_url == "http://embd:8002"
    assert s.ocr_provider == "internal"
    assert s.ocr_base_url == "http://ocr:8003"
    # ocr_model removed from Settings (backend/src/tollms/core/config.py:182-187
    # has no ocr_model field; OcrClient reads URL/token only
    # backend/src/tollms/services/ocr/client.py:34-45). Backend records the
    # service-reported model as IngestResult.model provenance
    # (backend/src/tollms/services/kb/ingestion.py:137,229), already asserted
    # at test_rag_local_pipeline.py:258 (res.model == paddleocr-local:bundle).


def test_url_env_fallbacks(monkeypatch):
    """Canonical *_BASE_URL wins; legacy *_URL is the fallback; empty canonical
    means the internal default (config._empty_url_uses_default), never a
    fallthrough to the legacy alias."""
    from tollms.services.embeddings import client as embd_mod
    from tollms.services.ocr import client as ocr_mod

    try:
        monkeypatch.setenv("EMBEDDING_BASE_URL", "http://custom-embd:8002")
        monkeypatch.setenv("EMBD_URL", "http://legacy-embd:8002")
        monkeypatch.setenv("OCR_BASE_URL", "http://custom-ocr:8003")
        monkeypatch.setenv("OCR_URL", "http://legacy-ocr:8003")
        get_settings.cache_clear()  # Settings is lru_cached: re-read the env
        assert embd_mod._base_url() == "http://custom-embd:8002"
        assert ocr_mod.OcrClient()._base_url == "http://custom-ocr:8003"
        monkeypatch.delenv("EMBEDDING_BASE_URL")
        monkeypatch.delenv("OCR_BASE_URL")
        get_settings.cache_clear()
        assert embd_mod._base_url() == "http://legacy-embd:8002"
        assert ocr_mod.OcrClient()._base_url == "http://legacy-ocr:8003"
        monkeypatch.setenv("OCR_BASE_URL", "")
        get_settings.cache_clear()
        assert ocr_mod.OcrClient()._base_url == "http://ocr:8003"
    finally:
        get_settings.cache_clear()


def test_no_legacy_model_strings_in_rag_path():
    """No hardcoded nomic/768/qwen-vl-ocr defaults in the backend RAG path."""
    import pathlib

    roots = ["services/embeddings/client.py", "services/ocr/client.py",
             "services/ocr/routing.py", "services/kb/ingestion.py",
             "services/kb/retrieval.py", "services/kb/indexing.py",
             "services/kb/qdrant_store.py", "api/kb/service.py",
             "api/embedding_models/service.py", "models/embedding_models.py",
             "core/config.py", "api/embedding_service/service.py",
             "api/embedding_service/schemas.py",
             "api/embedding_service/router.py"]
    base = pathlib.Path(__file__).resolve().parent.parent / "src" / "tollms"
    for rel in roots:
        text = (base / rel).read_text()
        assert "qwen-vl-ocr" not in text, rel
        assert "nomic" not in text.lower(), rel
        # Dims are verified live via probe/status, never hardcoded.
        assert "2048" not in text and "768" not in text, rel
        assert not re.search(r"(?<![0-9a-zA-Z_])384(?![0-9a-zA-Z_])", text), rel


# ---------------------------------------------------------------- EmbdClient.embed_image


def _embd_transport(status: int = 200, dims: int = QWEN_DIMS,
                   malformed: bool = False):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = request.content
        if malformed:
            return httpx.Response(200, json={"nope": True})
        return httpx.Response(status, json={
            "model_key": QWEN_KEY, "dimensions": dims,
            "embeddings": [qwen_vec()], "tokens": 0})

    return httpx.MockTransport(handler), seen


def test_embed_image_posts_joint_space_shape():
    import json as _json

    transport, seen = _embd_transport()
    client = EmbdClient(base_url="http://embd:8002", transport=transport)
    out = asyncio.run(client.embed_image(QWEN_KEY, ["aGVsbG8="],
                                         instruction="Represent the image"))
    assert seen["path"] == "/v1/embed-image"
    body = _json.loads(seen["body"])
    assert body == {"model_key": QWEN_KEY, "images_b64": ["aGVsbG8="],
                    "instruction": "Represent the image"}
    assert out["dimensions"] == QWEN_DIMS and len(out["embeddings"][0]) == QWEN_DIMS


def test_embed_image_taxonomy_matches_embed():
    transport, _ = _embd_transport(status=404)
    with pytest.raises(EmbeddingModelNotFoundError):
        asyncio.run(EmbdClient(base_url="http://embd:8002",
                               transport=transport).embed_image(QWEN_KEY, ["eA=="]))
    from tollms.services.embeddings.errors import EmbeddingError

    transport, _ = _embd_transport(status=500)
    with pytest.raises(EmbeddingError):
        asyncio.run(EmbdClient(base_url="http://embd:8002",
                               transport=transport).embed_image(QWEN_KEY, ["eA=="]))
    transport, _ = _embd_transport(malformed=True)
    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(EmbdClient(base_url="http://embd:8002",
                               transport=transport).embed_image(QWEN_KEY, ["eA=="]))


# ---------------------------------------------------------------- 2048-dim space mechanics


def test_qwen_collection_auto_creation_pins_2048_cosine():
    store = InMemoryQdrantStore()
    name = store.ensure_collection(QWEN)
    assert name == f"kb_chunks__{QWEN_KEY}" == collection_name(QWEN_KEY)
    assert store._spaces[name] == (QWEN_DIMS, "cosine", QWEN_KEY)


def test_768_vs_2048_mixing_refused():
    store = InMemoryQdrantStore()
    col = store.ensure_collection(QWEN)
    with pytest.raises(ValidationError):
        check_space(col, QWEN, [0.1] * 768)  # right pin, wrong dims
    # Cross-space query refused at the store: legacy pin vs 2048 collection.
    store.ensure_collection(LEGACY768)
    with pytest.raises(ValidationError):
        asyncio.run(store.search(
            col, qwen_vec(), model=LEGACY768,
            tenant={"user_id": "u", "org_id": ""},
            allowed_ids={"c"}, top_k=5))
    with pytest.raises(ValidationError):
        asyncio.run(store.upsert(col, [{"id": "p1", "vector": [0.1] * 768,
                                        "payload": {
                                            "org_id": "", "user_id": "u",
                                            "kb_id": "k", "doc_id": "d",
                                            "chunk_id": "c",
                                            "embedding_model_id": QWEN_KEY}}]))


# ---------------------------------------------------------------- LLM isolation (guard transport)


class _GuardTransport(httpx.AsyncBaseTransport):
    """Default-deny: only the internal embd/ocr hosts answer; anything else
    (OpenWebUI, CUSTOM gateways, public APIs) raises."""

    ALLOWED = {"embd", "ocr"}

    def __init__(self) -> None:
        self.hits: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host or ""
        if host not in self.ALLOWED:
            raise AssertionError(f"RAG path called non-local host: {host}")
        self.hits.append(f"{host}{request.url.path}")
        if host == "ocr":
            return httpx.Response(200, json={"results": [{
                "doc_id": "guard-doc", "status": "ok", "result": {
                    "adapter": "paddleocr-local", "model": OCR_BUNDLE,
                    "text": OCR_TEXT, "pages": [], "tables": [],
                    "headings": []}}]})
        return httpx.Response(200, json={
            "model_key": QWEN_KEY, "dimensions": QWEN_DIMS,
            "embeddings": [qwen_vec()], "tokens": 0})


def test_rag_path_never_leaves_embd_ocr():
    """Static: RAG modules import no LLM/gateway adapters (only local
    attachment storage). Runtime: the full run below completes on the
    default-deny transport."""
    import pathlib

    base = pathlib.Path(__file__).resolve().parent.parent / "src" / "tollms"
    for rel in ("services/kb/ingestion.py", "services/kb/retrieval.py",
                "services/kb/indexing.py", "services/kb/qdrant_store.py",
                "services/embeddings/client.py", "services/ocr/client.py",
                "api/kb/service.py"):
        text = (base / rel).read_text()
        for banned in ("gateway.factory", "gateway.dispatch",
                       "gateway.adapters", "build_adapter"):
            assert banned not in text, f"{rel} imports {banned}"


def test_ingest_embed_retrieve_hermetic_run():
    guard = _GuardTransport()
    ocr = OcrClient(base_url="http://ocr:8003", transport=guard)
    embd = EmbdClient(base_url="http://embd:8002", transport=guard)

    async def run():
        res = await I.ingest_document(
            filename="scan.png", content_type="image/png",
            data=b"\x89PNG\r\n\x1a\n" + b"\x00" * 200,
            extraction_service=ocr, force_ocr=True)
        I.require_indexable(res)
        assert res.model == f"paddleocr-local:{OCR_BUNDLE}"
        chunks = C.chunk_text(
            res.text, C.ChunkingConfig(), doc_id="d1", version_no=1,
            method=res.method or "ocr")
        for i, ch in enumerate(chunks):
            ch.metadata_["chunk_id"] = f"hermetic-c{i}"

        async def embed(texts: list[str]) -> list[list[float]]:
            out = []
            for _ in texts:
                r = await embd.embed(QWEN_KEY, ["q"], kind="document")
                assert r["dimensions"] == QWEN_DIMS
                out.append(r["embeddings"][0])
            return out

        store: InMemoryQdrantStore = InMemoryQdrantStore()
        report = await X.index_chunks(
            chunks, model=QWEN, doc_id="d1", kb_id="kb1",
            tenant={"user_id": "u1", "org_id": ""}, embed=embed,
            store=store, mappings=X.InMemoryMappingStore())
        report.raise_on_total_failure()

        async def authorized():
            return {f"hermetic-c{i}": {"doc_id": "d1", "chunk_no": i,
                                       "page": None, "page_no": None,
                                       "section": None}
                    for i in range(len(chunks))}

        texts = {f"hermetic-c{i}": chunks[i].chars
                 for i in range(len(chunks))}

        async def load_texts(ids: list[str]) -> dict[str, str]:
            return {cid: texts[cid] for cid in ids}

        async def embed_query(_q: str) -> list[float]:
            r = await embd.embed(QWEN_KEY, [_q], kind="query")
            return r["embeddings"][0]

        return await RV.retrieve(
            RV.RetrievalRequest(query="paddle alpha", kb_id="kb1"),
            model=QWEN, collection=collection_name(QWEN_KEY),
            tenant={"user_id": "u1", "org_id": ""}, kb_ids={"kb1"},
            authorized_chunks=authorized, load_texts=load_texts,
            embed_query=embed_query, store=store)

    result = asyncio.run(run())
    assert result.citations, "hermetic run must retrieve citations"
    assert result.model_key == QWEN_KEY
    hosts = {h.split("/")[0] for h in guard.hits}
    assert hosts <= {"embd", "ocr"} and "ocr" in hosts and "embd" in hosts
