"""Shared services-layer embedding execution (local embd + external BYOK).

Public helper API used by KB ingest/retrieval, memory worker/recall, eval
executor, embedding test probes and management probes:

* ``async embed_texts(db, model, texts, *, kind="document", client=None,
  actor_user_id=None) -> list[list[float]]``
* ``embed_texts_sync(...)`` sync wrapper (handles an already-running loop)
* ``embed_query(db, model, query, ...)`` / ``embed_query_factory(...)`` /
  ``embed_batch_factory(...)`` callback builders
* ``check_dims(model, vectors)`` / ``local_wire_model_id(model)``

Execution rules (fail closed, no silent space switch):

* **Local/platform rows** (``provider != "external"``): POST through
  ``EmbdClient.embed_texts`` with wire id ``deployment_ref or model_key``.
  Prefixes and L2 normalization remain server-side in embd (``kind`` is
  forwarded); this executor never re-applies them. Inputs are split by
  ``min(model.max_batch or 128, 128)``; ``max_input_chars`` and returned
  dimensions are validated exactly.
* **External BYOK rows** (``provider == "external"``): require an active,
  owner-scope ``provider_id`` from a family that supports embeddings
  (``OPENAI``/``CUSTOM``) and an owner-scope ``credential_secret_id``.
  Secret material is resolved through the audited vault (memory only, never
  logged) and the batch rides the canonical provider-runtime embeddings
  endpoint via ``services.clients.provider_runtime.call_endpoint`` with
  ``endpoint="embeddings"`` (HTTP + broker credential_ref when armed; offline
  embedded canonical core in tests) — never a platform-side adapter call.
  Registry ``query_prefix``/``doc_prefix`` are applied once (idempotent when
  the text already starts with the prefix) and L2 normalization is applied
  once only when the returned vector is not already unit length.
* Missing/invalid provider, credential secret, provider credentials family,
  malformed response, batch misalignment or dimension mismatch all raise the
  embedding taxonomy errors; nothing is fabricated.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import math
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from sqlalchemy.orm import Session

from tollms.core.exceptions import ValidationError
from tollms.services.embeddings.errors import (
    EmbeddingAuthError,
    EmbeddingCapabilityError,
    EmbeddingDimensionError,
    EmbeddingKind,
    EmbeddingModelUnavailableError,
    MAX_BATCH,
    normalize_embedding_error,
)

logger = logging.getLogger(__name__)

_EMBEDDING_FAMILIES = frozenset({"OPENAI", "CUSTOM"})
_EXTERNAL = "external"


def local_wire_model_id(model: Any) -> str:
    """embd wire id: deployment_ref or model_key (never bare key when ref)."""
    wire = getattr(model, "deployment_ref", None) or getattr(model, "model_key", None)
    if not wire or not str(wire).strip():
        raise ValidationError("embedding model has no servable identity")
    return str(wire)


def _is_external(model: Any) -> bool:
    return str(getattr(model, "provider", "local") or "local").lower() == _EXTERNAL


def _model_dimensions(model: Any) -> int:
    dims = getattr(model, "dimensions", None)
    if not isinstance(dims, int) or isinstance(dims, bool) or dims <= 0:
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    return dims


def _check_model_servable(model: Any) -> None:
    if model is None:
        raise ValidationError("embedding model is required")
    status = getattr(model, "status", None)
    if status is not None and str(status).lower() != "active":
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    if getattr(model, "is_active", True) is False:
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    modalities = getattr(model, "modalities", None)
    supports_text = getattr(model, "supports_text_embeddings", False)
    if modalities and "text" not in modalities and not supports_text:
        raise EmbeddingCapabilityError(
            f"embedding model {getattr(model, 'model_key', '?')!r} "
            "does not support text embeddings"
        )


def _validate_inputs(model: Any, texts: list[str]) -> list[str]:
    if not isinstance(texts, list):
        raise ValidationError("embedding inputs must be a list of strings")
    for text in texts:
        if not isinstance(text, str):
            raise ValidationError("embedding inputs must be strings")
        if not text.strip():
            raise ValidationError("embedding input must not be blank")
    limit = getattr(model, "max_input_chars", None)
    if isinstance(limit, int) and limit > 0:
        for text in texts:
            if len(text) > limit:
                raise ValidationError(
                    f"embedding input exceeds max_input_chars ({limit})")
    return list(texts)


def _batch_size(model: Any) -> int:
    configured = getattr(model, "max_batch", None)
    if isinstance(configured, int) and not isinstance(configured, bool) and configured > 0:
        return max(1, min(configured, MAX_BATCH))
    return MAX_BATCH


def _validate_vectors(model: Any, vectors: Any, expected_count: int) -> list[list[float]]:
    dims = _model_dimensions(model)
    if not isinstance(vectors, list):
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    if len(vectors) != expected_count:
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    out: list[list[float]] = []
    for vector in vectors:
        if not isinstance(vector, list) or not vector:
            raise EmbeddingModelUnavailableError("embedding service unavailable")
        if len(vector) != dims:
            raise EmbeddingDimensionError(
                f"embedding dims mismatch: got {len(vector)}, expected {dims}")
        clean: list[float] = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise EmbeddingModelUnavailableError("embedding service unavailable")
            number = float(value)
            if not math.isfinite(number):
                raise EmbeddingModelUnavailableError("embedding service unavailable")
            clean.append(number)
        out.append(clean)
    return out


def check_dims(model: Any, vectors: Any) -> None:
    """Compatibility helper: fail closed on malformed/wrong-dim vectors."""
    if not isinstance(vectors, list) or not vectors:
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    _validate_vectors(model, vectors, len(vectors))


def _default_embd_client():
    # Resolve the module attribute at call time so tests monkeypatching
    # ``tollms.services.embeddings.client.EmbdClient`` keep working.
    from tollms.services.embeddings import client as client_mod

    return client_mod.EmbdClient()


def _run_sync(coro: Awaitable[Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _external_identity(db: Session | None, model: Any) -> tuple[Any, Any, str]:
    """Resolve + validate provider, secret material and model identity."""
    if db is None:
        raise ValidationError(
            "external embedding model requires a database session to resolve credentials")
    owner_user_id = getattr(model, "owner_user_id", None)
    owner_org_id = getattr(model, "owner_org_id", None)
    if owner_user_id is None and owner_org_id is None:
        raise ValidationError(
            "external embedding models require an owner-scoped provider credential")
    provider_id = getattr(model, "provider_id", None)
    secret_id = getattr(model, "credential_secret_id", None)
    if provider_id is None:
        raise ValidationError("external embedding model requires provider_id")
    if secret_id is None:
        raise ValidationError("external embedding model requires credential_secret_id")

    from tollms.models.provider import Provider
    from tollms.models.secrets import Secret
    from tollms.services import provider_credentials

    try:
        provider = db.get(Provider, uuid.UUID(str(provider_id)))
    except (ValueError, TypeError):
        raise ValidationError("external embedding model provider_id is invalid") from None
    if provider is None or provider.is_deleted or not provider.is_active:
        raise ValidationError("external embedding model provider is unavailable")
    if owner_org_id is not None:
        if provider.org_id != owner_org_id:
            raise ValidationError(
                "external embedding model provider is not in the model owner scope")
    else:
        if provider.org_id is not None or provider.user_id != owner_user_id:
            raise ValidationError(
                "external embedding model provider is not in the model owner scope")

    provider_type = getattr(provider.provider_type, "value", provider.provider_type)
    provider_type = str(provider_type or "").upper()
    if provider_type not in _EMBEDDING_FAMILIES:
        raise EmbeddingCapabilityError(
            f"provider family {provider_type!r} does not support embeddings")

    try:
        secret = db.get(Secret, uuid.UUID(str(secret_id)))
    except (ValueError, TypeError):
        raise ValidationError("embedding credential_secret_id is invalid") from None
    if secret is None or secret.is_deleted:
        raise ValidationError("external embedding model credential secret is unavailable")
    if secret.kind != "provider":
        raise ValidationError("embedding credential secret must be a provider secret")
    if owner_org_id is not None:
        if secret.owner_org_id != owner_org_id:
            raise ValidationError(
                "embedding credential secret is not in the model owner scope")
    else:
        if secret.owner_user_id != owner_user_id:
            raise ValidationError(
                "embedding credential secret is not in the model owner scope")
    expires_at = getattr(secret, "expires_at", None)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise EmbeddingAuthError("embedding credential secret has expired")

    try:
        from tollms.services.secrets import resolution as secrets_engine

        material = secrets_engine.resolve_secret_material(
            db, secret_id=secret.id,
            actor_user_id=owner_user_id,
            purpose={"action": "embedding", "embedding_model_id": str(getattr(model, "id", ""))},
        )
    except Exception:
        logger.warning("embedding credential resolution failed", exc_info=True)
        raise EmbeddingAuthError("embedding credentials unavailable") from None
    if not isinstance(material, str) or not material.strip():
        raise EmbeddingAuthError("embedding credentials unavailable")

    try:
        credentials = dict(provider_credentials.decrypted_credentials(provider))
    except Exception:
        logger.warning("embedding provider credentials unreadable", exc_info=True)
        raise EmbeddingAuthError("embedding provider credentials unavailable") from None
    credentials["api_key"] = material
    if provider_type == "CUSTOM" and not str(credentials.get("base_url") or "").strip():
        raise EmbeddingAuthError("external provider credentials are incomplete")
    identity = str(getattr(model, "deployment_ref", None)
                   or getattr(model, "model_key", "") or "").strip()
    if not identity:
        raise ValidationError("external embedding model has no deployment identity")
    return provider, credentials, f"{provider_type.lower()}/{identity}"


def _external_prepare(model: Any, texts: list[str], kind: str) -> list[str]:
    prefix = (getattr(model, "query_prefix", "") if kind == "query"
              else getattr(model, "doc_prefix", "")) or ""
    prepared: list[str] = []
    for text in texts:
        if prefix and not text.startswith(prefix):
            text = f"{prefix}{text}"
        prepared.append(text)
    return prepared


def _external_normalize(model: Any, vectors: list[list[float]]) -> list[list[float]]:
    if not bool(getattr(model, "normalize", True)):
        return vectors
    out: list[list[float]] = []
    for vector in vectors:
        norm = math.sqrt(sum(v * v for v in vector))
        if norm > 0 and abs(norm - 1.0) > 1e-6:
            out.append([v / norm for v in vector])
        else:
            out.append(vector)
    return out


async def _embed_external(
    db: Session | None, model: Any, texts: list[str], *, kind: str,
) -> list[list[float]]:
    provider, credentials, model_identifier = _external_identity(db, model)
    provider_type = str(getattr(provider.provider_type, "value",
                                provider.provider_type)).upper()
    from tollms.services.adapters.base import ChatMessage
    from tollms.services.adapters.unified import UnifiedRequest
    from tollms.services.clients import provider_runtime as provider_runtime_client

    prepared = _external_prepare(model, texts, kind)
    limit = getattr(model, "max_input_chars", None)
    if isinstance(limit, int) and limit > 0:
        for text in prepared:
            if len(text) > limit:
                raise ValidationError(
                    f"embedding input exceeds max_input_chars ({limit})")
    batch_size = _batch_size(model)
    output: list[list[float]] = []
    for start in range(0, len(prepared), batch_size):
        batch = prepared[start:start + batch_size]
        unified = UnifiedRequest(
            endpoint="embeddings",
            model_identifier=model_identifier,
            messages=[ChatMessage(role="user", content=text) for text in batch],
            provider_type=provider_type,
            model_metadata={
                "model_id": getattr(model, "deployment_ref", None) or model.model_key,
                "name": model.model_key,
            },
        )
        try:
            vectors = await provider_runtime_client.call_endpoint(
                None,
                "embeddings",
                provider_key=str(getattr(provider, "id", "") or "") or None,
                request_id=uuid.uuid4().hex,
                unified=unified,
                provider_id=getattr(provider, "id", None),
                provider_type=provider_type,
                model_metadata=dict(unified.model_metadata),
                offline_credentials=lambda creds=dict(credentials): dict(creds),
            )
        except (ValidationError, EmbeddingAuthError, EmbeddingCapabilityError,
                EmbeddingDimensionError, EmbeddingModelUnavailableError):
            raise
        except Exception as exc:
            logger.warning("external embedding call failed: %s", type(exc).__name__)
            raise normalize_embedding_error(exc) from exc
        validated = _validate_vectors(model, vectors, len(batch))
        output.extend(_external_normalize(model, validated))
    return output


async def _embed_local(
    model: Any, texts: list[str], *, kind: str, client: Any = None,
) -> list[list[float]]:
    wire_model = local_wire_model_id(model)
    active_client = client if client is not None else _default_embd_client()
    batch_size = _batch_size(model)
    output: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]
        result = await active_client.embed_texts(wire_model, batch, kind=kind)
        vectors = result.get("embeddings") if isinstance(result, dict) else None
        output.extend(_validate_vectors(model, vectors, len(batch)))
    return output


async def embed_texts(
    db: Session | None,
    model: Any,
    texts: list[str],
    *,
    kind: EmbeddingKind = "document",
    client: Any = None,
    actor_user_id: uuid.UUID | None = None,
) -> list[list[float]]:
    """Embed ``texts`` for one pinned model (local embd or external BYOK)."""
    del actor_user_id  # resolution audits with the model owner
    _check_model_servable(model)
    _model_dimensions(model)
    if kind not in ("query", "document"):
        raise ValidationError(f"unknown embedding kind: {kind!r}")
    inputs = _validate_inputs(model, texts)
    if not inputs:
        return []
    if _is_external(model):
        return await _embed_external(db, model, inputs, kind=kind)
    return await _embed_local(model, inputs, kind=kind, client=client)


def embed_texts_sync(
    db: Session | None,
    model: Any,
    texts: list[str],
    *,
    kind: EmbeddingKind = "document",
    client: Any = None,
) -> list[list[float]]:
    return _run_sync(embed_texts(db, model, texts, kind=kind, client=client))


async def embed_query(
    db: Session | None,
    model: Any,
    query: str,
    *,
    client: Any = None,
) -> list[float]:
    vectors = await embed_texts(db, model, [query], kind="query", client=client)
    return vectors[0]


def embed_query_factory(
    db: Session | None,
    model: Any,
    *,
    client: Any = None,
) -> Callable[[str], Awaitable[list[float]]]:
    async def _embed(query: str) -> list[float]:
        return await embed_query(db, model, query, client=client)

    return _embed


def embed_batch_factory(
    db: Session | None,
    model: Any,
    *,
    kind: EmbeddingKind = "document",
    client: Any = None,
) -> Callable[[list[str]], Awaitable[list[list[float]]]]:
    async def _embed(texts: list[str]) -> list[list[float]]:
        return await embed_texts(db, model, list(texts), kind=kind, client=client)

    return _embed
