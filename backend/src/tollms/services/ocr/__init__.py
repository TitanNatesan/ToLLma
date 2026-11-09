"""Backend view of the OCR plane: HTTP client + routing policy only.

Execution lives in the separate ``ocr`` service; the engine modules moved
there. This package keeps the two pure policy helpers the ingestion path
needs (text-sufficiency gate + routing decision — small, stable, duplicated
by value, not by reference) plus the HTTP client.

Wire contract (must match ``ocr`` service):
POST /v1/extract ``{documents: [{doc_id, images_b64, mime_type,
native_text, content_hash, force_ocr}]}`` →
``{results: [{doc_id, status, result, error, error_code}]}`` where result is
``{text, pages[{page_no,text,confidence}], tables[{page_no,rows,confidence,
caption}], headings, method, model, adapter, ...}`` or null on failure.
"""

from tollms.services.ocr.client import OcrClient

__all__ = ["OcrClient"]
