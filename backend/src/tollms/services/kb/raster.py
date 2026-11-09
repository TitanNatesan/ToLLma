"""PDF page rasterization for OCR routing (KB ingestion).

Renders specific PDF pages to PNG bytes via pypdfium2 — in memory only,
never touches disk. One bad page never fails the document: every failure
(encrypted/corrupt/unrenderable/timeout) yields ``PageRender(ok=False)``
with the reason, so callers route per page.

Config (env, overridable per call): ``PDF_RASTER_DPI`` (default 150),
``PDF_RASTER_MAX_PAGES`` (default 50, mirrors the OCR service cap),
``PDF_RASTER_TIMEOUT_S`` (default 30, per page).
"""

from __future__ import annotations

import io
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

logger = logging.getLogger(__name__)

DEFAULT_DPI = 150
MIN_DPI = 72
MAX_DPI = 300
DEFAULT_MAX_PAGES = 50
DEFAULT_TIMEOUT_S = 30.0


def raster_dpi() -> int:
    """Operator DPI for page renders (clamped to ``[MIN_DPI, MAX_DPI]``)."""
    try:
        return _clamp_dpi(int(os.environ.get("PDF_RASTER_DPI", str(DEFAULT_DPI))))
    except ValueError:
        return DEFAULT_DPI


def raster_max_pages() -> int:
    """Max pages rendered for one document (fail-closed cap)."""
    try:
        return max(1, int(os.environ.get("PDF_RASTER_MAX_PAGES",
                                        str(DEFAULT_MAX_PAGES))))
    except ValueError:
        return DEFAULT_MAX_PAGES


def raster_timeout_s() -> float:
    """Per-page render timeout in seconds."""
    try:
        return max(0.0, float(os.environ.get("PDF_RASTER_TIMEOUT_S",
                                            str(DEFAULT_TIMEOUT_S))))
    except ValueError:
        return DEFAULT_TIMEOUT_S


def _clamp_dpi(dpi: int) -> int:
    return min(MAX_DPI, max(MIN_DPI, dpi))


@dataclass(frozen=True)
class PageRender:
    """One page render: PNG bytes or a fail-closed error (never raises)."""

    page_no: int  # 1-based, matches pypdf/OCR numbering
    ok: bool
    png: bytes = b""
    error: str = ""


def _render_png(data: bytes, page_idx: int, dpi: int) -> bytes:
    """Render one 0-based page to PNG bytes. Raises on any failure."""
    from pypdfium2 import PdfDocument  # lazy: backend imports without the dep

    doc = PdfDocument(data)
    try:
        if not 0 <= page_idx < len(doc):
            raise IndexError(f"page {page_idx + 1} out of range ({len(doc)} pages)")
        page = doc[page_idx]
        try:
            bitmap = page.render(scale=_clamp_dpi(dpi) / 72.0)
            try:
                buf = io.BytesIO()
                bitmap.to_pil().save(buf, format="PNG")
                return buf.getvalue()
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        doc.close()


def render_pdf_page(
    data: bytes, page_no: int, *, dpi: int | None = None,
    timeout_s: float | None = None,
) -> PageRender:
    """Render one 1-based page. Never raises; failures land in ``error``."""
    if page_no < 1:
        return PageRender(page_no=page_no, ok=False,
                          error=f"invalid page number {page_no}")
    dpi = _clamp_dpi(dpi if dpi is not None else raster_dpi())
    timeout = raster_timeout_s() if timeout_s is None else max(0.0, timeout_s)
    # ponytail: serial worker; one page at a time bounds peak memory
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(_render_png, data, page_no - 1, dpi)
        try:
            return PageRender(page_no=page_no, ok=True,
                              png=future.result(timeout=timeout))
        except TimeoutError:
            return PageRender(page_no=page_no, ok=False,
                              error=f"render timed out after {timeout}s")
        except Exception as exc:  # encrypted/corrupt/unrenderable: fail closed
            logger.warning("raster page %s failed: %s", page_no, exc)
            return PageRender(page_no=page_no, ok=False,
                              error=str(exc)[:300])
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def render_pdf_pages(
    data: bytes, pages: list[int] | None = None, *,
    dpi: int | None = None, max_pages: int | None = None,
    timeout_s: float | None = None,
) -> list[PageRender]:
    """Render 1-based ``pages`` (default: all). Per-page errors, never raises.

    ``max_pages`` backstops unbounded callers: pages past the cap come back
    ``ok=False`` instead of rendering.
    """
    if not data:
        return [PageRender(page_no=p, ok=False, error="empty input")
                for p in (pages or [])]
    cap = max(1, max_pages) if max_pages is not None else raster_max_pages()
    if pages is None:
        try:
            from pypdfium2 import PdfDocument

            doc = PdfDocument(data)
            try:
                pages = list(range(1, len(doc) + 1))
            finally:
                doc.close()
        except Exception as exc:  # corrupt/encrypted: no pages to render
            logger.warning("raster open failed: %s", exc)
            return []
    wanted = list(dict.fromkeys(pages))  # dedupe, keep order
    out: list[PageRender] = []
    for i, page_no in enumerate(wanted):
        if i >= cap:
            out.append(PageRender(page_no=page_no, ok=False,
                                  error=f"page cap {cap} exceeded"))
            continue
        out.append(render_pdf_page(data, page_no, dpi=dpi,
                                   timeout_s=timeout_s))
    return out
