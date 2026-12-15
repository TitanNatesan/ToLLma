"""HTTP client for the internal OCR service (own auth, own readiness)."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from tollms.core.config import get_settings
from tollms.services.clients.transport import pooled_client
from tollms.core.exceptions import (
    ModelNotFoundError,
    ModelUnavailableError,
    classify_provider_failure,
)

logger = logging.getLogger(__name__)


def _check_wire_shape(body: Any) -> None:
    """Validate the ocr extract wire response: a results list of per-doc items.

    Malformed payloads map to 503 (never a KeyError/TypeError 500); the raw
    shape stays in server logs only.
    """
    results = body.get("results") if isinstance(body, dict) else None
    if (not isinstance(results, list)
            or not all(isinstance(item, dict) and "doc_id" in item
                       and "status" in item for item in results)):
        logger.warning("ocr returned malformed shape: %r", str(body)[:500])
        raise ModelUnavailableError("ocr service unavailable")


class OcrClient:
    """Thin wrapper over POST /v1/extract, GET /v1/models, /health, /ready."""

    def __init__(self, base_url: str | None = None, token: str | None = None,
                 timeout: float = 120.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        # Single slot: Settings owns canonical OCR_BASE_URL + legacy
        # OCR_URL fallback via AliasChoices — no second winner here.
        self._base_url = (base_url or get_settings().ocr_base_url).rstrip("/")
        self._token = (token if token is not None
                       else os.environ.get("INTERNAL_OCR_TOKEN"))
        self._timeout = timeout
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    async def _get(self, path: str) -> Any:
        try:
            if self._transport is not None:
                # Test-only path: MockTransport injection (tester-owned tests).
                async with httpx.AsyncClient(
                    transport=self._transport, timeout=self._timeout,
                ) as client:
                    r = await client.get(f"{self._base_url}{path}", headers=self._headers())
            else:
                r = await pooled_client().get(
                    f"{self._base_url}{path}", headers=self._headers(), timeout=self._timeout
                )
        except Exception as exc:
            raise classify_provider_failure(exc) from exc
        if r.status_code == 401:
            raise ModelUnavailableError("ocr internal auth rejected (401)")
        if r.status_code >= 400:
            # Upstream bodies never reach callers: generic code, detail in logs.
            logger.warning("ocr %s error %s: %s", path, r.status_code,
                           r.text[:500])
            raise classify_provider_failure(
                RuntimeError(f"ocr error {r.status_code}"))
        try:
            return r.json()
        except ValueError as exc:
            logger.warning("ocr returned non-JSON", exc_info=True)
            raise ModelUnavailableError(
                "ocr service unavailable") from exc

    async def extract(self, documents: list[dict],
                      idempotency_key: str | None = None) -> Any:
        """POST /v1/extract for `documents`. `idempotency_key`, when given,
        is forwarded as the ``Idempotency-Key`` header for safe retries.
        Raises a classified provider error on transport/HTTP failure, or
        ModelUnavailableError on a malformed response shape."""
        headers = self._headers()
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        try:
            if self._transport is not None:
                # Test-only path: MockTransport injection (tester-owned tests).
                async with httpx.AsyncClient(
                    transport=self._transport, timeout=self._timeout,
                ) as client:
                    r = await client.post(f"{self._base_url}/v1/extract",
                                          json={"documents": documents}, headers=headers)
            else:
                r = await pooled_client().post(
                    f"{self._base_url}/v1/extract",
                    json={"documents": documents}, headers=headers, timeout=self._timeout,
                )
        except Exception as exc:
            raise classify_provider_failure(exc) from exc
        if r.status_code == 404:
            logger.warning("ocr extract endpoint not found")
            raise ModelNotFoundError("ocr extraction endpoint not found")
        if r.status_code == 401:
            raise ModelUnavailableError("ocr internal auth rejected (401)")
        if r.status_code >= 400:
            logger.warning("ocr extract error %s: %s", r.status_code,
                           r.text[:500])
            raise classify_provider_failure(
                RuntimeError(f"ocr error {r.status_code}"))
        try:
            body = r.json()
        except ValueError as exc:
            logger.warning("ocr returned non-JSON", exc_info=True)
            raise ModelUnavailableError(
                "ocr service unavailable") from exc
        _check_wire_shape(body)
        return body

    async def models(self) -> Any:
        return await self._get("/v1/models")

    async def health(self) -> Any:
        return await self._get("/health")

    async def ready(self) -> Any:
        return await self._get("/ready")
