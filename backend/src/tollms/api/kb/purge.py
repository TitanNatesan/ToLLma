"""Purge seams: Qdrant + object-store hooks for KB deletion/retirement.

Ownership: this module DEFINES the seams; real backends are installed by
``register_default_backends`` at app startup (lifespan). Routers and
services call only the ``purge_*`` / ``store_*`` / ``drop_*`` dispatchers
below — never a vector or storage client directly.

Before registration (e.g. unit tests that never run lifespan), the
defaults are deliberately boring and single-process-safe (ADR-02):
- object store: local directory (``$TMPDIR/tollms-kb/<uri path>``);
- Qdrant purger / collection dropper: log-and-report ``unconfigured`` so
  DELETE/retire never hard-fail, while the call itself is still recorded
  in tests via ``register_*``.
"""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

from tollms.core.exceptions import ValidationError

logger = logging.getLogger(__name__)

QdrantPurger = Callable[[list[str]], dict]
CollectionDropper = Callable[[str], dict]
ObjectPutter = Callable[[str, bytes, str], str]
ObjectDeleter = Callable[[str], None]
ObjectReader = Callable[[str], bytes]


def _default_qdrant_purger(point_ids: list[str]) -> dict:
    logger.warning("kb purge: no Qdrant purger registered; %d point(s) skipped",
                   len(point_ids))
    return {"purged": 0, "backend": "unconfigured", "point_ids": point_ids}


def _default_collection_dropper(collection_name: str) -> dict:
    logger.warning("kb retire: no collection dropper registered; %s kept",
                   collection_name)
    return {"dropped": False, "backend": "unconfigured",
            "collection_name": collection_name}


def _store_root() -> Path:
    root = Path(os.environ.get("TOLLMS_KB_STORE", Path(tempfile.gettempdir()) / "tollms-kb"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _default_path(uri: str) -> Path:
    root = _store_root().resolve()
    dest = (root / uri.replace("://", "/")).resolve()
    if dest != root and root not in dest.parents:
        raise ValidationError("invalid kb storage uri")
    return dest


def _default_put(uri: str, data: bytes, mime: str) -> str:
    path = _default_path(uri)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return uri


def _default_delete(uri: str) -> None:
    path = _default_path(uri)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.exception("kb purge: failed to delete object %s", uri)


def _default_read(uri: str) -> bytes:
    try:
        return _default_path(uri).read_bytes()
    except FileNotFoundError:
        raise ValidationError("kb object is missing from storage") from None


_qdrant_purger: QdrantPurger = _default_qdrant_purger
_collection_dropper: CollectionDropper = _default_collection_dropper
_object_putter: ObjectPutter = _default_put
_object_deleter: ObjectDeleter = _default_delete
_object_reader: ObjectReader = _default_read


def register_qdrant_purger(fn: QdrantPurger) -> None:
    """Install the Qdrant point deleter (real backend or test fake)."""
    global _qdrant_purger
    _qdrant_purger = fn


def register_collection_dropper(fn: CollectionDropper) -> None:
    """Install the Qdrant collection dropper (real backend or test fake)."""
    global _collection_dropper
    _collection_dropper = fn


def register_object_store(put: ObjectPutter, delete: ObjectDeleter,
                            read: ObjectReader | None = None) -> None:
    """Install the object-store backend (real backend or test fake)."""
    global _object_putter, _object_deleter, _object_reader
    _object_putter, _object_deleter = put, delete
    if read is not None:
        _object_reader = read


def reset_seams() -> None:
    """Tests only: restore the boring defaults."""
    global _qdrant_purger, _collection_dropper, _object_putter, _object_deleter
    global _object_reader
    _qdrant_purger = _default_qdrant_purger
    _collection_dropper = _default_collection_dropper
    _object_putter, _object_deleter = _default_put, _default_delete
    _object_reader = _default_read


def purge_points(point_ids: list[str]) -> dict:
    """Delete Qdrant points AFTER PG tombstone, BEFORE PG row deletes."""
    return _qdrant_purger(list(point_ids))


def drop_collection(collection_name: str) -> dict:
    """Drop a retired embedding collection offline (migration retire)."""
    return _collection_dropper(collection_name)


def store_object(uri: str, data: bytes, mime: str) -> str:
    """Persist upload bytes; returns the canonical ``storage_uri``."""
    return _object_putter(uri, data, mime)


def delete_object(uri: str) -> None:
    """Delete one stored object (purge path, after the Qdrant sweep)."""
    _object_deleter(uri)


def read_object(uri: str) -> bytes:
    """Read one stored object (ingest pipeline input)."""
    return _object_reader(uri)


def _qdrant_base() -> str:
    return os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/")


def _real_qdrant_purger(point_ids: list[str]) -> dict:
    """Delete points from every ``kb_chunks__*`` collection. Mock-safe: an
    unreachable Qdrant reports ``unreachable`` instead of raising, so the PG
    purge path still lands (orphan points fail closed at read time)."""
    ids = list(point_ids)
    if not ids:
        return {"purged": 0, "backend": "qdrant", "point_ids": ids}
    import httpx

    try:
        with httpx.Client(timeout=5.0) as client:
            names = [c["name"] for c in client.get(
                f"{_qdrant_base()}/collections").json().get(
                    "result", {}).get("collections", [])
                if c["name"].startswith("kb_chunks__")]
            for name in names:
                client.post(f"{_qdrant_base()}/collections/{name}/points/delete",
                            json={"points": ids})
    except Exception as exc:
        logger.warning("kb purge: qdrant unreachable, %d point(s) left for "
                       "the sweeper: %s", len(ids), exc)
        return {"purged": 0, "backend": "unreachable", "point_ids": ids}
    return {"purged": len(ids), "backend": "qdrant",
            "collections": names, "point_ids": ids}


def _real_collection_dropper(collection_name: str) -> dict:
    """Drop one retired collection. Mock-safe (never raises)."""
    import httpx

    try:
        with httpx.Client(timeout=5.0) as client:
            r = client.delete(
                f"{_qdrant_base()}/collections/{collection_name}")
    except Exception as exc:
        logger.warning("kb retire: qdrant unreachable, %s kept: %s",
                       collection_name, exc)
        return {"dropped": False, "backend": "unreachable",
                "collection_name": collection_name}
    if r.status_code == 404:
        return {"dropped": False, "backend": "missing",
                "collection_name": collection_name}
    if r.status_code >= 400:
        logger.warning("kb retire: drop %s failed (%s): %s",
                       collection_name, r.status_code, r.text[:200])
        return {"dropped": False, "backend": "error",
                "status": r.status_code, "collection_name": collection_name}
    return {"dropped": True, "backend": "qdrant",
            "collection_name": collection_name}


def _attachment_root() -> Path:
    from tollms.services.gateway.attachments import storage_root

    root = storage_root() / "kb"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _attachment_path(uri: str) -> Path:
    root = _attachment_root().resolve()
    dest = (root / uri.replace("://", "/")).resolve()
    if dest != root and root not in dest.parents:
        raise ValidationError("invalid kb storage uri")
    return dest


def _attachment_put(uri: str, data: bytes, mime: str) -> str:
    path = _attachment_path(uri)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return uri


def _attachment_delete(uri: str) -> None:
    try:
        _attachment_path(uri).unlink(missing_ok=True)
    except OSError:
        logger.exception("kb purge: failed to delete object %s", uri)


def _attachment_read(uri: str) -> bytes:
    try:
        return _attachment_path(uri).read_bytes()
    except FileNotFoundError:
        raise ValidationError("kb object is missing from storage") from None


def register_default_backends() -> None:
    """App wiring: real Qdrant + attachment-backed object store.

    Called once from the app lifespan (never on bare import, so unit tests
    keep the boring defaults until they ``register_*`` their own fakes).
    Every backend is mock-safe: unreachable infrastructure reports a status
    dict instead of raising, so deletes/retires land in PG first.
    """
    register_qdrant_purger(_real_qdrant_purger)
    register_collection_dropper(_real_collection_dropper)
    register_object_store(_attachment_put, _attachment_delete, _attachment_read)
