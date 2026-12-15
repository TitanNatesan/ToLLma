"""KB chunking engine (V2 Phase 4, 4.4): provenance-preserving strategies.

Strategies: ``fixed`` (char window + overlap), ``sentence`` (sentence-aware
packing), ``section`` (split on headings, pack within), ``table-aware``
(structured: paragraphs flow, tables are atomic units — a table is never
split mid-row; an oversized table becomes one flagged chunk).

Every chunk carries full provenance in ``metadata_`` (ERD §8): doc/version/
page/section/reading-order/char offsets/sha256/strategy/extraction method —
plus the embedding-model key stamped at index time (``with_model``). Text is
pure; vectors are never stored here (Qdrant only, ADR-03).
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal, Mapping

from tollms.core.config import get_settings
from tollms.core.exceptions import ValidationError
from tollms.services.tokens import estimate_tokens

logger = logging.getLogger(__name__)

ChunkStrategy = Literal["fixed", "sentence", "section", "table-aware"]
STRATEGIES: tuple[str, ...] = ("fixed", "sentence", "section", "table-aware")

_SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


# NOTE (DUP-03): estimate_tokens is re-exported from
# tollms.services.tokens (canonical char/4 estimator); kept here so
# ``from tollms.services.kb.chunking import estimate_tokens`` keeps working.


@dataclass(frozen=True)
class ChunkingConfig:
    """Chunking parameters. ``from_mapping`` caps size at the operator
    ``kb_max_chunk_chars`` setting; direct construction must keep
    ``0 <= overlap < size`` (validated in ``__post_init__``)."""

    strategy: ChunkStrategy = "table-aware"
    size: int = 2000  # target chars per chunk
    overlap: int = 0  # chars of overlap (fixed/sentence only)

    def __post_init__(self) -> None:
        if self.strategy not in STRATEGIES:
            raise ValidationError(f"unknown chunking strategy {self.strategy!r}")
        if self.size <= 0:
            raise ValidationError("chunk size must be > 0")
        if not 0 <= self.overlap < self.size:
            raise ValidationError("overlap must satisfy 0 <= overlap < size")

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> "ChunkingConfig":
        raw = dict(raw or {})
        size = int(raw.get("size", 2000) or 2000)
        overlap = int(raw.get("overlap", 200) or 0)
        cap = get_settings().kb_max_chunk_chars
        return cls(strategy=raw.get("strategy", "table-aware"),
                   size=min(size, cap), overlap=min(overlap, size - 1))


@dataclass
class Chunk:
    """One indexable unit (ERD §8 row shape, ORM-agnostic)."""

    chunk_no: int
    chars: str
    token_count: int
    metadata_: dict[str, Any] = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.chars.encode()).hexdigest()

    def with_model(self, model_key: str) -> "Chunk":
        """Stamp the embedding-model key used at index time (provenance)."""
        self.metadata_["embedding_model"] = model_key
        return self

    def to_row(self, doc_id: uuid.UUID | str) -> dict[str, Any]:
        """kb_chunks row mapping (canonical columns, ERD §8)."""
        return {"id": uuid.uuid4(), "doc_id": doc_id, "chunk_no": self.chunk_no,
                "chars": self.chars, "token_count": self.token_count,
                "metadata_": dict(self.metadata_), "status": "pending"}


def _provenance(*, doc_id: str, version_no: int, page_no: int | None,
                section: str | None, reading_order: int,
                start: int, end: int, strategy: str, method: str,
                extra: dict[str, Any] | None = None) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "doc_id": doc_id, "version_no": version_no,
        "page_no": page_no, "section": section,
        "reading_order": reading_order,
        "char_start": start, "char_end": end,
        "strategy": strategy, "extraction_method": method,
    }
    if extra:
        meta.update(extra)
    return meta


def _pack_units(units: list[tuple[str, dict[str, Any]]], size: int, overlap: int,
                *, doc_id: str, version_no: int, strategy: str, method: str,
                base_order: int = 0) -> list[Chunk]:
    """Greedy-pack (text, hints) units into size-bounded chunks with overlap."""
    chunks: list[Chunk] = []
    buf: list[str] = []
    buf_len = 0
    hints: dict[str, Any] = {}
    order = base_order
    start = 0

    def flush(end: int) -> None:
        nonlocal buf, buf_len, hints, order, start, buf_methods
        if not buf:
            return
        text = "\n".join(buf).strip()
        if text:
            # Per-page fidelity: uniform buffered method wins; a chunk
            # spanning methods is honestly "mixed"; no hints → doc default.
            chunk_method = (next(iter(buf_methods)) if len(buf_methods) == 1
                            else "mixed" if buf_methods else method)
            meta = _provenance(doc_id=doc_id, version_no=version_no,
                               page_no=hints.get("page_no"),
                               section=hints.get("section"),
                               reading_order=order, start=start, end=end,
                               strategy=strategy, method=chunk_method)
            chunks.append(Chunk(chunk_no=len(chunks), chars=text,
                               token_count=estimate_tokens(text), metadata_=meta))
            order += 1
            buf_methods = set()
        if overlap and text:
            tail = text[-overlap:]
            buf, buf_len, start = [tail], len(tail), max(start, end - overlap)
        else:
            buf, buf_len, start = [], 0, end

    cursor = 0
    buf_methods: set[str] = set()
    for text, hint in units:
        text = text.strip()
        if not text:
            continue
        hints.update({k: v for k, v in hint.items() if v is not None})
        if buf_len + len(text) + 1 > size and buf:
            flush(cursor)
        if hint.get("method"):
            buf_methods.add(hint["method"])
        buf.append(text)
        buf_len += len(text) + 1
        cursor += len(text) + 1
    flush(cursor)
    return chunks


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_RE.split(text.strip()) if s.strip()] or (
        [text.strip()] if text.strip() else [])


def chunk_text(
    text: str,
    config: ChunkingConfig,
    *,
    doc_id: str,
    version_no: int = 1,
    method: str = "native-text",
    pages: list[dict[str, Any]] | None = None,
    headings: list[dict[str, Any]] | None = None,
    tables: list[dict[str, Any]] | None = None,
) -> list[Chunk]:
    """Chunk normalized text (never empty input — fail closed, no stub rows)."""
    if not (text or "").strip():
        raise ValidationError("refusing to chunk empty text")
    strategy = config.strategy
    if strategy == "fixed":
        return _chunk_fixed(text, config, doc_id=doc_id,
                            version_no=version_no, method=method)
    if strategy == "sentence":
        units = [(s, {}) for para in text.split("\n\n") for s in _sentences(para)]
        return _pack_units(units, config.size, config.overlap, doc_id=doc_id,
                           version_no=version_no, strategy=strategy, method=method)
    if strategy == "section":
        return _chunk_section(text, config, doc_id=doc_id,
                              version_no=version_no, method=method,
                              headings=headings or [])
    return _chunk_table_aware(text, config, doc_id=doc_id, version_no=version_no,
                              method=method, pages=pages or [],
                              tables=tables or [])


def _chunk_fixed(text: str, config: ChunkingConfig, *, doc_id: str,
                 version_no: int, method: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    step = config.size - config.overlap
    order = 0
    for start in range(0, len(text), step):
        piece = text[start:start + config.size].strip()
        if not piece:
            continue
        meta = _provenance(doc_id=doc_id, version_no=version_no, page_no=None,
                           section=None, reading_order=order, start=start,
                           end=start + len(piece), strategy="fixed",
                           method=method)
        chunks.append(Chunk(chunk_no=len(chunks), chars=piece,
                            token_count=estimate_tokens(piece), metadata_=meta))
        order += 1
        if start + config.size >= len(text):
            break
    return chunks


def _chunk_section(text: str, config: ChunkingConfig, *, doc_id: str,
                   version_no: int, method: str,
                   headings: list[dict[str, Any]]) -> list[Chunk]:
    sections: list[tuple[str | None, str]] = []
    if not headings:
        sections = [(None, text)]
    else:
        marks = sorted({h.get("text", "") for h in headings if h.get("text")})
        parts, current, current_h = [text], None, None
        for h in marks:
            split = parts[-1].split(h, 1)
            if len(split) == 2:
                parts[-1:] = [split[0], h + split[1]]
        buf, head = [], None
        for part in parts:
            hit = next((h for h in marks if part.lstrip().startswith(h)), None)
            if hit is not None:
                if buf:
                    sections.append((head, "\n".join(buf)))
                head, buf = hit, [part]
            else:
                buf.append(part)
        if buf:
            sections.append((head, "\n".join(buf)))
        _ = current, current_h  # headings drive splits only; no extra state
    out: list[Chunk] = []
    for section, body in sections:
        for unit in _pack_units(
                [(s, {"section": section}) for s in _sentences(body)],
                config.size, config.overlap, doc_id=doc_id,
                version_no=version_no, strategy="section", method=method,
                base_order=len(out)):
            unit.chunk_no = len(out)
            out.append(unit)
    return out


def _table_text(table: dict[str, Any]) -> str:
    rows = table.get("rows") or []
    lines = [" | ".join(str(c) for c in row) for row in rows if row]
    caption = (table.get("caption") or "").strip()
    body = "\n".join(lines)
    return f"{caption}\n{body}".strip() if caption else body


def _chunk_table_aware(text: str, config: ChunkingConfig, *, doc_id: str,
                       version_no: int, method: str,
                       pages: list[dict[str, Any]],
                       tables: list[dict[str, Any]]) -> list[Chunk]:
    """Paragraphs flow normally; each table is one atomic chunk (never split)."""
    table_texts = { _table_text(t) for t in tables if _table_text(t) }
    body = text
    for tt in table_texts:
        body = body.replace(tt, "\n[[TABLE]]\n")
    units: list[tuple[str, dict[str, Any]]] = []
    for para in body.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        if "[[TABLE]]" in para:
            continue  # table placeholder: real table chunks appended below
        page = next(
            (p for p in pages if para[:60] in (p.get("text") or "")),
            None)
        units.append((para, {"page_no": (page or {}).get("page_no"),
                             "method": (page or {}).get("method")}))
    out = _pack_units(units, config.size, config.overlap, doc_id=doc_id,
                      version_no=version_no, strategy="table-aware", method=method)
    page_method = {p.get("page_no"): p.get("method") for p in pages}
    for table in tables:
        tt = _table_text(table)
        if not tt:
            continue
        meta = _provenance(
            doc_id=doc_id, version_no=version_no,
            page_no=table.get("page_no"), section=None,
            reading_order=len(out), start=-1, end=-1,
            strategy="table-aware",
            method=page_method.get(table.get("page_no")) or method,
            extra={"table": True,
                   "oversized": len(tt) > config.size,
                   "rows": len(table.get("rows") or [])})
        # Atomic by design: an oversized table stays whole and flagged rather
        # than shredded mid-row (callers may route it to a summary path).
        out.append(Chunk(chunk_no=len(out), chars=tt,
                         token_count=estimate_tokens(tt), metadata_=meta))
    if not out:
        raise ValidationError("chunking produced no chunks")
    return out
