"""Qdrant transport (V2 Phase 4, 4.5): per-model collections, never mixed.

Collections: ``kb_chunks__<model_key>`` (memory facts use ``memory_facts__``
with the same transport). Dims + distance come from the ``embedding_models``
registry row; every upsert/search validates the vector against the pinned
space — cross-space calls fail (422), never silently coerce.

``qdrant-client`` is NOT installed: :class:`HttpQdrantStore` speaks the
REST API over httpx (already a dependency). :class:`InMemoryQdrantStore`
is the hermetic fake for unit tests. Live Qdrant is probed via
:func:`qdrant_status`; when unreachable, live tests stay SKIPped (BLOCKED).

Payload schema (ADR-17, NO text NO secrets):
``{org_id, user_id, kb_id, doc_id, chunk_id, embedding_model_id}``.
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from tollms.core.exceptions import ValidationError
from tollms.services.embeddings.types import EmbeddingModelInfo

logger = logging.getLogger(__name__)

DISTANCES = {"cosine": "Cosine", "dot": "Dot"}
PAYLOAD_KEYS = ("org_id", "user_id", "kb_id", "doc_id", "chunk_id",
                "embedding_model_id")


def collection_name(model_key: str, kind: str = "kb_chunks") -> str:
    """Qdrant collection for one model space: ``<kind>__<model_key>``."""
    from tollms.services.embedding_mappings.mapping import collection_name_for

    return collection_name_for(model_key, kind=kind)


def qdrant_status(
    base_url: str | None = None, timeout: float = 3.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Probe liveness synchronously for reporting (never raises)."""
    import httpx as _httpx

    url = (base_url or os.environ.get("QDRANT_URL", "http://qdrant:6333")).rstrip("/")
    try:
        r = _httpx.Client(timeout=timeout, transport=transport).get(f"{url}/healthz")
        ok = r.status_code == 200
        return {"reachable": ok, "url": url, "status": r.status_code,
                "verdict": "LIVE" if ok else "BLOCKED"}
    except Exception as exc:
        logger.warning("qdrant unreachable at %s: %s", url, exc)
        return {"reachable": False, "url": url,
                "error": str(exc)[:200], "verdict": "BLOCKED"}


def qwen_dims_note() -> str:
    return ("qdrant-client is not installed; the REST transport needs no new "
            "dependency (httpx only).")


@dataclass
class ScoredPoint:
    point_id: str
    score: float
    payload: dict[str, Any]


@dataclass
class SearchResult:
    points: list[ScoredPoint] = field(default_factory=list)


class QdrantStore(Protocol):
    """Transport contract: real (REST) and fake (in-memory) implement this."""

    def ensure_collection(self, model: EmbeddingModelInfo, kind: str = "kb_chunks") -> str:
        """Create the per-model collection if missing; return its name."""
        ...

    async def upsert(self, collection: str, points: list[dict[str, Any]]) -> int:
        """Upsert ``{id, vector, payload}``; return count written."""
        ...

    async def search(self, collection: str, vector: list[float], *,
                     model: EmbeddingModelInfo,
                     tenant: dict[str, str],
                     allowed_ids: set[str],
                     top_k: int, score_threshold: float | None = None) -> SearchResult:
        """Vector search with server-built filter (tenant + allow-list + pin)."""
        ...

    async def delete_points(self, collection: str, point_ids: list[str]) -> None:
        ...

    async def point_exists(self, collection: str, point_id: str) -> bool:
        """Read-back probe for the purge sweeper (fail-closed hygiene)."""
        ...


def check_space(collection: str, model: EmbeddingModelInfo,
                vector: list[float]) -> None:
    """Fail closed when a vector does not belong to the pinned space."""
    if model.dimensions is None:
        raise ValidationError(
            f"embedding model {model.model_key!r} has unverified dimensions")
    if len(vector) != model.dimensions:
        raise ValidationError(
            f"dims mismatch for {collection}: vector has {len(vector)}, "
            f"collection pins {model.dimensions} ({model.model_key!r}); "
            "refusing cross-space write/query (never mix spaces)")


def build_filter(*, tenant: dict[str, str], allowed_ids: set[str],
                 model: EmbeddingModelInfo) -> dict[str, Any]:
    """Server-built Qdrant filter (ADR-17 step 3). Tenant predicate mandatory."""
    if not tenant or not any(tenant.values()):
        raise ValidationError("retrieval requires a tenant predicate")
    if not allowed_ids:
        raise ValidationError("retrieval requires a non-empty authorized ID set")
    must: list[dict[str, Any]] = [
        {"key": k, "match": {"value": v}} for k, v in tenant.items() if v]
    must.append({"key": "chunk_id", "match": {"any": sorted(allowed_ids)}})
    must.append({"key": "embedding_model_id", "match": {"value": model.model_key}})
    return {"must": must}


def check_payload(payload: dict[str, Any], *, tenant: dict[str, str],
                  allowed_ids: set[str], model: EmbeddingModelInfo) -> bool:
    """ADR-17 step 4: membership + tenant match, else drop (fail closed)."""
    if payload.get("chunk_id") not in allowed_ids:
        return False
    if payload.get("embedding_model_id") != model.model_key:
        return False
    return all(str(payload.get(k) or "") == v for k, v in tenant.items() if v)


class HttpQdrantStore:
    """REST transport over httpx (no qdrant-client dependency)."""

    def __init__(self, base_url: str | None = None, timeout: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base = (base_url or os.environ.get("QDRANT_URL",
                                                 "http://qdrant:6333")).rstrip("/")
        self._timeout = timeout
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._base, timeout=self._timeout,
                                 transport=self._transport)

    def ensure_collection(self, model: EmbeddingModelInfo,
                          kind: str = "kb_chunks") -> str:
        import httpx as _sync

        name = collection_name(model.model_key, kind=kind)
        if model.dimensions is None:
            raise ValidationError(
                f"embedding model {model.model_key!r} has unverified dimensions")
        body = {"vectors": {"size": model.dimensions,
                            "distance": DISTANCES.get(model.metric, "Cosine")}}
        try:
            with _sync.Client(base_url=self._base,
                              timeout=self._timeout) as client:
                r = client.put(f"/collections/{name}", json=body)
        except Exception as exc:
            raise ValidationError(f"qdrant unreachable: {exc}") from exc
        if r.status_code not in (200, 201, 409):
            raise ValidationError(
                f"qdrant ensure_collection failed ({r.status_code}): "
                f"{r.text[:200]}")
        return name

    async def upsert(self, collection: str, points: list[dict[str, Any]]) -> int:
        for p in points:
            payload = {k: p["payload"].get(k) for k in PAYLOAD_KEYS}
            if any(v is None for v in payload.values()):
                raise ValidationError(
                    "point payload must carry the full tenant/routing set "
                    f"{PAYLOAD_KEYS} (no text, no secrets)")
        async with self._client() as client:
            r = await client.put(f"/collections/{collection}/points",
                                 json={"points": points})
        if r.status_code >= 400:
            raise ValidationError(
                f"qdrant upsert failed ({r.status_code}): {r.text[:300]}")
        return len(points)

    async def search(self, collection: str, vector: list[float], *,
                     model: EmbeddingModelInfo,
                     tenant: dict[str, str],
                     allowed_ids: set[str],
                     top_k: int, score_threshold: float | None = None) -> SearchResult:
        check_space(collection, model, vector)
        body: dict[str, Any] = {
            "vector": vector, "limit": max(1, min(top_k, 100)),
            "filter": build_filter(tenant=tenant, allowed_ids=allowed_ids,
                                   model=model),
            "with_payload": True,
        }
        if score_threshold is not None:
            body["score_threshold"] = score_threshold
        async with self._client() as client:
            r = await client.post(f"/collections/{collection}/points/search",
                                  json=body)
        if r.status_code >= 400:
            raise ValidationError(
                f"qdrant search failed ({r.status_code}): {r.text[:300]}")
        return SearchResult(points=[
            ScoredPoint(point_id=str(p["id"]), score=float(p["score"]),
                        payload=dict(p.get("payload") or {}))
            for p in r.json().get("result", [])])

    async def delete_points(self, collection: str, point_ids: list[str]) -> None:
        async with self._client() as client:
            r = await client.post(f"/collections/{collection}/points/delete",
                                  json={"points": point_ids})
        if r.status_code >= 400:
            raise ValidationError(
                f"qdrant delete failed ({r.status_code}): {r.text[:300]}")

    async def point_exists(self, collection: str, point_id: str) -> bool:
        async with self._client() as client:
            r = await client.get(f"/collections/{collection}/points/{point_id}")
        if r.status_code == 404:
            return False
        if r.status_code >= 400:
            raise ValidationError(
                f"qdrant read-back failed ({r.status_code}): {r.text[:200]}")
        return True


def _score(vec: list[float], other: list[float], metric: str) -> float:
    if metric == "dot":
        return sum(a * b for a, b in zip(vec, other))
    na = math.sqrt(sum(a * a for a in vec)) or 1.0
    nb = math.sqrt(sum(b * b for b in other)) or 1.0
    return sum(a * b for a, b in zip(vec, other)) / (na * nb)


class InMemoryQdrantStore:
    """Hermetic fake: same contracts, brute-force scoring, per-test use."""

    def __init__(self) -> None:
        # collection -> {point_id: (vector, payload)}
        self._data: dict[str, dict[str, tuple[list[float], dict]] ] = {}
        self._spaces: dict[str, tuple[int, str, str]] = {}  # name -> (dims, metric, model_key)
        self.dropped_points = 0  # drift counter hook for tests

    def ensure_collection(self, model: EmbeddingModelInfo,
                          kind: str = "kb_chunks") -> str:
        name = collection_name(model.model_key, kind=kind)
        if model.dimensions is None:
            raise ValidationError(
                f"embedding model {model.model_key!r} has unverified dimensions")
        self._spaces[name] = (model.dimensions, model.metric, model.model_key)
        self._data.setdefault(name, {})
        return name

    async def upsert(self, collection: str, points: list[dict[str, Any]]) -> int:
        space = self._spaces.get(collection)
        if space is None:
            raise ValidationError(f"unknown collection {collection!r}")
        dims, _metric, model_key = space
        for p in points:
            if len(p["vector"]) != dims:
                raise ValidationError(
                    f"dims mismatch for {collection}: refusing cross-space write")
            payload = dict(p.get("payload") or {})
            if payload.get("embedding_model_id", model_key) != model_key:
                raise ValidationError(
                    f"payload model {payload.get('embedding_model_id')!r} does not "
                    f"match collection pin {model_key!r}")
            self._data[collection][str(p["id"])] = (list(p["vector"]), payload)
        return len(points)

    async def search(self, collection: str, vector: list[float], *,
                     model: EmbeddingModelInfo,
                     tenant: dict[str, str],
                     allowed_ids: set[str],
                     top_k: int, score_threshold: float | None = None) -> SearchResult:
        space = self._spaces.get(collection)
        if space is None:
            raise ValidationError(f"unknown collection {collection!r}")
        dims, metric, model_key = space
        if model.model_key != model_key:
            raise ValidationError(
                f"model mismatch: query pins {model.model_key!r} but collection "
                f"{collection!r} pins {model_key!r} (never silent switch)")
        check_space(collection, model, vector)
        if dims != len(vector):
            raise ValidationError("dims mismatch for {collection}: refusing query")
        filt = build_filter(tenant=tenant, allowed_ids=allowed_ids, model=model)
        _ = filt  # server filter is structural; fake enforces via check_payload
        scored = [
            (pid, _score(vector, vec, metric), payload)
            for pid, (vec, payload) in self._data[collection].items()
            if check_payload(payload, tenant=tenant, allowed_ids=allowed_ids,
                             model=model)
        ]
        scored.sort(key=lambda t: t[1], reverse=True)
        if score_threshold is not None:
            scored = [t for t in scored if t[1] >= score_threshold]
        return SearchResult(points=[
            ScoredPoint(point_id=pid, score=s, payload=dict(pl))
            for pid, s, pl in scored[:max(1, min(top_k, 100))]])

    async def delete_points(self, collection: str, point_ids: list[str]) -> None:
        for pid in point_ids:
            self._data.get(collection, {}).pop(str(pid), None)

    async def point_exists(self, collection: str, point_id: str) -> bool:
        return str(point_id) in self._data.get(collection, {})

    def inject_drift(self, collection: str, point_id: str, vector: list[float],
                     payload: dict[str, Any]) -> None:
        """Test hook: plant a point whose payload disagrees with PG (drift)."""
        self._data.setdefault(collection, {})[str(point_id)] = (vector, payload)

    def point_id_for(self, chunk_id: str) -> str | None:
        for _name, points in self._data.items():
            for pid, (_v, pl) in points.items():
                if pl.get("chunk_id") == chunk_id:
                    return pid
        return None
