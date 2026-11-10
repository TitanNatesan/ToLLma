"""OCR HTTP client: fail-closed error mapping (hermetic, MockTransport only).

Mirrors the EmbdClient contract: 401/404/status mapping, wire-shape check,
timeout normalisation, truncated server-side logging. No DB, no network.
"""

import asyncio

import httpx
import pytest

from tollms.core.exceptions import (
    ModelNotFoundError,
    ModelUnavailableError,
    ProviderError,
    ProviderTimeoutError,
)
from tollms.services.ocr.client import OcrClient

OK_BODY = {"results": [{"doc_id": "d1", "status": "ok",
                        "result": {"text": "hi"}, "error": "",
                        "error_code": ""}]}


def _client(handler) -> OcrClient:
    return OcrClient(base_url="http://ocr-test:8003", token="t",
                     transport=httpx.MockTransport(handler))


def test_extract_happy_path_returns_body() -> None:
    c = _client(lambda req: httpx.Response(200, json=OK_BODY))
    assert asyncio.run(c.extract([{"doc_id": "d1"}])) == OK_BODY


def test_extract_401_maps_unavailable() -> None:
    c = _client(lambda req: httpx.Response(401, text="nope"))
    with pytest.raises(ModelUnavailableError):
        asyncio.run(c.extract([{"doc_id": "d1"}]))


def test_extract_404_maps_not_found() -> None:
    c = _client(lambda req: httpx.Response(404, text="no route"))
    with pytest.raises(ModelNotFoundError):
        asyncio.run(c.extract([{"doc_id": "d1"}]))


def test_extract_500_maps_provider_error() -> None:
    # Mirrors EmbdClient: generic >=400 (non-401/404) normalises to the
    # retryable provider error; upstream bodies never reach callers.
    c = _client(lambda req: httpx.Response(500, text="boom" * 200))
    with pytest.raises(ProviderError):
        asyncio.run(c.extract([{"doc_id": "d1"}]))


def test_extract_malformed_shape_maps_unavailable() -> None:
    c = _client(lambda req: httpx.Response(200, json={"ok": True}))
    with pytest.raises(ModelUnavailableError):
        asyncio.run(c.extract([{"doc_id": "d1"}]))


def test_extract_non_json_maps_unavailable() -> None:
    c = _client(lambda req: httpx.Response(200, content=b"not json"))
    with pytest.raises(ModelUnavailableError):
        asyncio.run(c.extract([{"doc_id": "d1"}]))


def test_extract_timeout_normalised() -> None:
    def _slow(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("connect timed out")

    c = _client(_slow)
    with pytest.raises(ProviderTimeoutError):
        asyncio.run(c.extract([{"doc_id": "d1"}]))


def test_get_401_and_500_map_unavailable() -> None:
    c = _client(lambda req: httpx.Response(401, text="nope"))
    with pytest.raises(ModelUnavailableError):
        asyncio.run(c.models())
    c = _client(lambda req: httpx.Response(503, text="down"))
    with pytest.raises(ProviderError):
        asyncio.run(c.ready())
