"""KB indexing pipeline (V2 Phase 4, 4.5): embed → space-check → upsert.

One chunk → one mapping row per model (ERD §8b ``UNIQUE(chunk, model)``,
``queued|indexed|failed|stale``). The pipeline is partial-failure safe: one
bad chunk records ``failed`` with the reason and the batch continues; empty
or corrupt text is never embedded (explicit ``skipped`` entries, never
silent). Dual-write for migrations: pass both read and target spaces and
each chunk is embedded once per space.

Mapping persistence is an injected :class:`MappingStore` protocol so this
engine runs today (in-memory) and against ``kb_chunk_embeddings`` rows when
the models scope lands — same transitions (``queue_mapping`` /
``mark_indexed`` / ``mark_failed`` in ``services.embedding_mappings``).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

from tollms.core.exceptions import ValidationError
from tollms.services.embeddings.types import EmbeddingModelInfo
from tollms.services.kb.chunking import Chunk
from tollms.services.kb.qdrant_store import (
    QdrantStore, check_space, collection_name,
)

logger = logging.getLogger(__name__)


class MappingStore(Protocol):
    """Persistence contract for per-space mapping rows (ERD §8b)."""

    def queue(self, *, chunk_id: str, model: EmbeddingModelInfo,
              collection: str) -> dict[str, Any]:
        """Insert (or return) the ``queued`` row for (chunk, model)."""
        ...

    def mark_indexed(self, chunk_id: str, model: EmbeddingModelInfo, *,
                     point_id: str) -> None:
        ...

    def mark_failed(self, chunk_id: str, model: EmbeddingModelInfo,
                    error: str) -> None:
        ...


class InMemoryMappingStore:
    """Hermetic mapping store (tests + pre-ORM wiring)."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}

    def queue(self, *, chunk_id: str, model: EmbeddingModelInfo,
              collection: str) -> dict[str, Any]:
        key = (chunk_id, model.model_key)
        row = self.rows.get(key)
        if row is None:
            row = {"chunk_id": chunk_id, "model_key": model.model_key,
                   "collection_name": collection,
                   "point_id": uuid.uuid4().hex,
                   "indexing_status": "queued", "error": None}
            self.rows[key] = row
        return row

    def mark_indexed(self, chunk_id: str, model: EmbeddingModelInfo, *,
                     point_id: str) -> None:
        row = self.rows[(chunk_id, model.model_key)]
        row.update(indexing_status="indexed", point_id=point_id, error=None)

    def mark_failed(self, chunk_id: str, model: EmbeddingModelInfo,
                    error: str) -> None:
        row = self.rows[(chunk_id, model.model_key)]
        row.update(indexing_status="failed", error=error[:2000])


@dataclass
class ChunkOutcome:
    chunk_no: int
    status: str  # "indexed" | "failed" | "skipped"
    point_id: str | None = None
    error: str = ""


@dataclass
class IndexReport:
    indexed: int = 0
    failed: int = 0
    skipped: int = 0
    outcomes: list[ChunkOutcome] = field(default_factory=list)

    def raise_on_total_failure(self) -> "IndexReport":
        if self.indexed == 0 and self.failed:
            raise ValidationError(
                f"indexing failed for all {self.failed} chunks: "
                f"{self.outcomes[0].error[:200]}")
        return self


async def index_chunks(
    chunks: list[Chunk],
    *,
    model: EmbeddingModelInfo,
    doc_id: str,
    kb_id: str,
    tenant: dict[str, str],
    embed: Callable[[list[str]], Awaitable[list[list[float]]]],
    store: QdrantStore,
    mappings: MappingStore,
    kind: str = "kb_chunks",
    target_model: EmbeddingModelInfo | None = None,
) -> IndexReport:
    """Embed + upsert one batch; partial failures recorded, never raised.

    ``embed`` receives doc-prefixed texts and returns one vector per input.
    Dual-write: when ``target_model`` is given (migration backfill), every
    chunk is additionally embedded + upserted into the target space.
    """
    report = IndexReport()
    if not chunks:
        return report
    if model.dimensions is None:
        raise ValidationError(
            f"embedding model {model.model_key!r} has unverified dimensions")
    collection = store.ensure_collection(model, kind=kind)
    target_collection = (
        store.ensure_collection(target_model, kind=kind)
        if target_model is not None else None)

    for chunk in chunks:
        text = (chunk.chars or "").strip()
        chunk_id = str(chunk.metadata_.get("chunk_id") or uuid.uuid4())
        if not text:
            # NEVER silently index empty/corrupt content: explicit skip.
            report.skipped += 1
            report.outcomes.append(ChunkOutcome(
                chunk_no=chunk.chunk_no, status="skipped",
                error="empty chunk text; not embedded, not upserted"))
            continue
        try:
            spaces = [(model, collection)]
            if target_model is not None and target_collection is not None:
                spaces.append((target_model, target_collection))
            point_id: str | None = None
            for space_model, space_collection in spaces:
                vectors = await embed([text])
                if not vectors or not vectors[0]:
                    raise ValidationError("embedder returned no vector")
                check_space(space_collection, space_model, vectors[0])
                row = mappings.queue(chunk_id=chunk_id, model=space_model,
                                     collection=space_collection)
                point_id = str(row["point_id"])
                await store.upsert(space_collection, [{
                    "id": point_id, "vector": list(vectors[0]),
                    "payload": {
                        "org_id": tenant.get("org_id"),
                        "user_id": tenant.get("user_id"),
                        "kb_id": kb_id, "doc_id": doc_id,
                        "chunk_id": chunk_id,
                        "embedding_model_id": space_model.model_key,
                    }}])
                mappings.mark_indexed(chunk_id, space_model, point_id=point_id)
            chunk.with_model(model.model_key)
            chunk.metadata_["chunk_id"] = chunk_id
            report.indexed += 1
            report.outcomes.append(ChunkOutcome(
                chunk_no=chunk.chunk_no, status="indexed", point_id=point_id))
        except Exception as exc:  # per-chunk partial failure; batch continues
            reason = str(exc)[:500]
            logger.warning("chunk %s index failed: %s", chunk.chunk_no, reason)
            try:
                mappings.mark_failed(chunk_id, model, reason)
            except Exception:
                logger.warning("mapping mark_failed lost", exc_info=True)
            report.failed += 1
            report.outcomes.append(ChunkOutcome(
                chunk_no=chunk.chunk_no, status="failed", error=reason))
    return report
