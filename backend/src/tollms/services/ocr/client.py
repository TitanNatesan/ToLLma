"""HTTP client for the internal OCR service (own auth, own readiness)."""

from __future__ import annotations

import os
from typing import Any

import httpx


class OcrClient:
    """Thin wrapper over POST /v1/extract, GET /v1/models, /health, /ready."""

    def __init__(self, base_url: str | None = None, token: str | None = None,
                 timeout: float = 120.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base_url = (base_url
                          or os.environ.get("OCR_URL", "http://ocr:8003")).rstrip("/")
        self._token = (token if token is not None
                       else os.environ.get("INTERNAL_OCR_TOKEN"))
        self._timeout = timeout
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    async def _get(self, path: str) -> Any:
        async with httpx.AsyncClient(
            transport=self._transport, timeout=self._timeout,
        ) as client:
            r = await client.get(f"{self._base_url}{path}", headers=self._headers())
        r.raise_for_status()
        return r.json()

    async def extract(self, documents: list[dict],
                      idempotency_key: str | None = None) -> Any:
        headers = self._headers()
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        async with httpx.AsyncClient(
            transport=self._transport, timeout=self._timeout,
        ) as client:
            r = await client.post(f"{self._base_url}/v1/extract",
                                  json={"documents": documents}, headers=headers)
        r.raise_for_status()
        return r.json()

    async def models(self) -> Any:
        return await self._get("/v1/models")

    async def health(self) -> Any:
        return await self._get("/health")

    async def ready(self) -> Any:
        return await self._get("/ready")
