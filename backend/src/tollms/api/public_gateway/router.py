"""Public gateway routes. Thin: translate -> execute -> serialize.

Registered with prefix ``/v1`` by the application factory. Authentication is
the `api_key_required` dependency; every shape decision lives in the shared seam (`_shared`)
or the shared translators.

B1 chat execution was removed (the Rust gateway owns chat now): this router
serves media generations only. Removed chat paths 404 through the global
StarletteHTTPException handler (NOT_FOUND envelope, same as the Rust
``route_not_found`` fallback).
"""

import base64
import time
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from tollms.api.public_gateway._shared import (
    DeniedResult,
    MediaOutcome,
    UnifiedRequest,
    api_key_required,
    client_meta,
    execute_unified,
)
from tollms.api.public_gateway.schemas import (
    ImageEditRequest,
    ImageGenerationRequest,
    VideoGenerationRequest,
)
from tollms.core.deps import get_db
from tollms.services.adapters import translators

router = APIRouter(prefix="/v1", tags=["public-gateway"])


async def _run(
    request: Request,
    db: Session,
    ctx,
    unified: UnifiedRequest,
    idempotency_key: str | None = None,
):
    return await execute_unified(
        db, ctx, unified, client_meta(request),
        idempotency_key=idempotency_key,
    )


def _denied(result: DeniedResult) -> JSONResponse:
    return JSONResponse(
        content=result.payload, status_code=result.status_code, headers=result.headers
    )


def _created() -> int:
    return int(time.time())


def _images_payload(outcome: MediaOutcome) -> dict:
    return {
        "created": _created(),
        "model": outcome.model_identifier,
        "data": [
            {"b64_json": base64.b64encode(payload).decode("ascii")}
            for payload in outcome.payloads
        ],
    }


def _video_payload(outcome: MediaOutcome) -> dict:
    return {
        "id": "video_" + uuid.uuid4().hex[:24],
        "object": "video",
        "created": _created(),
        "status": "completed",
        "model": outcome.model_identifier,
        "data": [
            {"b64_json": base64.b64encode(payload).decode("ascii")}
            for payload in outcome.payloads
        ],
    }


@router.post("/images/generations")
async def images_generations(
    data: ImageGenerationRequest,
    request: Request,
    ctx=Depends(api_key_required),
    db: Session = Depends(get_db),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    unified = translators.from_images(data.model_dump(), edits=False)
    result = await _run(request, db, ctx, unified, idempotency_key)
    if isinstance(result, DeniedResult):
        return _denied(result)
    return _images_payload(result)


@router.post("/images/edits")
async def images_edits(
    data: ImageEditRequest,
    request: Request,
    ctx=Depends(api_key_required),
    db: Session = Depends(get_db),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    unified = translators.from_images(data.model_dump(), edits=True)
    result = await _run(request, db, ctx, unified, idempotency_key)
    if isinstance(result, DeniedResult):
        return _denied(result)
    return _images_payload(result)


@router.post("/videos/generations")
async def videos_generations(
    data: VideoGenerationRequest,
    request: Request,
    ctx=Depends(api_key_required),
    db: Session = Depends(get_db),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    unified = translators.from_videos(data.model_dump())
    result = await _run(request, db, ctx, unified, idempotency_key)
    if isinstance(result, DeniedResult):
        return _denied(result)
    return _video_payload(result)
