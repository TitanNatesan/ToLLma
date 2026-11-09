"""embd internal endpoints only. Bearer shared-secret auth, never user session."""

import hmac
import os
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from embd.api import service as embd_service
from embd.api.schemas import EmbedIn, EmbedOut
from embd.core.exceptions import AuthenticationError
from embd.engine.types import MAX_BATCH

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


async def _ready_body(request: Request) -> tuple[dict, bool]:
    """Registry + live adapter probe. Ready iff at least one servable row
    answers the adapter health check; a dead provider is 503, never 200-ok.
    """
    registry: embd_service.InMemoryRegistry = request.app.state.registry
    keys = registry.servable_keys()
    if not keys:
        return ({"ready": False, "model_keys": [],
                 "detail": "no active model with verified dimensions"}, False)
    engine = getattr(request.app.state, "engine", None)
    factory = getattr(engine, "_adapters", None) if engine is not None else None
    if factory is None:
        return ({"ready": False, "model_keys": keys,
                 "detail": "embedding engine not configured"}, False)
    healthy: list[str] = []
    for key in keys:
        row = registry.get(key)
        try:
            adapter = factory(row)
            probe = await adapter.health()
            if probe.ok:
                healthy.append(key)
        except Exception:
            continue
    if healthy:
        return ({"ready": True, "model_keys": healthy, "detail": ""}, True)
    return ({"ready": False, "model_keys": keys,
             "detail": f"adapter unreachable for: {', '.join(keys)}"}, False)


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
    """Readiness regardless of auth: 503 when not ready, never 200-ok.

    Unauthenticated probes get the verdict only (no model_keys/detail —
    inventory stays Bearer-gated); /health stays the open liveness probe.
    """
    from fastapi.responses import JSONResponse

    authed = await _authed(request, creds)
    body, ok = await _ready_body(request)
    if not authed:
        body = {"ready": body["ready"]}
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
