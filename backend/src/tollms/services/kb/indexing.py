"""KB indexing pipeline (V2 Phase 4, 4.5): embed → space-check → upsert.

One chunk → one mapping row per model (ERD §8b ``UNIQUE(chunk, model)``,
``queued|indexed|failed|stale``). The pipeline is partial-failure safe: one
bad chunk records ``failed`` with the reason and the batch continues; empty
or corrupt text is never embedded (explicit ``skipped`` entries, never
silent). Dual-write for migrations: pass both read and target spaces and
each chunk is embedded once per space.

RC-4: chunks embed in batches (one POST per batch, not one per chunk).
Batch responses map onto chunks by index; a short/long batch fails the whole
batch explicitly (never misaligned writes); per-chunk failures (bad vector,
space mismatch, upsert error) still record individually and the batch
continues.

Mapping persistence is an injected :class:`MappingStore` protocol so this
engine runs today (in-memory) and against ``kb_chunk_embeddings`` rows when
the models scope lands — same transitions (``queue_mapping`` /
``mark_indexed`` / ``mark_failed`` in ``services.embedding_mappings``).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

from tollms.core.exceptions import ValidationError
from tollms.services.kb.chunking import Chunk
from tollms.services.kb.qdrant_store import (
    QdrantStore, check_space,
)

logger = logging.getLogger(__name__)

# RC-4: one embd POST per batch (well under the 128-item contract cap).
INDEX_BATCH_SIZE = 32


class MappingStore(Protocol):
    """Persistence contract for per-space mapping rows (ERD §8b)."""

    def queue(self, *, chunk_id: str, model: Any,
              collection: str) -> dict[str, Any]:
        """Insert (or return) the ``queued`` row for (chunk, model)."""
        ...

    def mark_indexed(self, chunk_id: str, model: Any, *,
                     point_id: str) -> None:
        ...

    def mark_failed(self, chunk_id: str, model: Any,
                    error: str) -> None:
        ...


class InMemoryMappingStore:
    """Hermetic mapping store (tests + pre-ORM wiring)."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}

    def queue(self, *, chunk_id: str, model: Any,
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

    def mark_indexed(self, chunk_id: str, model: Any, *,
                     point_id: str) -> None:
        row = self.rows[(chunk_id, model.model_key)]
        row.update(indexing_status="indexed", point_id=point_id, error=None)

    def mark_failed(self, chunk_id: str, model: Any,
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
    model: Any,
    doc_id: str,
    kb_id: str,
    tenant: dict[str, str],
    embed: Callable[[list[str]], Awaitable[list[list[float]]]] | Mapping[str, Any],
    store: QdrantStore,
    mappings: MappingStore,
    kind: str = "kb_chunks",
    target_model: Any | None = None,
    embed_target: Callable[[list[str]], Awaitable[list[list[float]]]] | None = None,
    embed_for_model: Callable[[Any], Callable[[list[str]], Awaitable[list[list[float]]]]] | None = None,
) -> IndexReport:
    """Embed + upsert one batch; partial failures recorded, never raised.

    ``embed`` receives doc-prefixed texts (up to ``INDEX_BATCH_SIZE`` per
    call) and returns one vector per input, in order. Dual-write: when
    ``target_model`` is given (migration backfill), every chunk is
    additionally embedded + upserted into the target space (once per space,
    batched per space too).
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

    work: list[tuple[Chunk, str, str]] = []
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
        chunk.metadata_["chunk_id"] = chunk_id
        work.append((chunk, chunk_id, text))
    if not work:
        return report

    spaces = [(model, collection)]
    if target_model is not None and target_collection is not None:
        spaces.append((target_model, target_collection))

    # chunk_id -> primary outcome index, so a target-space failure can
    # downgrade the outcome without touching the (truthful) primary row.
    outcome_by_chunk: dict[str, int] = {}
    for space_model, space_collection in spaces:
        primary = space_model is model
        space_embed = _callback_for_space(
            space_model, primary=primary, embed=embed,
            embed_target=embed_target, embed_for_model=embed_for_model)
        for start in range(0, len(work), INDEX_BATCH_SIZE):
            batch = work[start:start + INDEX_BATCH_SIZE]
            try:
                vectors = await space_embed([text for _, _, text in batch])
            except Exception as exc:  # whole batch failed; each chunk records it
                _fail_batch(report, mappings, batch, space_model, primary,
                            str(exc)[:500], outcome_by_chunk)
                continue
            if len(vectors) != len(batch):
                # Never misalign: a short/long batch fails every chunk in it.
                _fail_batch(
                    report, mappings, batch, space_model, primary,
                    f"embedder returned {len(vectors)} vectors for "
                    f"{len(batch)} texts; refusing misaligned write",
                    outcome_by_chunk)
                continue
            for (chunk, chunk_id, _), vector in zip(batch, vectors):
                if not vector:
                    _fail_chunk(report, mappings, chunk, chunk_id,
                                space_model, primary,
                                "embedder returned no vector", outcome_by_chunk)
                    continue
                try:
                    check_space(space_collection, space_model, vector)
                    row = mappings.queue(chunk_id=chunk_id, model=space_model,
                                         collection=space_collection)
                    point_id = str(row["point_id"])
                    await store.upsert(space_collection, [{
                        "id": point_id, "vector": list(vector),
                        "payload": {
                            "org_id": tenant.get("org_id"),
                            "user_id": tenant.get("user_id"),
                            "kb_id": kb_id, "doc_id": doc_id,
                            "chunk_id": chunk_id,
                            "embedding_model_id": space_model.model_key,
                        }}])
                    mappings.mark_indexed(chunk_id, space_model,
                                          point_id=point_id)
                except Exception as exc:  # per-chunk failure; batch continues
                    reason = str(exc)[:500]
                    logger.warning("chunk %s index failed: %s",
                                   chunk.chunk_no, reason)
                    _fail_chunk(report, mappings, chunk, chunk_id,
                                space_model, primary, reason, outcome_by_chunk)
                    continue
                if primary:
                    chunk.with_model(model.model_key)
                    report.indexed += 1
                    outcome_by_chunk[chunk_id] = len(report.outcomes)
                    report.outcomes.append(ChunkOutcome(
                        chunk_no=chunk.chunk_no, status="indexed",
                        point_id=point_id))
    return report


def _callback_for_space(
    space_model: Any, *, primary: bool, embed: Any,
    embed_target: Callable | None, embed_for_model: Callable | None,
):
    """Resolve the per-space embedding callback (never cross-space alias)."""
    key = getattr(space_model, "model_key", None)
    if isinstance(embed, Mapping):
        callback = embed.get(key)
        if callback is None and not primary:
            callback = embed_target
        if callback is None:
            raise ValidationError(
                f"indexing has no embedding callback for model {key!r}")
        return callback
    if primary:
        return embed
    if embed_target is not None:
        return embed_target
    if embed_for_model is not None:
        callback = embed_for_model(space_model)
        if callback is None:
            raise ValidationError(
                f"indexing has no embedding callback for model {key!r}")
        return callback
    # Backward-compatible single-callback contract (used by pure unit tests).
    return embed


def _fail_batch(report: IndexReport, mappings: MappingStore,
                batch: list[tuple[Chunk, str, str]], space_model: Any,
                primary: bool, reason: str,
                outcome_by_chunk: dict[str, int]) -> None:
    """Record one failed batch: every chunk fails individually, never shifted."""
    logger.warning("index batch failed (%d chunks): %s", len(batch), reason)
    for chunk, chunk_id, _ in batch:
        _fail_chunk(report, mappings, chunk, chunk_id, space_model, primary,
                    reason, outcome_by_chunk)


def _fail_chunk(report: IndexReport, mappings: MappingStore, chunk: Chunk,
                chunk_id: str, space_model: Any, primary: bool, reason: str,
                outcome_by_chunk: dict[str, int]) -> None:
    """Record one chunk failure against its own space row + report outcome."""
    try:
        mappings.mark_failed(chunk_id, space_model, reason)
    except Exception:
        logger.warning("mapping mark_failed lost", exc_info=True)
    if not primary:
        # Target-space failure on a primary-indexed chunk: the primary row
        # stays truthful, but the outcome reflects the incomplete dual-write.
        idx = outcome_by_chunk.get(chunk_id)
        if idx is not None and report.outcomes[idx].status == "indexed":
            report.outcomes[idx].status = "failed"
            report.outcomes[idx].error = f"target space: {reason}"[:500]
            report.indexed -= 1
            report.failed += 1
        return
    report.failed += 1
    report.outcomes.append(ChunkOutcome(
        chunk_no=chunk.chunk_no, status="failed", error=reason))
