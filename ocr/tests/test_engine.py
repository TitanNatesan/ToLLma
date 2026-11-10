"""Phase 3 (3.8–3.10): OCR extraction — schema, routing, partial failure, API."""

import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from ocr.api.app import create_ocr_app
from ocr.engine.adapters import (
    DocumentExtractor,
    ExtractorHealth,
    ExtractorMetadata,
    QwenVLOCRExtractor,
    validate_ocr_capability,
)
from ocr.engine.service import (
    ExtractInput,
    ExtractionService,
    route_input,
    text_sufficiency,
)
from ocr.engine.types import (
    ExtractionNotCapableError,
    ExtractionPageLimitError,
    ExtractionResult,
    ExtractionProvenance,
    OCRPage,
)

GOOD_NATIVE = ("Project ToLLma extracts document text for retrieval. " * 20).strip()


def _canned(doc_id="d1", method="ocr") -> ExtractionResult:
    page = OCRPage(page_no=1, text="Hello world", confidence=0.9)
    return ExtractionResult(
        text="Hello world", pages=[page], reading_order=[1], headings=[],
        paragraphs=[], tables=[], confidence=0.9, metadata={"doc_id": doc_id},
        provenance=ExtractionProvenance(method=method, model="m",  # type: ignore[arg-type]
                                        adapter="fake", page_count=1))


class _FakeExtractor(DocumentExtractor):
    metadata = ExtractorMetadata(name="fake")

    def __init__(self, fail_on: set[str] | None = None):
        self.fail_on = fail_on or set()
        self.calls = 0

    async def extract(self, images, *, model, mime_type="image/png"):
        self.calls += 1
        if model in self.fail_on:
            raise RuntimeError("provider down")
        return _canned()

    async def health(self):
        return ExtractorHealth(ok=True, latency_ms=1.0)


def _svc(**kw):
    kw.setdefault("supports_ocr_extraction", True)
    return ExtractionService(_FakeExtractor(), model="m", **kw)


# --- 3.10 native-text vs OCR routing decision ---

def test_text_sufficiency_and_routing():
    assert text_sufficiency("").sufficient is False
    assert text_sufficiency("short").sufficient is False
    assert text_sufficiency("123 " * 100).sufficient is False  # low alpha ratio
    assert text_sufficiency(GOOD_NATIVE).sufficient is True
    method, check = route_input(GOOD_NATIVE)
    assert method == "native-text" and check.sufficient is True
    method, _ = route_input("tiny")
    assert method == "ocr"


# --- service: native path, capability gate, limits, batch, idempotency ---

def test_native_text_path_skips_ocr():
    import asyncio
    svc = _svc()
    (item,) = asyncio.run(svc.extract_documents(
        [ExtractInput(doc_id="d1", native_text=GOOD_NATIVE)]))
    assert item.status == "ok" and item.result is not None
    assert item.result.provenance.method == "native-text"
    assert item.result.text == GOOD_NATIVE.strip()
    assert svc._extractor.calls == 0


def test_force_ocr_bypasses_native_route():
    import asyncio
    svc = _svc()
    (item,) = asyncio.run(svc.extract_documents(
        [ExtractInput(doc_id="d1", native_text=GOOD_NATIVE, images=[b"img"],
                      force_ocr=True)]))
    assert item.result.provenance.method == "ocr"


def test_unconfirmed_capability_fails_closed():
    import asyncio
    svc = ExtractionService(_FakeExtractor(), model="m",
                            supports_ocr_extraction=None)
    (item,) = asyncio.run(svc.extract_documents(
        [ExtractInput(doc_id="d1", images=[b"img"])]))
    assert item.status == "failed" and item.error_code == "MODEL_NOT_CAPABLE"


def test_page_limit_is_per_item_failure():
    import asyncio
    svc = ExtractionService(_FakeExtractor(), model="m",
                            supports_ocr_extraction=True, max_pages=2)
    (item,) = asyncio.run(svc.extract_documents(
        [ExtractInput(doc_id="d1", images=[b"a", b"b", b"c"])]))
    assert item.status == "failed" and "max 2" in item.error


def test_batch_limit_rejected():
    import asyncio
    svc = _svc(max_batch=2)
    docs = [ExtractInput(doc_id=f"d{i}", native_text=GOOD_NATIVE) for i in range(3)]
    with pytest.raises(ExtractionPageLimitError):
        asyncio.run(svc.extract_documents(docs))


def test_partial_failure_one_bad_doc_does_not_fail_batch():
    import asyncio
    extractor = _FakeExtractor()

    async def flaky(images, *, model, mime_type="image/png"):
        extractor.calls += 1
        if len(images) == 0 and extractor.calls == 2:
            raise RuntimeError("provider down")
        return _canned()

    extractor.extract = flaky  # type: ignore[method-assign]
    svc = ExtractionService(extractor, model="m", supports_ocr_extraction=True)
    items = asyncio.run(svc.extract_documents([
        ExtractInput(doc_id="good", images=[b"img"]),
        ExtractInput(doc_id="bad", images=[], native_text="tiny"),
    ]))
    assert [i.status for i in items] == ["ok", "failed"]
    assert items[1].error_code  # failed item carries code, batch stays 200-level


def test_idempotent_replay_same_key_and_hash():
    import asyncio
    svc = _svc()
    doc = ExtractInput(doc_id="d1", native_text=GOOD_NATIVE)
    first = asyncio.run(svc.extract_documents([doc], idempotency_key="k1"))
    second = asyncio.run(svc.extract_documents([doc], idempotency_key="k1"))
    assert first[0].status == second[0].status == "ok"
    assert svc._extractor.calls == 0  # native path; OCR path counted below
    ocr_doc = ExtractInput(doc_id="d2", images=[b"img"])
    asyncio.run(svc.extract_documents([ocr_doc], idempotency_key="k2"))
    asyncio.run(svc.extract_documents([ocr_doc], idempotency_key="k2"))
    assert svc._extractor.calls == 1


def test_validate_ocr_capability_gate():
    validate_ocr_capability(True, "m")
    with pytest.raises(ExtractionNotCapableError):
        validate_ocr_capability(None, "m")
    with pytest.raises(ExtractionNotCapableError):
        validate_ocr_capability(False, "m")


# --- 3.9 Qwen-VL-OCR adapter (mock transport) ---

def _vision_handler(request: httpx.Request) -> httpx.Response:
    import json
    payload = {
        "text": "Hi",
        "blocks": [{"kind": "paragraph", "text": "Hi",
                    "bbox": [0, 0, 1, 0.1], "confidence": 0.9, "level": 0}],
        "tables": [{"rows": [["a", "b"]], "bbox": None,
                    "confidence": 0.8, "caption": ""}],
        "confidence": 0.9,
    }
    return httpx.Response(200, json={"choices": [
        {"message": {"content": json.dumps(payload)}}]})


def test_qwen_adapter_parses_normalized_schema():
    import asyncio
    adapter = QwenVLOCRExtractor(base_url="http://mock", model="qwen-vl-ocr",
                                 transport=httpx.MockTransport(_vision_handler))
    result = asyncio.run(adapter.extract([b"fake-png"], model="qwen-vl-ocr"))
    assert result.text == "Hi" and result.reading_order == [1]
    assert result.provenance.model == "qwen-vl-ocr"
    assert result.provenance.method == "ocr"
    assert result.paragraphs[0].bbox is not None
    assert result.tables[0].rows == [["a", "b"]]
    d = result.to_dict()  # normalized wire shape
    assert {"text", "pages", "reading_order", "headings", "paragraphs",
            "tables", "confidence", "metadata", "method", "model"} <= set(d)


def test_qwen_adapter_model_mismatch_never_substitutes():
    import asyncio
    adapter = QwenVLOCRExtractor(base_url="http://mock", model="qwen-vl-ocr",
                                 transport=httpx.MockTransport(_vision_handler))
    with pytest.raises(Exception):
        asyncio.run(adapter.extract([b"x"], model="other-model"))


def test_qwen_adapter_unparseable_output():
    def bad(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [
            {"message": {"content": "not json"}}]})

    import asyncio
    adapter = QwenVLOCRExtractor(base_url="http://mock", model="qwen-vl-ocr",
                                 transport=httpx.MockTransport(bad))
    with pytest.raises(Exception):
        asyncio.run(adapter.extract([b"x"], model="qwen-vl-ocr"))


def test_qwen_adapter_health_never_raises():
    import asyncio
    adapter = QwenVLOCRExtractor(base_url="http://mock", model="m",
                                 transport=httpx.MockTransport(
                                     lambda r: httpx.Response(500, text="down")))
    health = asyncio.run(adapter.health())
    assert health.ok is False


# --- internal API: own auth, models, health, readiness ---

def _app(**kw):
    kw.setdefault("token", "ocr-secret")
    config = {"base_url": "http://mock", "model": "qwen-vl-ocr",
              "adapter": "fake", "supports_ocr_extraction": kw.pop("capable", True),
              "verified": False}

    from ocr.api.app import create_ocr_app as _create
    app = _create(config=config, token=kw["token"])
    app.state.engine._extractor = _FakeExtractor()
    return app


def _auth(token="ocr-secret"):
    return {"Authorization": f"Bearer {token}"}


def test_ocr_internal_auth_denial():
    client = TestClient(_app())
    assert client.post("/v1/extract", json={"documents": []}).status_code == 401
    assert client.get("/v1/models").status_code == 401


def test_ocr_health_open_models_gated():
    client = TestClient(_app())
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/v1/models", headers=_auth()).status_code == 200


def test_ocr_readiness_reflects_capability_confirmation():
    # Unauthenticated probes see the verdict only — never the model identity,
    # and never 200-ok when not ready.
    assert TestClient(_app(capable=True)).get("/ready").json() == {"ready": True}
    r = TestClient(_app(capable=None)).get("/ready")
    assert r.status_code == 503
    assert r.json() == {"ready": False}
    assert TestClient(_app(capable=True)).get(
        "/ready", headers=_auth()).status_code == 200
    r = TestClient(_app(capable=None)).get("/ready", headers=_auth())
    assert r.status_code == 503  # UNVERIFIED → not ready


def test_ocr_extract_native_and_partial_failure():
    client = TestClient(_app())
    img = base64.b64encode(b"fake-image").decode()
    r = client.post("/v1/extract", headers=_auth(), json={"documents": [
        {"doc_id": "native", "native_text": GOOD_NATIVE},
        {"doc_id": "ocr", "images_b64": [img]},
        {"doc_id": "broken", "images_b64": ["!!!not-base64!!!"]},
    ]})
    assert r.status_code == 200, r.text
    by_id = {i["doc_id"]: i for i in r.json()["results"]}
    assert by_id["native"]["status"] == "ok"
    assert by_id["native"]["result"]["method"] == "native-text"
    assert by_id["ocr"]["status"] == "ok"
    assert by_id["broken"]["status"] == "failed"  # corrupt b64 → per-item failure


def test_ocr_batch_limit_rejected():
    client = TestClient(_app())
    docs = [{"doc_id": f"d{i}", "native_text": GOOD_NATIVE} for i in range(11)]
    assert client.post("/v1/extract", json={"documents": docs},
                       headers=_auth()).status_code == 422


def test_ocr_doc_page_cap_rejected():
    client = TestClient(_app())
    docs = [{"doc_id": "d0", "images_b64": ["aGk="] * 51}]
    assert client.post("/v1/extract", json={"documents": docs},
                       headers=_auth()).status_code == 422


def test_ocr_batch_bytes_rejected_pre_decode(monkeypatch):
    import ocr.api.service as ocr_service

    monkeypatch.setattr(ocr_service, "MAX_EXTRACT_B64_CHARS", 10)
    app = _app()
    client = TestClient(app)
    docs = [{"doc_id": "d0", "images_b64": ["a" * 11]}]
    r = client.post("/v1/extract", json={"documents": docs}, headers=_auth())
    assert r.status_code == 422, r.text
    assert app.state.engine._extractor.calls == 0  # rejected pre-decode


@pytest.mark.skip(reason="BLOCKED: no live OCR model access in this environment "
                         "— real-inference test NOT_RUN, never fabricated.")
def test_live_ocr_inference_blocked():
    raise AssertionError("must stay skipped without model access")


def test_idem_store_bounded_lru_with_ttl():
    """Replay cache: LRU-capped at 1000 entries, 24h TTL expiry."""
    import asyncio
    import time as _time

    from ocr.engine import service as engine_service

    svc = _svc()
    doc = ExtractInput(doc_id="d1", native_text=GOOD_NATIVE)
    asyncio.run(svc.extract_documents([doc], idempotency_key="k1"))
    assert len(svc._idem_store) == 1
    # TTL expiry: stale entries never replay.
    key = next(iter(svc._idem_store))
    stored_at, item = svc._idem_store[key]
    svc._idem_store[key] = (stored_at - engine_service.IDEM_CACHE_TTL_S - 1,
                            item)
    assert svc._idem_get(key) is None
    assert key not in svc._idem_store
    # LRU cap: oldest evicted past the max.
    for i in range(engine_service.IDEM_CACHE_MAX + 5):
        svc._idem_put(f"k{i}", item)
    assert len(svc._idem_store) == engine_service.IDEM_CACHE_MAX
    assert "k0" not in svc._idem_store
    assert svc._idem_get(f"k{engine_service.IDEM_CACHE_MAX + 4}") is item


@pytest.mark.parametrize("body", [
    {"choices": None},
    {"choices": [None]},
    {"choices": [{"message": None}]},
])
def test_qwen_adapter_null_payload_is_unparseable_not_unavailable(monkeypatch, body):
    """Live 2026-11-09: garbage/non-image bytes -> gateway 200 with null
    payload slots -> raw ``TypeError: 'NoneType' object is not
    subscriptable`` escaped as MODEL_UNAVAILABLE. Null shapes are malformed
    provider output: fail closed as PROVIDER_ERROR ("unparseable output"),
    retried once like other malformed output."""
    import asyncio

    from ocr.engine import adapters as _a

    monkeypatch.setattr(_a, "_RETRY_DELAY_S", 0)
    calls = []

    def h(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json=body)

    adapter = QwenVLOCRExtractor(base_url="http://mock", model="m",
                                 transport=httpx.MockTransport(h))
    svc = ExtractionService(adapter, model="m", supports_ocr_extraction=True)
    (item,) = asyncio.run(svc.extract_documents(
        [ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "failed"
    assert item.error_code.endswith("PROVIDER_ERROR"), item.error_code
    assert "unparseable output" in item.error, item.error
    assert len(calls) == 2, "exactly one retry, then fail closed"


def test_error_code_is_bare_value_never_enum_repr():
    """str-enum codes must serialize as ``.value`` (``VALIDATION_ERROR``),
    never ``str(code)`` (``ErrorCode.VALIDATION_ERROR``)."""
    import asyncio

    from ocr.core.exceptions import ErrorCode
    from ocr.engine.types import ExtractionPageLimitError

    async def boom(images, *, model, mime_type="image/png"):
        raise ExtractionPageLimitError("too many pages")

    extractor = _FakeExtractor()
    extractor.extract = boom  # type: ignore[method-assign]
    svc = ExtractionService(extractor, model="m", supports_ocr_extraction=True)
    (item,) = asyncio.run(svc.extract_documents(
        [ExtractInput(doc_id="d", images=[b"i"])]))
    assert item.status == "failed"
    assert item.error_code == ErrorCode.VALIDATION_ERROR.value == "VALIDATION_ERROR"
    assert "ErrorCode." not in item.error_code
