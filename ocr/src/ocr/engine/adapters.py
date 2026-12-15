"""Document-extractor interface + local/third-party adapters.

The interface is provider-neutral: ``metadata`` (capability flags),
``extract`` (bytes/pages → :class:`ExtractionResult`), ``health`` (never
raises). The default adapter is the in-process local PaddleOCR extractor
(``paddleocr-local``, PP-OCRv5 mobile det+rec on CPU; see
``PaddleOCRExtractor`` below and ``ocr.engine.defaults``). The Qwen-VL-OCR
adapter speaks to an operator-configured deployment through an
OpenAI-compatible chat-completions endpoint with image input, returning
structured JSON that is parsed into the normalized schema; it is selected
only by explicit operator config (``OCR_ADAPTER_KIND=qwen-vl-ocr``), never
as a silent fallback. All connection details (base_url/model/credentials)
come from operator config — nothing is hardcoded — and OCR provider config
stays independent from embedding config.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import threading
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
    ValidationError,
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
    """Third-party OCR adapter (Qwen-VL-OCR via chat-completions).

    Explicit operator configuration only (``OCR_ADAPTER_KIND=qwen-vl-ocr``);
    the default adapter is the local PaddleOCR extractor. Sends each page
    image + :data:`EXTRACTION_PROMPT` to ``{base_url}/chat/completions``
    (OpenAI-compatible vision shape) and parses the JSON answer into
    :class:`ExtractionResult`. Config keys are independent from embedding
    config (``OCR_*`` env, never ``EMBD_*``).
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


# --- Local PaddleOCR extractor (default adapter) -------------------------------
#
# Runs PP-OCRv5 mobile det+rec fully on CPU inside this service: no external
# calls on
# the extraction path. Pinned bundle id (``OCR_MODEL`` default) maps to exact
# upstream model names; model mismatch and unknown bundles fail closed, never
# silently substituted. Images are decoded with PIL and passed to
# ``predict`` as in-memory numpy arrays — zero temp files by construction.

PINNED_LOCAL_MODEL = "pp-ocrv5-mobile"
PINNED_DET_MODEL = "PP-OCRv5_mobile_det"
PINNED_REC_MODEL = "PP-OCRv5_mobile_rec"
PINNED_BUNDLES = {PINNED_LOCAL_MODEL: (PINNED_DET_MODEL, PINNED_REC_MODEL)}

LOCAL_ADAPTER_NAME = "paddleocr-local"

# Validation caps, enforced BEFORE any inference (recorded in README).
LOCAL_MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MiB per page image
LOCAL_MAX_IMAGE_DIM = 6000  # px per side
LOCAL_SUPPORTED_MIME = frozenset({
    "image/png", "image/jpeg", "image/jpg", "image/webp",
    "image/bmp", "image/tiff", "image/tif",
})


def validate_local_image(data: bytes, mime_type: str):
    """Fail-closed image validation. Returns the decoded PIL RGB image.

    Raises :class:`ValidationError` (code ``VALIDATION_ERROR``) on empty,
    oversized, unsupported, corrupt, or over-dimensioned input — always
    before any model is loaded or inference runs.
    """
    from io import BytesIO

    from PIL import Image

    from ocr.core.exceptions import ValidationError

    if not data:
        raise ValidationError("empty image (0 bytes)")
    if len(data) > LOCAL_MAX_IMAGE_BYTES:
        raise ValidationError(
            f"image exceeds byte cap ({len(data)} > {LOCAL_MAX_IMAGE_BYTES} bytes)")
    mime = (mime_type or "").lower()
    if mime not in LOCAL_SUPPORTED_MIME:
        raise ValidationError(f"unsupported image mime type: {mime_type!r}")
    try:
        img = Image.open(BytesIO(data))
        img.load()  # force full decode: catches truncated/corrupt payloads
    except Exception as exc:
        raise ValidationError(
            f"corrupt image: cannot decode ({exc.__class__.__name__})") from exc
    width, height = img.size
    if max(width, height) > LOCAL_MAX_IMAGE_DIM:
        raise ValidationError(
            f"image dimensions {width}x{height} exceed cap "
            f"({LOCAL_MAX_IMAGE_DIM}px per side)")
    return img.convert("RGB")


def _warmup_fixture_png() -> bytes:
    """Synthetic warmup fixture: large black-on-white print, in memory."""
    from io import BytesIO

    from PIL import Image, ImageDraw

    img = Image.new("RGB", (1200, 400), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(("warmup fixture line one 0123456789",
                              "warmup fixture line two ABCDEFGHIJ",
                              "warmup fixture line three KLMNOPQRST")):
        draw.text((60, 60 + i * 100), line, fill="black")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class PaddleOCRExtractor(DocumentExtractor):
    """Local CPU extractor (PaddleOCR PP-OCRv5 det+rec, ``paddleocr-local``).

    Models load lazily from the persistent cache (``OCR_MODEL_CACHE``) on
    first inference — construction never touches disk or network. The single
    ``PaddleOCR`` instance is shared under a lock; blocking inference runs
    in a worker thread (see :meth:`extract`). ``require_ocr``/``health``
    stay false until :meth:`warmup` proves end-to-end extraction on the
    synthetic fixture.
    """

    def __init__(self, model: str = PINNED_LOCAL_MODEL,
                 model_cache_dir: str | None = None,
                 name: str = LOCAL_ADAPTER_NAME) -> None:
        self._model = model
        self._cache_dir = (
            model_cache_dir or os.environ.get("OCR_MODEL_CACHE", ""))
        if self._cache_dir:
            # PaddleX reads its cache home once at import; bridge our
            # OCR_MODEL_CACHE before the lazy paddle import below.
            os.environ.setdefault("PADDLE_PDX_CACHE_HOME", self._cache_dir)
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._ocr = None
        self._warmed_up = False
        self.metadata = ExtractorMetadata(name=name)

    @property
    def warmed_up(self) -> bool:
        return self._warmed_up

    def require_ocr(self) -> None:
        if not self._warmed_up:
            raise ExtractionNotCapableError(
                f"local OCR model {self._model!r} is not warmed up "
                "(warmup extraction must succeed before serving traffic)")

    def _load(self):
        """Singleton ``PaddleOCR`` instance, loaded once under a lock."""
        if self._ocr is not None:
            return self._ocr
        with self._lock:
            if self._ocr is not None:
                return self._ocr
            try:
                det_name, rec_name = PINNED_BUNDLES[self._model]
            except KeyError:
                raise ExtractionError(
                    f"unknown local OCR model {self._model!r}; "
                    "never silently substitute OCR models") from None
            from paddleocr import PaddleOCR

            params = {
                "text_detection_model_name": det_name,
                "text_recognition_model_name": rec_name,
                # Skip heavy optional submodules: plain print/table OCR only.
                "use_doc_orientation_classify": False,
                "use_doc_unwarping": False,
                "use_textline_orientation": False,
            }
            try:
                import inspect as _inspect

                accepted = set(_inspect.signature(PaddleOCR.__init__).parameters)
                params = {k: v for k, v in params.items() if k in accepted}
                # Plain Paddle CPU mode: oneDNN lacks kernels for PP-OCRv5
                # ops on some CPUs (fails closed at inference). Override
                # only for Intel boxes where oneDNN is proven working.
                mkldnn = os.environ.get("OCR_ENABLE_MKLDNN", "false").lower()
                params["enable_mkldnn"] = mkldnn == "true"
                params["cpu_threads"] = int(
                    os.environ.get("OCR_CPU_THREADS", "4"))
                self._ocr = PaddleOCR(**params)
            except Exception as exc:
                logger.warning("local OCR model load failed: %s", exc)
                raise ExtractionUnavailableError(
                    f"local OCR model load failed: {exc}") from exc
            return self._ocr

    def _page_from_result(self, result, page_no: int,
                          width: int, height: int) -> OCRPage:
        res = result[0] if isinstance(result, (list, tuple)) else result

        def _get(key: str, default):
            try:
                value = res[key]
                return default if value is None else value
            except Exception:
                return default

        texts = [str(t or "") for t in (_get("rec_texts", []) or [])]
        raw_scores = _get("rec_scores", []) or []
        raw_boxes = _get("rec_boxes", None)
        boxes = None
        try:
            import numpy as _np

            boxes = _np.asarray(raw_boxes).reshape(-1, 4) if raw_boxes is not None else None
            if boxes is not None and len(boxes) != len(texts):
                boxes = None
        except Exception:
            boxes = None
        blocks: list[OCRBlock] = []
        for i, text in enumerate(texts):
            score = None
            try:
                score = float(raw_scores[i]) if i < len(raw_scores) else None
            except (TypeError, ValueError):
                score = None
            bbox = None
            if boxes is not None and width > 0 and height > 0:
                try:
                    x0, y0, x1, y1 = (float(v) for v in boxes[i])
                    bbox = BBox(x0=max(0.0, x0 / width),
                                y0=max(0.0, y0 / height),
                                x1=min(1.0, x1 / width),
                                y1=min(1.0, y1 / height))
                except (TypeError, ValueError, IndexError):
                    bbox = None
            # Only real PaddleOCR scores are reported; missing → omitted.
            blocks.append(OCRBlock(kind="line", text=text, page_no=page_no,
                                   bbox=bbox, confidence=score))
        text = "\n".join(texts)
        scores = [b.confidence for b in blocks if b.confidence is not None]
        return OCRPage(page_no=page_no, text=text, blocks=blocks,
                       width=width, height=height,
                       confidence=(sum(scores) / len(scores)) if scores else None)

    def _extract_sync(self, images: list[bytes], *, model: str,
                      mime_type: str = "image/png") -> ExtractionResult:
        if model != self._model:
            raise ExtractionError(
                f"extractor configured for {self._model!r}, asked for {model!r}; "
                "never silently substitute OCR models")
        if not images:
            raise ExtractionError("no pages to extract")
        # ALL validation first: hermetic failures never load models or infer.
        decoded = [validate_local_image(data, mime_type) for data in images]
        ocr = self._load()
        try:
            import numpy as _np

            with self._infer_lock:  # one Paddle instance: serialize inference
                raw = [ocr.predict(_np.asarray(img)) for img in decoded]
        except ExtractionError:
            raise
        except Exception as exc:
            logger.warning("local ocr inference failed: %s", exc)
            raise ExtractionUnavailableError(str(exc)[:300]) from exc
        pages = [self._page_from_result(r, i + 1, *img.size)
                 for i, (r, img) in enumerate(zip(raw, decoded))]
        # Empty inference result (valid image, engine healthy, nothing
        # found) is an empty-CONTENT outcome, not a provider failure: 422
        # VALIDATION_ERROR like every sibling empty-content case (empty
        # images list, corrupt image, empty final text). PROVIDER_ERROR is
        # 502 + retryable -- retrying a blank page never yields text.
        if not any(p.text.strip() for p in pages):
            raise ValidationError(
                f"no text detected in {len(pages)} page(s)")
        return _assemble(pages, model=self._model, adapter=self.metadata.name)

    async def extract(self, images: list[bytes], *, model: str,
                      mime_type: str = "image/png") -> ExtractionResult:
        return await asyncio.to_thread(
            self._extract_sync, images, model=model, mime_type=mime_type)

    async def health(self) -> ExtractorHealth:
        start = time.monotonic()
        ok = self._warmed_up
        return ExtractorHealth(
            ok=ok, latency_ms=(time.monotonic() - start) * 1000,
            detail="" if ok else "local OCR warmup has not succeeded")

    def warmup(self) -> bool:
        """Load models + prove extraction on the synthetic fixture.

        Idempotent and safe to call at startup and from the pre-pull script.
        Returns True only when extraction yields non-empty text.
        """
        if self._warmed_up:
            return True
        try:
            result = self._extract_sync(
                [_warmup_fixture_png()], model=self._model,
                mime_type="image/png")
            if result.text.strip():
                self._warmed_up = True
        except Exception as exc:
            logger.warning("local OCR warmup failed: %s", exc)
        return self._warmed_up
