"""embd internal endpoints only. Bearer shared-secret auth, never user session."""

import hmac
import os
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from tollms.api.embd import service as embd_service
from tollms.api.embd.schemas import EmbedIn, EmbedOut
from tollms.core.exceptions import AuthenticationError
from tollms.services.embeddings.types import MAX_BATCH

router = APIRouter(tags=["embd-internal"])
_bearer = HTTPBearer(auto_error=False)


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
        raise AuthenticationError("invalid internal token")


@router.post("/v1/embed", response_model=EmbedOut,
             dependencies=[Depends(require_internal_token)])
async def embed(data: EmbedIn, request: Request) -> EmbedOut:
    engine = request.app.state.engine
    result = await engine.embed_texts(data.inputs, kind=data.kind,
                                      resource_pin=data.model_key)
    return EmbedOut(model_key=result.model_key, dimensions=result.dimensions,
                    embeddings=result.embeddings, tokens=result.tokens)


@router.get("/v1/models", dependencies=[Depends(require_internal_token)])
async def list_models(request: Request) -> list[dict]:
    registry: embd_service.InMemoryRegistry = request.app.state.registry
    return [r.to_dict() for r in registry.all()]


async def _authed(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> bool:
    """Inventory (model keys) requires the internal Bearer token; liveness
    stays open so orchestrator probes never need the secret."""
    expected = _expected_token(request)
    got = creds.credentials if creds else ""
    return bool(expected) and hmac.compare_digest(got, expected)


def _health_body(request: Request) -> dict:
    registry: embd_service.InMemoryRegistry = request.app.state.registry
    return {"status": "ok", "model_keys": [r.model_key for r in registry.all()]}


def _ready_body(request: Request) -> tuple[dict, bool]:
    registry: embd_service.InMemoryRegistry = request.app.state.registry
    keys = registry.servable_keys()
    ok = bool(keys)
    return ({"ready": ok, "model_keys": keys,
             "detail": "" if ok else "no active model with verified dimensions"}, ok)


@router.get("/health")
async def health(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    if not await _authed(request, creds):
        return {"status": "ok"}
    return _health_body(request)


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
    from fastapi.responses import JSONResponse

    if not await _authed(request, creds):
        return {"status": "ok"}
    body, ok = _ready_body(request)
    return JSONResponse(status_code=200 if ok else 503, content=body)


@router.get("/v1/ready", include_in_schema=False)
async def ready_v1(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    return await ready(request, creds)


@router.get("/v1/max-batch", include_in_schema=False)
async def max_batch() -> dict:
    return {"max_batch": MAX_BATCH}
