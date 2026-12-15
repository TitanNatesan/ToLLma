"""OCR internal endpoints only. Own Bearer shared-secret auth + readiness."""

import hmac
import os
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ocr.api import service as ocr_service
from ocr.api.schemas import (
    ExtractIn,
    ExtractItemOut,
    ExtractOut,
    OcrModelRead,
)
from ocr.core.exceptions import AuthenticationError

router = APIRouter(tags=["ocr-internal"])
_bearer = HTTPBearer(auto_error=False)


def _expected_token(request: Request) -> str | None:
    token = getattr(request.app.state, "internal_token", None)
    return token if token is not None else os.environ.get("INTERNAL_OCR_TOKEN")


async def require_internal_token(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    expected = _expected_token(request)
    got = creds.credentials if creds else ""
    if not expected or not hmac.compare_digest(got, expected):
        raise AuthenticationError("invalid internal token")


async def _authed(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> bool:
    """Model identity requires the internal Bearer token; liveness stays
    open so orchestrator probes never need the secret."""
    expected = _expected_token(request)
    got = creds.credentials if creds else ""
    return bool(expected) and hmac.compare_digest(got, expected)


@router.post("/v1/extract", response_model=ExtractOut,
             dependencies=[Depends(require_internal_token)])
async def extract(
    data: ExtractIn,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ExtractOut:
    ocr_service.check_batch_size(len(data.documents))
    ocr_service.check_batch_bytes(data.documents)
    engine = request.app.state.engine
    docs, decode_errors = [], {}
    for doc in data.documents:
        item, err = ocr_service.to_extract_input(doc)
        if err:
            decode_errors[doc.doc_id] = err
        docs.append(item)
    # Engine routing decides native-text vs OCR: sufficient native text
    # skips OCR inference (the base64 decode above has already run).
    results = await engine.extract_documents(docs, idempotency_key=idempotency_key)
    out = []
    for item in results:
        # Sufficient native text wins even with corrupt images; otherwise the
        # decode error explains the failure.
        err = decode_errors.get(item.doc_id, "")
        out.append(ExtractItemOut(
            doc_id=item.doc_id, status=item.status,
            result=item.result.to_dict() if item.result else None,
            error=(err if item.status == "failed" and err else item.error),
            error_code=item.error_code))
    return ExtractOut(results=out)


@router.get("/v1/models", response_model=list[OcrModelRead],
            dependencies=[Depends(require_internal_token)])
async def list_models(request: Request) -> list[dict]:
    cfg = request.app.state.ocr_config
    warmed = bool(getattr(request.app.state.extractor, "warmed_up", False))
    return [{"model": cfg["model"], "adapter": cfg["adapter"],
             "supports_ocr_extraction": cfg.get("supports_ocr_extraction"),
             "verified": bool(cfg.get("verified", False) or warmed)}]


@router.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@router.get("/v1/health", include_in_schema=False)
async def health_v1() -> dict:
    return {"status": "ok"}


@router.get("/ready")
async def ready(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    """Readiness regardless of auth: 503 when not ready, never 200-ok.

    Unauthenticated probes get the verdict only (no model/detail — identity
    stays Bearer-gated); /health stays the open liveness probe.
    """
    from fastapi.responses import JSONResponse

    authed = await _authed(request, creds)
    cfg = request.app.state.ocr_config
    confirmed = cfg.get("supports_ocr_extraction") is True
    # Local adapters additionally gate on a successful startup warmup
    # (legacy/third-party extractors report no warmup state → treated ready).
    warmed = bool(getattr(request.app.state.extractor, "warmed_up", True))
    ready = confirmed and warmed
    if not authed:
        return JSONResponse(status_code=200 if ready else 503,
                            content={"ready": ready})
    if ready:
        detail = ""
    elif warmed:
        detail = "OCR capability unconfirmed (UNVERIFIED)"
    else:
        detail = "local OCR warmup has not succeeded"
    body = {"ready": ready, "model": cfg["model"], "detail": detail}
    return JSONResponse(status_code=200 if ready else 503, content=body)


@router.get("/v1/ready", include_in_schema=False)
async def ready_v1(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    return await ready(request, creds)
