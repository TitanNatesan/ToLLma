"""KB/RAG backend engines (V2 Phase 4, services-only).

Vectors live ONLY in Qdrant; Postgres holds all metadata and is the authz
source (ADR-17 5-step protocol). These engines are ORM-agnostic on purpose:
the KB tables (``knowledge_bases``, ``kb_documents``, ``kb_chunks``) land
with another scope, so every engine takes duck-typed rows (``Mapping`` /
dataclass inputs) plus injected callables for PG access. When the ORM rows
land, wiring is constructor/callable swaps only — no engine edits.

Engines (one responsibility each):

* ``ingestion`` — file validation, type detection, native/OCR extraction,
  validation, normalization, idempotent jobs.
* ``chunking`` — provenance-preserving strategies incl. table-aware.
* ``qdrant_store`` — Qdrant transport (httpx REST, no new dep) + in-memory
  fake for tests. ``qdrant-client`` is NOT installed; live calls stay
  BLOCKED until the deployment is reachable.
* ``indexing`` — embed → dims check → upsert → mapping-state pipeline.
* ``retrieval`` — PG-first 5-step retrieval + ``retrieve_test``.
* ``rag`` — context assembly, guardrails, usage/cost, observability.
* ``sweeper`` — purge-order deletion with read-back confirmation.
* ``eval`` — Recall@K / Precision@K / MRR / citation / latency harness.
"""
