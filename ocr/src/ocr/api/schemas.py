"""OCR internal API request/response DTOs. No ORM classes."""

from pydantic import BaseModel, Field


class ExtractDocIn(BaseModel):
    doc_id: str = Field(min_length=1)
    # Item cap mirrors the engine page cap (OCR_MAX_PAGES=50): one b64 image
    # per page, so a doc can never carry more pages than the engine extracts.
    images_b64: list[str] = Field(default_factory=list, max_length=50)
    mime_type: str = "image/png"
    native_text: str | None = None
    content_hash: str = ""
    force_ocr: bool = False


class ExtractIn(BaseModel):
    documents: list[ExtractDocIn] = Field(min_length=1, max_length=10)


class ExtractItemOut(BaseModel):
    doc_id: str
    status: str
    result: dict | None = None
    error: str = ""
    error_code: str = ""


class ExtractOut(BaseModel):
    results: list[ExtractItemOut]


class OcrModelRead(BaseModel):
    model: str
    adapter: str
    supports_ocr_extraction: bool | None
    verified: bool
