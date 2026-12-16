"""Platform-admin embd service management (model-agnostic operations).

All endpoints are platform-admin gated at the router; this service never
sees user sessions. The Bearer token for embd lives server-side only
(``EmbdClient`` reads it from env) and never appears in any response.
Unknown catalog models are a 404 oracle; failures leave prior config
untouched (explicit error, never a silent switch).
"""

from __future__ import annotations

import logging
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.api.embedding_service.schemas import (
    BenchmarkIn,
    DownloadIn,
    ServiceConfigIn,
    SwitchIn,
)
from tollms.core.config import get_settings
from tollms.core.exceptions import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from tollms.models.embedding_models import ACTIVE, EmbeddingModel
from tollms.models.kb import KnowledgeBase
from tollms.services.embedding_mappings.mapping import collection_name_for
from tollms.services.embeddings import executor as embedding_executor
from tollms.services.embeddings.errors import (
    EmbeddingDimensionError,
    EmbeddingModelUnavailableError,
)

logger = logging.getLogger(__name__)


def _client(embd_client_factory=None):
    if embd_client_factory is not None:
        return embd_client_factory()
    from tollms.services.embeddings.client import EmbdClient

    return EmbdClient()


def _registry_key_for(embd_model_id: str) -> str:
    """Sanitize a raw embd id into a valid registry/Qdrant key space."""
    key = re.sub(r"[^a-z0-9_.\-]", "-", embd_model_id.lower()).strip("-")
    collection_name_for(key or "invalid")  # explicit 422 when unmappable
    return key


def _resolve_target(db: Session, model_id: str) -> tuple[str, str]:
    """Map a registry key (or raw embd id) to (registry_key, embd_model_id).

    Platform rows carry the embd deployment id in ``deployment_ref``; a
    bare embd id resolves to itself for the deployment and to a sanitized
    key (valid in Qdrant collection names) for the registry.
    """
    row = db.scalar(select(EmbeddingModel).where(
        EmbeddingModel.model_key == model_id))
    if row is not None:
        return row.model_key, row.deployment_ref or row.model_key
    return _registry_key_for(model_id), model_id


def _catalog_entry(catalog: object, embd_model_id: str) -> dict | None:
    if not isinstance(catalog, list):
        raise ServiceUnavailableError("embedding service unavailable")
    for entry in catalog:
        if isinstance(entry, dict) and entry.get("model_id") == embd_model_id:
            return entry
    return None


def _active_view(status: object) -> dict:
    if not isinstance(status, dict):
        raise ServiceUnavailableError("embedding service unavailable")
    model_id = status.get("model_id", status.get("model"))
    dims = status.get("dimensions")
    if not isinstance(model_id, str) or not model_id:
        raise ServiceUnavailableError("embedding service unavailable")
    if not isinstance(dims, int) or isinstance(dims, bool):
        raise ServiceUnavailableError("embedding service unavailable")
    return {"model_id": model_id, "revision": status.get("revision"),
            "dimensions": dims, "lifecycle": status.get("lifecycle"),
            "runtime": status.get("runtime"), "device": status.get("device"),
            "precision": status.get("precision")}


def _kb_pins(db: Session) -> list[dict]:
    rows = list(db.execute(
        select(KnowledgeBase.embedding_model_id, func.count())
        .where(KnowledgeBase.is_deleted.is_(False))
        .group_by(KnowledgeBase.embedding_model_id)))
    pins = []
    for model_id, count in rows:
        row = db.get(EmbeddingModel, model_id) if model_id else None
        key = row.model_key if row is not None else None
        collections: list[str] = []
        if key is not None:
            for kind in ("kb_chunks", "memory_facts"):
                try:
                    collections.append(collection_name_for(key, kind=kind))
                except ValidationError:
                    logger.warning("unmappable embedding key %r", key)
        pins.append({"model_key": key, "dimensions": (row.dimensions if row else None),
                     "kb_count": int(count), "collections": collections})
    return pins


def _target_collections(registry_key: str) -> list[str]:
    out = []
    for kind in ("kb_chunks", "memory_facts"):
        try:
            out.append(collection_name_for(registry_key, kind=kind))
        except ValidationError:
            logger.warning("unmappable embedding key %r", registry_key)
    return out


async def get_status(db: Session, *, embd_client_factory=None) -> dict:
    """Live embd status plus the backend view (default, KB pins, spaces)."""
    client = _client(embd_client_factory)
    status = await client.get_status()
    active = _active_view(status)
    try:
        catalog = await client.list_models()
        catalog_error = None if isinstance(catalog, list) else "unavailable"
    except Exception as exc:
        logger.warning("embd catalog unavailable: %s", exc)
        catalog_error = str(exc)[:200]
    return {"embd": status if isinstance(status, dict) else {},
            "platform_default": get_settings().embedding_platform_default,
            "active_model": active, "kb_pins": _kb_pins(db),
            "catalog_error": catalog_error}


async def _planned(db: Session, model_id: str, revision: str | None, *,
                   embd_client_factory=None) -> tuple:
    registry_key, embd_model_id = _resolve_target(db, model_id)
    client = _client(embd_client_factory)
    status = await client.get_status()
    active = _active_view(status)
    entry = _catalog_entry(await client.list_models(), embd_model_id)
    if entry is None:
        raise NotFoundError(f"embedding model {model_id!r} not found")
    if revision is not None and entry.get("revision") not in (None, revision):
        raise ValidationError(
            f"revision {revision!r} does not match catalog "
            f"{entry.get('revision')!r}")
    dims = entry.get("dims", entry.get("dimensions"))
    source = "catalog"
    if dims is None:
        dims = entry.get("dimensions_hint")
        source = "catalog-hint"
    if embd_model_id == active["model_id"]:
        dims, source = active["dimensions"], "live"
    if dims is not None and (not isinstance(dims, int) or isinstance(dims, bool)):
        raise ServiceUnavailableError("embedding service unavailable")
    return registry_key, embd_model_id, entry, active, dims, source


async def plan_config(db: Session, data: ServiceConfigIn, *,
                      embd_client_factory=None) -> dict:
    """Validate a candidate config against the embd catalog (never applies)."""
    for field in ("device", "precision"):
        value = getattr(data, field)
        if value is not None and not value.strip():
            raise ValidationError(f"{field} must not be blank")
    registry_key, embd_model_id, entry, active, dims, source = await _planned(
        db, data.model_id, data.revision,
        embd_client_factory=embd_client_factory)
    changed = (dims != active["dimensions"]) if dims is not None else None
    same_space = (embd_model_id == active["model_id"]
                  and (dims is None or dims == active["dimensions"]))
    affected = set(_target_collections(registry_key))
    if not same_space:
        # Warn about the space being moved away from even when no KB pins
        # the active model (ad-hoc/query embeds still target it).
        active_key, _ = _resolve_target(db, active["model_id"])
        affected.update(_target_collections(active_key))
    for pin in _kb_pins(db):
        affected.update(pin["collections"])
    return {"model_id": embd_model_id, "revision": data.revision or entry.get("revision"),
            "dimensions": dims, "dimensions_source": source,
            "dimensions_changed": changed,
            "re_embedding_needed": not same_space,
            "affected_collections": sorted(affected),
            "device": data.device, "precision": data.precision,
            "batch_size": data.batch_size, "concurrency": data.concurrency,
            "normalize": data.normalize, "applied": False}


async def switch_model(db: Session, data: SwitchIn, *,
                       embd_client_factory=None) -> dict:
    """Apply an embd admin switch, validate dims live, record the registry.

    Any failure raises explicitly with prior config preserved (no registry
    write happens before the live validation passes).
    """
    registry_key, embd_model_id, entry, active, _dims, _source = await _planned(
        db, data.model_id, data.revision,
        embd_client_factory=embd_client_factory)
    client = _client(embd_client_factory)
    await client.admin_switch(embd_model_id,
                              revision=data.revision or entry.get("revision"))
    live = _active_view(await client.get_status())
    from types import SimpleNamespace

    probe_model = SimpleNamespace(
        provider="local", model_key=registry_key,
        deployment_ref=embd_model_id, dimensions=live["dimensions"],
        status="active", modalities=["text"], query_prefix="",
        doc_prefix="", normalize=True, max_batch=None, max_input_chars=None)
    try:
        vectors = await embedding_executor.embed_texts(
            db, probe_model, ["ok"], kind="query", client=client)
    except (EmbeddingDimensionError, EmbeddingModelUnavailableError):
        raise ServiceUnavailableError("embedding service unavailable") from None
    live_dims = len(vectors[0])
    if live_dims != live["dimensions"]:
        raise ServiceUnavailableError("embedding service unavailable")

    from tollms.api.embedding_models import service as registry_service

    capabilities = entry.get("capabilities") or {}
    if isinstance(capabilities, list):
        # embd catalog shape: ["text_embedding", ...]
        supports_text = "text_embedding" in capabilities
    else:
        supports_text = bool(capabilities.get("text_embedding", True))
    if not supports_text:
        raise ValidationError(
            f"embedding model {embd_model_id!r} does not support text embeddings")
    modalities = ["text"]
    if isinstance(capabilities, list):
        if "image_embedding" in capabilities or "multimodal" in capabilities:
            modalities.append("image")
    elif capabilities.get("image_embedding") or capabilities.get("multimodal"):
        modalities.append("image")
    row = db.scalar(select(EmbeddingModel).where(
        EmbeddingModel.model_key == registry_key))
    if row is None:
        row = EmbeddingModel(
            model_key=registry_key, provider="local",
            deployment_ref=embd_model_id, dimensions=live_dims,
            modalities=modalities, scope="platform", status=ACTIVE)
        db.add(row)
        db.commit()
        db.refresh(row)
    else:
        if (row.dimensions is not None and row.dimensions != live_dims
                and registry_service._has_refs(db, row.id)):
            raise ConflictError(
                "embedding identity is immutable once mappings exist; "
                "register a new model and move traffic via the "
                "dual-write/cutover migration flow instead")
        row.deployment_ref = embd_model_id
        row.dimensions = live_dims
        row.modalities = modalities
        row.status = ACTIVE
        db.commit()
        db.refresh(row)
    return {"model_id": embd_model_id,
            "revision": data.revision or entry.get("revision"),
            "dimensions": live_dims, "registry_model_key": row.model_key,
            "registry_row_id": row.id,
            "platform_default": get_settings().embedding_platform_default,
            "previous_active": active}


async def download_model(db: Session, data: DownloadIn, *,
                         embd_client_factory=None) -> dict:
    """Proxy an embd admin download (new models arrive this way: no
    allowlist gate, platform-admin gate at the router suffices)."""
    _ = db
    client = _client(embd_client_factory)
    return {"result": await client.admin_download(
        data.model_id, revision=data.revision)}


async def list_catalog_models(db: Session, *,
                                embd_client_factory=None) -> list[dict]:
    """Proxy the embd catalog for the frontend contract (platform-admin).

    Each entry: ``{model_id, revision, dims (live or catalog-hint),
    downloaded, capabilities}``. ``dims`` is None only when neither live
    dims nor a static hint exist.
    """
    _ = db
    client = _client(embd_client_factory)
    catalog = await client.list_models()
    if not isinstance(catalog, list):
        raise ServiceUnavailableError("embedding service unavailable")
    out = []
    for entry in catalog:
        if not isinstance(entry, dict):
            continue
        dims = entry.get("dims", entry.get("dimensions"))
        if dims is None:
            dims = entry.get("dimensions_hint")
        out.append({
            "model_id": entry.get("model_id"),
            "revision": entry.get("revision"),
            "dims": dims,
            "downloaded": entry.get("downloaded"),
            "capabilities": entry.get("capabilities"),
        })
    return out


async def list_downloads(db: Session, *, embd_client_factory=None) -> dict:
    """Proxy embd admin download inventory."""
    _ = db
    client = _client(embd_client_factory)
    return {"result": await client.admin_downloads()}


async def run_benchmark(db: Session, data: BenchmarkIn, *,
                        embd_client_factory=None) -> dict:
    """Proxy an embd admin benchmark (small explicit input cap).

    Contract: ``{model_id?, texts[]}`` in, ``{texts}`` on the wire (embd
    always benchmarks the ACTIVE model; ``model_id`` only validates the
    target exists — 404 unknown — and never leaks into the payload).
    """
    _ = db
    payload: dict = {}
    if data.model_id is not None:
        _resolve_target(db, data.model_id)
    if data.texts is not None:
        for text in data.texts:
            if not text.strip() or len(text) > 2000:
                raise ValidationError(
                    "benchmark inputs must be 1..2000 chars each")
        payload["texts"] = list(data.texts)
    client = _client(embd_client_factory)
    return {"result": await client.admin_benchmark(payload)}
