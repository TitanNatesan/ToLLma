"""Phase 4 KB/RAG services (4.2-4.10): hermetic unit tests (fakes only).

Isolation: run with ``TOLLMS_TEST_DB=tollms_test_p4r VALKEY_DB=14``
(conftest honors both; these tests touch neither - pure unit through
injected callables). Live Qdrant: ``test_qdrant_availability`` probes and
reports the verdict without failing (no live vector store in CI).
"""

import asyncio
import hashlib

import pytest

from tollms.core.exceptions import ValidationError
from types import SimpleNamespace
from tollms.services.kb import chunking as C
from tollms.services.kb import eval as E
from tollms.services.kb import ingestion as I
from tollms.services.kb import indexing as X
from tollms.services.kb import rag as R
from tollms.services.kb import retrieval as RV
from tollms.services.kb import sweeper as S
from tollms.services.kb.qdrant_store import (
    InMemoryQdrantStore,
    ScoredPoint,
    build_filter,
    check_payload,
    qdrant_status,
)

MODEL = SimpleNamespace(model_key="t4", dimensions=4, metric="cosine")
MODEL_B = SimpleNamespace(model_key="other", dimensions=4, metric="cosine")
TENANT_A = {"user_id": "u-a", "org_id": ""}
COL = "kb_chunks__t4"


def vec(seed: int = 1) -> list[float]:
    return [float(seed), 0.0, 0.0, 0.0]


async def const_vec(v: list[float], _query: str) -> list[float]:
    return v


# ---------------------------------------------------------------- ingestion


def test_validate_rejects_empty_oversize_badtype():
    with pytest.raises(ValidationError):
        I.validate_file("d.pdf", "application/pdf", b"")
    with pytest.raises(ValidationError):
        I.validate_file("d.pdf", "application/pdf",
                        b"%PDF" + b"x" * (I.max_doc_bytes() + 1))
    with pytest.raises(ValidationError):
        I.validate_file("d.exe", "application/x-sh", b"MZbinary")


def test_validate_sniff_mismatch_and_allowlist():
    with pytest.raises(ValidationError):
        I.validate_file("d.pdf", "application/pdf", b"not a pdf at all....")
    meta = I.validate_file("note.txt", "text/plain", b"hello world, enough text here")
    assert meta.content_hash == hashlib.sha256(b"hello world, enough text here").hexdigest()
    assert meta.file_type == "document"


def test_native_ingest_ready_and_normalized():
    data = b"x" * 500 + b" alpha beta gamma " * 40
    res = asyncio.run(I.ingest_document(
        filename="note.txt", content_type="text/plain", data=data))
    assert res.status == "ready"
    assert res.method == "native-text"
    assert len(res.text) >= 200


def test_failed_result_never_indexable():
    failed = I.IngestResult(
        status="failed",
        source=I.SourceMetadata(filename="x.pdf", mime="application/pdf",
                                size_bytes=10, content_hash="h",
                                file_type="document"),
        error="no text", error_code="VALIDATION_ERROR")
    assert failed.status == "failed"
    with pytest.raises(ValidationError):
        I.require_indexable(failed)


def test_ocr_required_without_service_fails_closed():
    res = asyncio.run(I.ingest_document(
        filename="img.png", content_type="image/png",
        data=b"\x89PNG\r\n\x1a\n" + b"\x00" * 100))
    assert res.status == "failed"
    assert res.error_code in ("MODEL_UNAVAILABLE", "VALIDATION_ERROR")


def test_idempotent_jobs_replay_and_duplicate():
    store = I.IdempotentJobStore()
    j1 = store.claim(kb_id="kb1", content_hash="abc", idempotency_key="k-1")
    assert j1["replayed"] is False
    j2 = store.claim(kb_id="kb1", content_hash="abc", idempotency_key="k-1")
    assert j2["replayed"] is True and j2["job_id"] == j1["job_id"]
    dup = store.claim(kb_id="kb1", content_hash="abc", idempotency_key="k-2")
    assert dup["duplicate"] is True  # UNIQUE(kb_id, content_hash)
    store.transition("k-1", "running")
    assert store.claim(kb_id="kb1", content_hash="abc",
                       idempotency_key="k-1")["attempt"] == 1
    with pytest.raises(ValidationError):
        store.transition("k-1", "bogus")


# ---------------------------------------------------------------- chunking

LONG = "Alpha section text. " * 60 + "\n\n" + "Beta section text here. " * 60


def test_chunk_provenance_complete():
    chunks = C.chunk_text(
        LONG, C.ChunkingConfig(strategy="fixed", size=500, overlap=50),
        doc_id="d1", version_no=3, method="native-text")
    assert len(chunks) >= 2
    for i, ch in enumerate(chunks):
        m = ch.metadata_
        assert (m["doc_id"], m["version_no"]) == ("d1", 3)
        assert m["reading_order"] == i
        assert m["char_start"] < m["char_end"] and m["strategy"] == "fixed"
        assert len(ch.content_hash) == 64 and ch.token_count > 0
    rows = [c.to_row("d1") for c in chunks]
    assert {r["status"] for r in rows} == {"pending"}
    assert {r["chunk_no"] for r in rows} == set(range(len(rows)))
    assert rows[0]["metadata_"]["doc_id"] == "d1"


def test_table_aware_keeps_tables_atomic():
    table = {"page_no": 2, "rows": [["a", "b"], ["c", "d"]], "caption": "T"}
    chunks = C.chunk_text(
        "Intro para. " * 30, C.ChunkingConfig(strategy="table-aware", size=200),
        doc_id="d9", tables=[table])
    table_chunks = [c for c in chunks if c.metadata_.get("table")]
    assert len(table_chunks) == 1
    assert "a | b" in table_chunks[0].chars
    assert "c | d" in table_chunks[0].chars
    assert table_chunks[0].with_model("t4").metadata_["embedding_model"] == "t4"


def test_chunking_rejects_empty():
    with pytest.raises(ValidationError):
        C.chunk_text("   ", C.ChunkingConfig(), doc_id="d")
    with pytest.raises(ValidationError):
        C.ChunkingConfig(strategy="nope")


# ---------------------------------------------------------------- indexing


def test_index_partial_failure_and_skips():
    chunks = [
        C.Chunk(chunk_no=0, chars="good chunk text here", token_count=5,
                metadata_={"chunk_id": "c0"}),
        C.Chunk(chunk_no=1, chars="   ", token_count=1,
                metadata_={"chunk_id": "c1"}),  # skipped, never embedded
        C.Chunk(chunk_no=2, chars="boom", token_count=1,
                metadata_={"chunk_id": "c2"}),
    ]

    async def flaky(texts: list[str]) -> list[list[float]]:
        # Batched contract: one vector per input; the bad chunk fails alone.
        if texts == ["boom"]:
            raise RuntimeError("embd exploded")
        return [([] if t == "boom" else vec(2)) for t in texts]

    async def go():
        return await X.index_chunks(
            chunks, model=MODEL, doc_id="d", kb_id="kb",
            tenant={"user_id": "u-a", "org_id": ""}, embed=flaky,
            store=InMemoryQdrantStore(), mappings=X.InMemoryMappingStore())

    rep = asyncio.run(go())
    assert (rep.indexed, rep.failed, rep.skipped) == (1, 1, 1)
    by_no = {o.chunk_no: o for o in rep.outcomes}
    assert by_no[1].status == "skipped"
    assert by_no[0].status == "indexed" and by_no[0].point_id
    assert by_no[2].status == "failed" and "no vector" in by_no[2].error


def test_index_dims_mismatch_fails_chunk_not_batch():
    chunks = [C.Chunk(chunk_no=0, chars="hello world", token_count=3,
                      metadata_={"chunk_id": "c9"})]

    async def wrong(texts: list[str]) -> list[list[float]]:
        return [[1.0] * 9]  # registry pins 4

    async def go():
        return await X.index_chunks(
            chunks, model=MODEL, doc_id="d", kb_id="kb",
            tenant={"user_id": "u-a", "org_id": ""}, embed=wrong,
            store=InMemoryQdrantStore(), mappings=X.InMemoryMappingStore())

    rep = asyncio.run(go())
    assert rep.failed == 1 and rep.indexed == 0
    with pytest.raises(ValidationError):
        rep.raise_on_total_failure()


# ---------------------------------------------------------------- retrieval


def pg(chunks: dict):
    async def authorized():
        return dict(chunks)

    async def texts(ids: list[str]):
        return {cid: f"text-of-{cid}" for cid in ids if cid in chunks}

    return authorized, texts


def seeded_store() -> InMemoryQdrantStore:
    store = InMemoryQdrantStore()
    store.ensure_collection(MODEL)
    asyncio.run(store.upsert(COL, [
        {"id": "p1", "vector": vec(1), "payload": {
            "org_id": "", "user_id": "u-a", "kb_id": "kb",
            "doc_id": "d", "chunk_id": "c1", "embedding_model_id": "t4"}},
        {"id": "p2", "vector": vec(1), "payload": {
            "org_id": "", "user_id": "u-b", "kb_id": "kb-x",
            "doc_id": "dx", "chunk_id": "cb", "embedding_model_id": "t4"}},
    ]))
    return store


def test_cross_tenant_zero_leak():
    authorized, texts = pg({"c1": {"doc_id": "d", "chunk_no": 0}})
    res = asyncio.run(RV.retrieve(
        RV.RetrievalRequest(query="q", kb_id="kb"), model=MODEL,
        collection=COL, tenant=TENANT_A, kb_ids={"kb"},
        authorized_chunks=authorized, load_texts=texts,
        embed_query=lambda q: const_vec(vec(1), q), store=seeded_store()))
    assert [c.chunk_id for c in res.citations] == ["c1"]
    assert all(c.text.startswith("text-of-") for c in res.citations)
    assert "cb" not in str([c.to_dict() for c in res.citations])


def test_filter_injection_rejected():
    for bad in ({"org_id": "u-b"}, {"chunk_id": "cb"}, {"zzz": 1},
                {"embedding_model_id": "other"}):
        authorized, texts = pg({"c1": {"doc_id": "d", "chunk_no": 0}})
        with pytest.raises(ValidationError):
            asyncio.run(RV.retrieve(
                RV.RetrievalRequest(query="q", kb_id="kb", filters=bad),
                model=MODEL, collection=COL, tenant=TENANT_A, kb_ids={"kb"},
                authorized_chunks=authorized, load_texts=texts,
                embed_query=lambda q: const_vec(vec(1), q),
                store=seeded_store()))


def test_model_mismatch_422_never_silent_switch():
    authorized, texts = pg({"c1": {"doc_id": "d", "chunk_no": 0}})
    with pytest.raises(ValidationError):
        asyncio.run(RV.retrieve(
            RV.RetrievalRequest(query="q", kb_id="kb"), model=MODEL_B,
            collection=COL, tenant=TENANT_A, kb_ids={"kb"},
            authorized_chunks=authorized, load_texts=texts,
            embed_query=lambda q: const_vec(vec(1), q),
            store=seeded_store()))


def test_drift_point_fails_closed():
    class DriftStore(InMemoryQdrantStore):
        async def search(self, *a, **k):
            res = await super().search(*a, **k)
            res.points.append(ScoredPoint(
                point_id="drift", score=0.99,
                payload={"org_id": "", "user_id": "u-a", "kb_id": "kb",
                         "doc_id": "d", "chunk_id": "ghost",
                         "embedding_model_id": "t4"}))
            return res

    store = DriftStore()
    store.ensure_collection(MODEL)
    authorized, texts = pg({"c1": {"doc_id": "d", "chunk_no": 0}})
    with pytest.raises(ValidationError, match="drift"):
        asyncio.run(RV.retrieve(
            RV.RetrievalRequest(query="q", kb_id="kb"), model=MODEL,
            collection=COL, tenant=TENANT_A, kb_ids={"kb"},
            authorized_chunks=authorized, load_texts=texts,
            embed_query=lambda q: const_vec(vec(1), q), store=store))


def test_retrieve_test_refs_only_without_perm():
    authorized, texts = pg({"c1": {"doc_id": "d", "chunk_no": 0}})
    res = asyncio.run(RV.retrieve_test(
        RV.RetrievalRequest(query="q", kb_id="kb"), model=MODEL,
        collection=COL, tenant=TENANT_A, kb_ids={"kb"},
        authorized_chunks=authorized, load_texts=texts,
        embed_query=lambda q: const_vec(vec(1), q), store=seeded_store(),
        can_view_content=False))
    assert res.refs_only is True
    assert all(c.text is None for c in res.citations)


def test_build_filter_requires_tenant_and_ids():
    with pytest.raises(ValidationError):
        build_filter(tenant={}, allowed_ids={"a"}, model=MODEL)
    with pytest.raises(ValidationError):
        build_filter(tenant=TENANT_A, allowed_ids=set(), model=MODEL)
    assert check_payload({"chunk_id": "x"}, tenant=TENANT_A,
                         allowed_ids={"x"}, model=MODEL) is False


# ---------------------------------------------------------------- rag


def test_rag_selection_assembly_attribution():
    sel = R.select_kbs(["kb1", "kbX"], bound_kb_ids={"kb1"},
                       owned_kb_ids={"kb1", "kbX"})
    assert sel.kb_ids == ["kb1"] and sel.dropped == ["kbX"]
    cites = [RV.Citation(kb_id="k", doc_id="d", chunk_id=f"c{i}",
                         chunk_no=i, score=1.0 - i * 0.1) for i in range(5)]
    texts = {f"c{i}": ("word " * 500) + "sk-live-secret-value" for i in range(5)}
    ctx = asyncio.run(R.assemble_context(cites, texts, max_tokens=300))
    assert ctx.truncated and ctx.excluded > 0 and ctx.used
    assert "sk-live-secret-value" not in ctx.text  # redacted, never raw
    attr = R.attribute_usage(model_key="t4", tokens=1000, chunks_used=2,
                             chunks_excluded=1, price_per_million="2.0")
    assert str(attr.cost_usd) == "0.002" and attr.price_source == "registry"


def test_rag_partial_failure_survives():
    async def one(req):
        if req.kb_id == "bad":
            raise RuntimeError("kb down")
        return ([RV.Citation(kb_id="ok", doc_id="d", chunk_id="c0",
                             chunk_no=0, score=0.9)],
                {"c0": "hello world text here"})

    ctx, meta = asyncio.run(R.retrieve_and_assemble(
        [RV.RetrievalRequest(query="q", kb_id="bad"),
         RV.RetrievalRequest(query="q", kb_id="ok")],
        retrieve_one=one, max_tokens=1000))
    assert len(ctx.used) == 1 and len(meta["kb_errors"]) == 1


# ---------------------------------------------------------------- sweeper


def test_purge_order_and_readback():
    async def scenario(stuck: bool):
        store = (StuckStore() if stuck else InMemoryQdrantStore())
        store.ensure_collection(MODEL)
        await store.upsert(COL, [{"id": "pp", "vector": vec(1), "payload": {
            "org_id": "", "user_id": "u-a", "kb_id": "kb", "doc_id": "d",
            "chunk_id": "c1", "embedding_model_id": "t4"}}])
        calls = []

        async def del_objs(uris):
            calls.append("objects")
            return len(uris)

        async def del_rows():
            calls.append("rows")
            return 2

        async def tomb():
            calls.append("tomb")

        plan = S.PurgePlan(doc_id="d", kb_id="kb", points=[(COL, "pp")],
                           storage_uris=["s3://x"])
        return await S.purge_document(
            plan, store=store, delete_objects=del_objs,
            delete_rows=del_rows, tombstone_doc=tomb,
            confirm_retries=2), calls

    class StuckStore(InMemoryQdrantStore):
        async def delete_points(self, c, ids):
            pass  # delete silently fails -> read-back still present

    rep, calls = asyncio.run(scenario(False))
    assert rep.points_confirmed == 1 and rep.tombstoned
    assert calls == ["tomb", "objects", "rows"]  # tombstone first, PG rows last
    with pytest.raises(ValidationError):
        asyncio.run(scenario(True))  # PG rows untouched on unconfirmed delete
    assert S.is_readable(doc_status="ready") is True
    assert S.is_readable(doc_status="ready", purging=True) is False
    assert S.is_readable(doc_status="purged") is False


# ---------------------------------------------------------------- eval


def test_eval_metrics_and_multihop_guard():
    items = [E.EvalItem(query="q1", relevant_chunk_ids=frozenset({"a", "b"})),
             E.EvalItem(query="q2", relevant_chunk_ids=frozenset({"c"}))]

    async def retr(q):
        return {"q1": ["a", "x", "b"], "q2": ["z", "c"]}[q]

    rep = asyncio.run(E.run_eval(items, retr, k=3))
    assert rep.n == 2 and 0 < rep.recall_at_k <= 1.0
    assert rep.mrr > 0 and rep.latency_p50_ms >= 0
    assert set(rep.to_dict()) >= {"recall_at_k", "precision_at_k", "mrr",
                                  "citation_accuracy"}
    multi = E.EvalItem(query="q", relevant_chunk_ids=frozenset({"a"}),
                       multi_hop=True)
    with pytest.raises(ValidationError):
        asyncio.run(E.run_eval([multi], retr, k=1))


def test_qdrant_availability_verdict():
    status = qdrant_status()
    print(f"\nQDRANT_VERDICT={status['verdict']} url={status['url']}")
    assert status["verdict"] in ("LIVE", "BLOCKED")  # BLOCKED expected in CI
