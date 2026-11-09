"""PDF page rasterization for OCR routing (KB ingestion).

Renders specific PDF pages to PNG bytes via pypdfium2 — in memory only,
never touches disk. One bad page never fails the document: every failure
(encrypted/corrupt/unrenderable/timeout) yields ``PageRender(ok=False)``
with the reason, so callers route per page.

One document = one ``PdfDocument`` handle shared across its pages on a
single serial worker, bounded by a per-page timeout AND a total deadline
(``min(pages * per_page, TOTAL_DEADLINE_CAP_S)``). Timeouts abandon the
slow page (fail-closed ``PageRender``) while the worker still closes its
page/bitmap and the shared doc closes last on the same worker — no
handle leaks, no use-after-close from the caller thread.

Config (env, overridable per call): ``PDF_RASTER_DPI`` (default 150),
``PDF_RASTER_MAX_PAGES`` (default 50, mirrors the OCR service cap),
``PDF_RASTER_TIMEOUT_S`` (default 30, per page, clamped > 0).
"""

from __future__ import annotations

import io
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

logger = logging.getLogger(__name__)

DEFAULT_DPI = 150
MIN_DPI = 72
MAX_DPI = 300
DEFAULT_MAX_PAGES = 50
DEFAULT_TIMEOUT_S = 30.0
#: Total-deadline backstop for one document (pending profiling: 50 pages x
#: 30 s would otherwise let one document hold the worker for 25 minutes).
TOTAL_DEADLINE_CAP_S = 120.0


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


def _clamp_timeout(value: float | None) -> float:
    """Clamp a timeout to > 0 (non-positive/invalid falls back to default).

    A zero or negative timeout would instantly fail every render; clamping
    keeps the fail-closed shape (timeouts still possible) without turning
    a misconfigured env into a silent whole-document outage."""
    try:
        timeout = DEFAULT_TIMEOUT_S if value is None else float(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_S
    return timeout if timeout > 0 else DEFAULT_TIMEOUT_S


def raster_timeout_s() -> float:
    """Per-page render timeout in seconds (clamped > 0)."""
    try:
        return _clamp_timeout(float(os.environ.get("PDF_RASTER_TIMEOUT_S",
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
        return _render_page_from_doc(doc, page_idx, dpi)
    finally:
        doc.close()


def _render_page_from_doc(doc, page_idx: int, dpi: int) -> bytes:
    """Render one 0-based page from a SHARED open document. Raises on any
    failure. Closes only its own page/bitmap — the caller owns the doc."""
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


def render_pdf_page(
    data: bytes, page_no: int, *, dpi: int | None = None,
    timeout_s: float | None = None,
) -> PageRender:
    """Render one 1-based page. Never raises; failures land in ``error``."""
    if page_no < 1:
        return PageRender(page_no=page_no, ok=False,
                          error=f"invalid page number {page_no}")
    dpi = _clamp_dpi(dpi if dpi is not None else raster_dpi())
    timeout = _clamp_timeout(raster_timeout_s() if timeout_s is None
                             else timeout_s)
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
    ``ok=False`` instead of rendering. One document opens ONE ``PdfDocument``
    shared across its pages on a single serial worker; each page gets
    ``timeout_s`` and the whole document gets
    ``min(pages * timeout_s, TOTAL_DEADLINE_CAP_S)`` — whichever trips
    first fails that page closed, the rest still attempt with what remains.
    """
    if not data:
        return [PageRender(page_no=p, ok=False, error="empty input")
                for p in (pages or [])]
    cap = max(1, max_pages) if max_pages is not None else raster_max_pages()
    per_page = _clamp_timeout(raster_timeout_s() if timeout_s is None
                              else timeout_s)
    dpi = _clamp_dpi(dpi if dpi is not None else raster_dpi())
    try:
        from pypdfium2 import PdfDocument

        doc = PdfDocument(data)  # opened ONCE per document, shared below
    except Exception as exc:  # corrupt/encrypted: no pages to render
        logger.warning("raster open failed: %s", exc)
        if pages is None:
            return []
        return [PageRender(page_no=p, ok=False,
                           error=f"could not open document: {exc}"[:300])
                for p in dict.fromkeys(pages)]
    owned_by_worker = False
    try:
        if pages is None:
            try:
                wanted = list(range(1, len(doc) + 1))
            except Exception as exc:
                logger.warning("raster page count failed: %s", exc)
                return []
        else:
            wanted = list(dict.fromkeys(pages))  # dedupe, keep order
        try:
            page_count = len(doc)
        except Exception:
            page_count = None
        out: list[PageRender | None] = [None] * len(wanted)
        pending: list[tuple[int, int]] = []  # (position, 0-based page idx)
        for i, page_no in enumerate(wanted):
            if i >= cap:
                out[i] = PageRender(page_no=page_no, ok=False,
                                    error=f"page cap {cap} exceeded")
            elif not isinstance(page_no, int) or page_no < 1:
                out[i] = PageRender(page_no=page_no, ok=False,
                                    error=f"invalid page number {page_no}")
            elif page_count is not None and page_no > page_count:
                out[i] = PageRender(
                    page_no=page_no, ok=False,
                    error=f"page {page_no} out of range ({page_count} pages)")
            else:
                pending.append((i, page_no - 1))
        if pending:
            total = min(len(pending) * per_page, TOTAL_DEADLINE_CAP_S)
            deadline = time.monotonic() + total
            # ponytail: one serial worker per document bounds peak memory;
            # the shared doc closes last on this same worker (never from
            # the caller thread while a render may still use it).
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                futures = [(i, pool.submit(_render_page_from_doc, doc,
                                           page_idx, dpi))
                           for i, page_idx in pending]
                for i, future in futures:
                    page_no = wanted[i]
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        out[i] = PageRender(
                            page_no=page_no, ok=False,
                            error="total render deadline exceeded")
                        future.cancel()
                        continue
                    try:
                        out[i] = PageRender(
                            page_no=page_no, ok=True,
                            png=future.result(
                                timeout=min(per_page, remaining)))
                    except TimeoutError:
                        out[i] = PageRender(
                            page_no=page_no, ok=False,
                            error=f"render timed out after {per_page}s")
                    except Exception as exc:  # unrenderable: fail closed
                        logger.warning("raster page %s failed: %s",
                                       page_no, exc)
                        out[i] = PageRender(page_no=page_no, ok=False,
                                            error=str(exc)[:300])
            finally:
                try:
                    # Shared-doc ownership passes to the serial worker: the
                    # close runs after any in-flight render, never from the
                    # caller thread while a render may still use the handle.
                    pool.submit(doc.close)
                    owned_by_worker = True
                except RuntimeError:
                    pass  # pool already gone; fall through to direct close
                pool.shutdown(wait=False)
        assert all(r is not None for r in out)
        return [r for r in out if r is not None]
    finally:
        if not owned_by_worker:
            try:
                doc.close()
            except Exception:
                pass
