"""Document-extractor interface + Qwen-VL-OCR default adapter (3.9).

The interface is provider-neutral: ``metadata`` (capability flags),
``extract`` (bytes/pages → :class:`ExtractionResult`), ``health`` (never
raises). The recommended default speaks to a Qwen-VL-OCR deployment through
an OpenAI-compatible chat-completions endpoint with image input, returning
structured JSON that is parsed into the normalized schema. All connection
details (base_url/model/credentials) come from operator config — nothing is
hardcoded — and OCR provider config stays independent from embedding config.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx

from ocr.engine.types import (
    BBox,
    ExtractionError,
    ExtractionNotCapableError,
    ExtractionResult,
    ExtractionUnavailableError,
    OCRBlock,
    OCRPage,
    OCRTable,
    ExtractionProvenance,
)

logger = logging.getLogger(__name__)

# Retried once: gateways intermittently reject valid creds (transient 401)
# and vision models nondeterministically emit prose instead of the requested
# JSON. Persistent bad creds / broken models still fail closed on attempt 2.
_RETRYABLE_STATUSES = frozenset({401, 408, 429, 500, 502, 503, 504})
_RETRY_DELAY_S = 1.0

EXTRACTION_PROMPT = (
    "Transcribe this document page to JSON with keys: "
    '{"text": full page text in reading order, '
    '"blocks": [{"kind": "heading|paragraph|table|line", "text": ..., '
    '"bbox": [x0,y0,x1,y1] in 0-1 coordinates or null, '
    '"confidence": 0-1 or null, "level": heading depth or 0}], '
    '"tables": [{"rows": [[cell,...]], "bbox": [...] or null, '
    '"confidence": 0-1 or null, "caption": ""}], '
    '"confidence": overall 0-1 or null}. '
    "Return JSON only, no markdown fences."
)


@dataclass(frozen=True)
class ExtractorMetadata:
    name: str
    supports_ocr_extraction: bool = True
    supports_native_text: bool = False


@dataclass(frozen=True)
class ExtractorHealth:
    ok: bool
    latency_ms: float
    detail: str = ""


class DocumentExtractor(ABC):
    """Common extraction interface. ``extract`` raises normalized errors."""

    metadata: ExtractorMetadata

    @abstractmethod
    async def extract(self, images: list[bytes], *, model: str,
                      mime_type: str = "image/png") -> ExtractionResult:
        """Pages in order → normalized result. Never returns partial garbage."""

    @abstractmethod
    async def health(self) -> ExtractorHealth:
        """Liveness probe. Never raises; ``ok=False`` carries the detail."""

    def require_ocr(self) -> None:
        if not self.metadata.supports_ocr_extraction:
            raise ExtractionNotCapableError(
                f"extractor {self.metadata.name} does not support OCR extraction"
            )


def validate_ocr_capability(supports_ocr_extraction: bool | None, model: str) -> None:
    """Capability gate (3.3/3.9): explicit False rejects; None = unknown→reject.

    Unknown is fail-closed: the caller must confirm the registered model's
    ``supports_ocr_extraction`` flag before routing documents to it.
    """
    if supports_ocr_extraction is not True:
        raise ExtractionNotCapableError(
            f"model {model!r} is not confirmed for OCR extraction "
            "(supports_ocr_extraction must be True)"
        )


class QwenVLOCRExtractor(DocumentExtractor):
    """Recommended default OCR adapter (Qwen-VL-OCR via chat-completions).

    Sends each page image + :data:`EXTRACTION_PROMPT` to
    ``{base_url}/chat/completions`` (OpenAI-compatible vision shape) and
    parses the JSON answer into :class:`ExtractionResult`. Config keys are
    independent from embedding config (``OCR_*`` env, never ``EMBD_*``).
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
        name: str = "qwen-vl-ocr",
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport
        self.metadata = ExtractorMetadata(name=name)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}

    async def _extract_page(self, client: httpx.AsyncClient, image: bytes,
                            page_no: int, mime_type: str) -> OCRPage:
        b64 = base64.b64encode(image).decode()
        body = {
            "model": self._model,
            "messages": [{
                "role": "user", "content": [
                    {"type": "text", "text": EXTRACTION_PROMPT},
                    {"type": "image_url", "image_url": {
                        "url": f"data:{mime_type};base64,{b64}"}},
                ],
            }],
            "temperature": 0,
        }
        url = f"{self._base_url}/chat/completions"
        network_error: Exception | None = None
        for attempt in range(2):
            try:
                r = await client.post(url, json=body, headers=self._headers())
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                network_error = exc
                await asyncio.sleep(_RETRY_DELAY_S)
                continue
            if r.status_code >= 400:
                if r.status_code in _RETRYABLE_STATUSES and attempt == 0:
                    await asyncio.sleep(_RETRY_DELAY_S)
                    continue
                raise ExtractionError(
                    f"ocr provider error {r.status_code}: {r.text[:300]}")
            try:
                content = r.json()["choices"][0]["message"]["content"]
                payload = json.loads(_strip_fences(content))
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                if attempt == 0:
                    await asyncio.sleep(_RETRY_DELAY_S)
                    continue
                raise ExtractionError(
                    f"ocr provider returned unparseable output: {exc}") from exc
            return _page_from_payload(payload, page_no)
        raise ExtractionUnavailableError(str(network_error)[:300])

    async def extract(self, images: list[bytes], *, model: str,
                      mime_type: str = "image/png") -> ExtractionResult:
        if model != self._model:
            raise ExtractionError(
                f"extractor configured for {self._model!r}, asked for {model!r}; "
                "never silently substitute OCR models")
        if not images:
            raise ExtractionError("no pages to extract")
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout,
            ) as client:
                pages = [await self._extract_page(client, img, i + 1, mime_type)
                         for i, img in enumerate(images)]
        except ExtractionError:
            raise
        except Exception as exc:
            logger.warning("ocr extraction failed: %s", exc)
            raise ExtractionUnavailableError(str(exc)[:300]) from exc
        return _assemble(pages, model=self._model, adapter=self.metadata.name)

    async def health(self) -> ExtractorHealth:
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=5.0,
            ) as client:
                r = await client.get(f"{self._base_url}/models", headers=self._headers())
            ms = (time.monotonic() - start) * 1000
            if r.status_code >= 400:
                # Some vision gateways expose no /models; base liveness decides.
                r2 = await client.get(self._base_url, headers=self._headers())
                ms = (time.monotonic() - start) * 1000
                detail = "" if r2.status_code < 500 else f"HTTP {r2.status_code}"
                return ExtractorHealth(ok=r2.status_code < 500, latency_ms=ms,
                                       detail=detail)
            return ExtractorHealth(ok=True, latency_ms=ms)
        except Exception as exc:
            return ExtractorHealth(ok=False, latency_ms=(time.monotonic() - start) * 1000,
                                   detail=str(exc)[:200])


def _strip_fences(content: str) -> str:
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.endswith("```"):
            text = text[: -3]
    return text.strip()


def _bbox(raw: Any) -> BBox | None:
    try:
        x0, y0, x1, y1 = (float(v) for v in raw)
        return BBox(x0=x0, y0=y0, x1=x1, y1=y1)
    except (TypeError, ValueError):
        return None


def _page_from_payload(payload: dict, page_no: int) -> OCRPage:
    blocks = []
    for b in payload.get("blocks") or []:
        if not isinstance(b, dict):
            continue
        blocks.append(OCRBlock(
            kind=str(b.get("kind") or "line"), text=str(b.get("text") or ""),
            page_no=page_no,
            bbox=_bbox(b.get("bbox")) if b.get("bbox") else None,
            confidence=_safe_float(b.get("confidence")),
            level=int(b.get("level") or 0),
        ))
    tables = []
    for t in payload.get("tables") or []:
        if not isinstance(t, dict):
            continue
        tables.append(OCRTable(
            page_no=page_no, rows=[list(map(str, r)) for r in (t.get("rows") or [])],
            bbox=_bbox(t.get("bbox")) if t.get("bbox") else None,
            confidence=_safe_float(t.get("confidence")),
            caption=str(t.get("caption") or ""),
        ))
    return OCRPage(
        page_no=page_no, text=str(payload.get("text") or ""), blocks=blocks,
        tables=tables, confidence=_safe_float(payload.get("confidence")),
    )


def _safe_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _assemble(pages: list[OCRPage], *, model: str, adapter: str,
              method: str = "ocr", truncated: bool = False,
              metadata: dict | None = None) -> ExtractionResult:
    order = [p.page_no for p in pages]
    headings = [b for p in pages for b in p.blocks if b.kind == "heading"]
    paragraphs = [b for p in pages for b in p.blocks if b.kind in ("paragraph", "line")]
    tables = [t for p in pages for t in p.tables]
    confs = [p.confidence for p in pages if p.confidence is not None]
    return ExtractionResult(
        text="\n\n".join(p.text for p in pages), pages=pages, reading_order=order,
        headings=headings, paragraphs=paragraphs, tables=tables,
        confidence=(sum(confs) / len(confs)) if confs else None,
        metadata=metadata or {},
        provenance=ExtractionProvenance(
            method=method, model=model, adapter=adapter,  # type: ignore[arg-type]
            page_count=len(pages), truncated=truncated),
    )
