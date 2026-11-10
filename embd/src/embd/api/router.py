"""embd internal endpoints. Bearer shared-secret auth, never user session.

- ``GET /health``: open liveness (no model touch, no inference).
- ``GET /ready``: open verdict — loaded-flag + last-validate timestamp
  (RC-3: NO inference inside the probe; inference under a 3s probe is what
  marked a serving box unhealthy).
- ``GET /v1/status``: full model + runtime + metrics (Bearer).
- ``GET /v1/models``: verified catalog with downloaded flags (Bearer).
- ``POST /v1/embeddings``: new text-embedding contract (Bearer).
- ``POST /v1/embed``: legacy contract, same engine (kept, not removed).
- ``POST /v1/embed-image``: 422 unless the active model is multimodal.
- ``/v1/admin/*``: download / downloads / switch / benchmark (Bearer).
"""

import hmac
import os
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from embd.api.schemas import (
    AdminModelIn,
    BenchmarkIn,
    EmbedImageIn,
    EmbedIn,
    EmbeddingsIn,
    EmbeddingsOut,
    EmbedOut,
)
from embd.core.exceptions import ValidationError
from embd.engine.manager import ModelManager
from embd.engine.types import MAX_BATCH

# Pre-inference request-byte guard: 128 items x 15000 chars = 1.92M chars
# worst case (~1.9MB ASCII, up to ~7.7MB fully 4-byte UTF-8). Reject above
# 4MiB before tokenization/inference ever allocates.
MAX_EMBED_BYTES = 4 * 1024 * 1024

router = APIRouter(tags=["embd-internal"])
_bearer = HTTPBearer(auto_error=False)


def _manager(request: Request) -> ModelManager:
    manager = getattr(request.app.state, "manager", None)
    if manager is None:
        from embd.engine.types import EmbeddingModelUnavailableError
        raise EmbeddingModelUnavailableError("embedding engine not configured")
    return manager


def _expected_token(request: Request) -> str | None:
    token = getattr(request.app.state, "internal_token", None)
    return token if token is not None else os.environ.get("INTERNAL_EMBED_TOKEN")


async def require_internal_token(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    expected = _expected_token(request)
    got = creds.credentials if creds else ""
    if not expected or not hmac.compare_digest(got, expected):
        from embd.core.exceptions import AuthenticationError
        raise AuthenticationError("invalid internal token")


async def _authed(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> bool:
    expected = _expected_token(request)
    got = creds.credentials if creds else ""
    return bool(expected) and hmac.compare_digest(got, expected)


def _check_bytes(items: list[str]) -> None:
    total = sum(len(item.encode("utf-8")) for item in items)
    if total > MAX_EMBED_BYTES:
        raise ValidationError(
            f"embed batch too large: {total} bytes > {MAX_EMBED_BYTES}")


# --- liveness / readiness (open) -------------------------------------------

@router.get("/health")
async def health(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    if not await _authed(request, creds):
        return {"status": "ok"}
    manager = _manager(request)
    active = manager.active
    return {"status": "ok",
            "model_keys": [active.model_id] if active else []}


@router.get("/v1/health", include_in_schema=False)
async def health_v1(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    return await health(request, creds)


@router.get("/ready")
async def ready(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    """Readiness verdict WITHOUT inference (RC-3 fix).

    Unauthenticated probes get the verdict only (ready + lifecycle +
    last_validate_ts); inventory stays Bearer-gated.
    """
    from fastapi.responses import JSONResponse

    manager = _manager(request)
    body: dict = {"ready": manager.ready, "lifecycle": manager.lifecycle,
                  "last_validate_ts": manager.status()["last_validate_ts"]}
    if await _authed(request, creds):
        active = manager.active
        body["model_id"] = active.model_id if active else None
        body["dimensions"] = active.dimensions if active else None
        body["detail"] = manager.status()["last_error"]
    return JSONResponse(status_code=200 if manager.ready else 503, content=body)


@router.get("/v1/ready", include_in_schema=False)
async def ready_v1(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    return await ready(request, creds)


# --- model inventory / status (Bearer) --------------------------------------

@router.get("/v1/status", dependencies=[Depends(require_internal_token)])
async def model_status(request: Request) -> dict:
    return _manager(request).status()


@router.get("/v1/models", dependencies=[Depends(require_internal_token)])
async def list_models(request: Request) -> list[dict]:
    return _manager(request).catalog()


# --- embeddings --------------------------------------------------------------

@router.post("/v1/embeddings", response_model=EmbeddingsOut,
             dependencies=[Depends(require_internal_token)])
async def embeddings(data: EmbeddingsIn, request: Request) -> dict:
    _check_bytes(data.input)
    manager = _manager(request)
    return await manager.embed_texts(
        data.input, kind=data.kind, model=data.model,
        request_id=uuid.uuid4().hex[:12])


# Only the platform-default alias survives: it resolves to the ACTIVE model
# (single-space guarantee). Raw deployment ids must match active exactly;
# anything else 404s with a hint naming the serving model + dims.
_LEGACY_ALIASES = {"platform-default"}


@router.post("/v1/embed", response_model=EmbedOut,
             dependencies=[Depends(require_internal_token)])
async def embed(data: EmbedIn, request: Request, response: Response) -> EmbedOut:
    """Legacy contract (kept): same engine, deprecation noted in header."""
    _check_bytes(data.inputs)
    manager = _manager(request)
    model = (None if data.model_key in _LEGACY_ALIASES
             or (manager.active and data.model_key == manager.active.model_id)
             else data.model_key)
    result = await manager.embed_texts(
        data.inputs, kind=data.kind, model=model,
        request_id=uuid.uuid4().hex[:12])
    # Unknown keys surface as 404 from the manager; legacy-shaped body out.
    response.headers["Deprecation"] = "true"
    response.headers["Sunset"] = "POST /v1/embeddings"
    return EmbedOut(model_key=result["model"], dimensions=result["dimensions"],
                    embeddings=result["embeddings"], tokens=0)


@router.post("/v1/embed-image", response_model=EmbedOut,
             dependencies=[Depends(require_internal_token)])
async def embed_image(data: EmbedImageIn, request: Request) -> EmbedOut:
    manager = _manager(request)
    model = (None if data.model_key in _LEGACY_ALIASES
             or (manager.active and data.model_key == manager.active.model_id)
             else data.model_key)
    result = await manager.embed_images(
        data.images_b64, instruction=data.instruction, model=model)
    return EmbedOut(model_key=result["model"], dimensions=result["dimensions"],
                    embeddings=result["embeddings"], tokens=0)


# --- admin (Bearer) -----------------------------------------------------------

@router.post("/v1/admin/download", dependencies=[Depends(require_internal_token)])
async def admin_download(data: AdminModelIn, request: Request) -> dict:
    return await _manager(request).admin_download(data.model_id, data.revision)


@router.get("/v1/admin/downloads", dependencies=[Depends(require_internal_token)])
async def admin_downloads(request: Request) -> list[dict]:
    return _manager(request).downloads()


@router.post("/v1/admin/switch", dependencies=[Depends(require_internal_token)])
async def admin_switch(data: AdminModelIn, request: Request) -> dict:
    return await _manager(request).admin_switch(data.model_id, data.revision)


@router.post("/v1/admin/benchmark", dependencies=[Depends(require_internal_token)])
async def admin_benchmark(data: BenchmarkIn, request: Request) -> dict:
    _check_bytes(data.texts)
    return await _manager(request).admin_benchmark(data.texts)


@router.get("/v1/max-batch", include_in_schema=False)
async def max_batch() -> dict:
    return {"max_batch": MAX_BATCH}
