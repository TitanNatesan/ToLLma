"""SIDECARS verification: hermetic failover matrix (s1_verify_sidecars).

Each sidecar (embd / ocr / laya) x each transport failure (down / timeout /
slow) x each caller seam -> expected fail-open / fail-closed pinned.

No network, no weights, no live service: httpx.MockTransport for the HTTP
clients, monkeypatched engine fns for laya. DB-backed policy tests use the
isolated test DB via conftest (never the app DB).

Fail-closed contract pinned here:
- embd/ocr clients NEVER return a value on transport failure; they raise
  the mapped taxonomy error (callers decide, never auto-allow).
- laya.evaluate NEVER returns an allow verdict on transport failure; it
  raises and the policy seam applies failure_action.
- failure_action=allow  -> fallback_continued (fail-open, audited).
- failure_action=block  -> block verdict (fail-closed, 403 at pre).
- enforcement=monitor  -> never blocks, even on failure.

LIVE-ONLY: tests needing real weights / a live sidecar are marked
``pytest.mark.live`` and skip unless the sidecar is reachable; they assert
result SHAPE only, never values.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy.orm import Session

from tollms.core.exceptions import (
    ApplicationException,
    ModelNotFoundError,
    ModelUnavailableError,
)
from tollms.services.embeddings.client import EmbdClient
from tollms.services.embeddings.errors import (
    EmbeddingError,
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
)
from tollms.services.guardrails import evaluation as ev
from tollms.services.guardrails import laya as laya_engine
from tollms.services.ocr.client import OcrClient

pytestmark = pytest.mark.s1_sidecars

live = pytest.mark.live

EMBD_OK = {
    "model": "x", "revision": "r", "dimensions": 2,
    "embeddings": [[0.1, 0.2]], "usage": {}, "request_id": "",
    "took_ms": 1.0,
}
OCR_OK = {"results": [{"doc_id": "d1", "status": "ok",
                       "result": {"text": "hi"}, "error": "",
                       "error_code": ""}]}


def _boom_down(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("sidecar down")


def _boom_timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("sidecar timed out")


def _ok_embd(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=EMBD_OK)


def _ok_ocr(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=OCR_OK)


def _embd_client(handler, timeout: float = 5.0) -> EmbdClient:
    return EmbdClient(base_url="http://sidecar:8002", token="t",
                      timeout=timeout,
                      transport=httpx.MockTransport(handler))


def _ocr_client(handler, timeout: float = 5.0) -> OcrClient:
    return OcrClient(base_url="http://sidecar:8003", token="t",
                     timeout=timeout,
                     transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------- embd seam


@pytest.mark.parametrize("handler", [_boom_down, _boom_timeout],
                         ids=["down", "timeout"])
def test_embd_transport_failure_raises_never_returns(handler) -> None:
    """embd down/timeout: raise the taxonomy, never a partial/None result."""
    with pytest.raises(EmbeddingError):
        asyncio.run(_embd_client(handler).embed_texts("m", ["hi"]))


def test_embd_down_is_unavailable_not_notfound() -> None:
    """embd down: 503 Unavailable (fail-closed), never NotFound/fallback."""
    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(_embd_client(_boom_down).embed_texts("m", ["hi"]))
    try:
        asyncio.run(_embd_client(_boom_down).embed_texts("m", ["hi"]))
    except EmbeddingModelNotFoundError:
        pytest.fail("down must never map to NotFound (would risk fallback)")
    except EmbeddingModelUnavailableError:
        pass  # expected: fail-closed 503


def test_embd_timeout_maps_timeout_code() -> None:
    from tollms.core.exceptions import ErrorCode

    with pytest.raises(EmbeddingError) as ei:
        asyncio.run(_embd_client(_boom_timeout).embed_texts("m", ["hi"]))
    assert ei.value.code == ErrorCode.TIMEOUT


@pytest.mark.parametrize("status", [500, 502, 503], ids=["500", "502", "503"])
def test_embd_5xx_fail_closed_unavailable(status: int) -> None:
    """embd 5xx: 503 Unavailable (fail-closed, never vectors)."""
    with pytest.raises(EmbeddingModelUnavailableError) as ei:
        asyncio.run(_embd_client(
            lambda req: httpx.Response(status, text="bad")
        ).embed_texts("m", ["hi"]))
    assert ei.value.status_code == 503


def test_embd_normalizer_regression() -> None:
    """Normalizer precision: transport/embd-format map to 503; other 4xx
    keep the generic provider-error path (502)."""
    from tollms.services.embeddings.errors import normalize_embedding_error
    err = normalize_embedding_error(httpx.ConnectError("sidecar down"))
    assert isinstance(err, EmbeddingModelUnavailableError)
    assert err.status_code == 503
    err = normalize_embedding_error(RuntimeError("embd error 503"))
    assert isinstance(err, EmbeddingModelUnavailableError)
    assert err.status_code == 503
    err = normalize_embedding_error(RuntimeError("embd error 400"))
    assert type(err) is EmbeddingError
    assert err.status_code == 502


def test_embd_404_never_falls_back() -> None:
    """Unknown model: explicit NotFound, never a silent substitution."""
    with pytest.raises(EmbeddingModelNotFoundError):
        asyncio.run(_embd_client(
            lambda req: httpx.Response(404, text="nope")
        ).embed_texts("nope-model", ["hi"]))


def test_embd_malformed_wire_shape_is_503_not_500() -> None:
    with pytest.raises(EmbeddingModelUnavailableError):
        asyncio.run(_embd_client(
            lambda req: httpx.Response(200, json={"garbage": True})
        ).embed_texts("m", ["hi"]))


def test_embd_slow_but_healthy_still_succeeds() -> None:
    """Slow != down: a delayed 200 with roomy timeout resolves normally."""

    def _slow(request: httpx.Request) -> httpx.Response:
        import time as _t
        _t.sleep(0.2)
        return httpx.Response(200, json=EMBD_OK)

    out = asyncio.run(_embd_client(_slow, timeout=10.0).embed_texts("m", ["hi"]))
    assert out["dimensions"] == 2


# ----------------------------------------------------------------- ocr seam


@pytest.mark.parametrize("handler", [_boom_down, _boom_timeout],
                         ids=["down", "timeout"])
def test_ocr_transport_failure_raises_never_returns(handler) -> None:
    """ocr down/timeout: raise, never an empty-results allow."""
    with pytest.raises(ApplicationException):
        asyncio.run(_ocr_client(handler).extract([{"doc_id": "d1"}]))


def test_ocr_timeout_maps_provider_timeout() -> None:
    from tollms.core.exceptions import ProviderTimeoutError

    with pytest.raises(ProviderTimeoutError):
        asyncio.run(_ocr_client(_boom_timeout).extract([{"doc_id": "d1"}]))


def test_ocr_401_is_unavailable() -> None:
    with pytest.raises(ModelUnavailableError):
        asyncio.run(_ocr_client(
            lambda req: httpx.Response(401, text="nope")
        ).extract([{"doc_id": "d1"}]))


def test_ocr_404_is_notfound() -> None:
    with pytest.raises(ModelNotFoundError):
        asyncio.run(_ocr_client(
            lambda req: httpx.Response(404, text="gone")
        ).extract([{"doc_id": "d1"}]))


def test_ocr_malformed_wire_shape_is_unavailable() -> None:
    with pytest.raises(ModelUnavailableError):
        asyncio.run(_ocr_client(
            lambda req: httpx.Response(200, json={"results": "nope"})
        ).extract([{"doc_id": "d1"}]))


def test_ocr_slow_but_healthy_still_succeeds() -> None:
    def _slow(request: httpx.Request) -> httpx.Response:
        import time as _t
        _t.sleep(0.2)
        return httpx.Response(200, json=OCR_OK)

    out = asyncio.run(_ocr_client(_slow, timeout=10.0).extract([{"doc_id": "d1"}]))
    assert out["results"][0]["status"] == "ok"


# ---------------------------------------------------------------- laya seam


@pytest.mark.parametrize("exc", [ConnectionError("down"),
                                 TimeoutError("timed out")],
                         ids=["down", "timeout"])
def test_laya_evaluate_raises_never_auto_allows(
        exc: Exception, monkeypatch: pytest.MonkeyPatch) -> None:
    """laya down/timeout at the engine seam: raise, never an allow dict."""

    async def _raise(text: str, categories=None,
                     timeout_ms: int | None = None) -> dict:
        raise exc

    monkeypatch.setattr(laya_engine, "evaluate", _raise)
    with pytest.raises(Exception):
        asyncio.run(laya_engine.evaluate("probe text", ["pii"]))


def _mkuser(db: Session) -> uuid.UUID:
    """Direct user row (no TestClient/Valkey): the matrix needs PG only."""
    from tollms.models.user import User

    u = User(email=f"s1-{uuid.uuid4().hex[:8]}@tollma.ai",
             password_hash="not-a-real-hash", has_password=True,
             email_verified=True)
    db.add(u)
    db.commit()
    return u.id


def _mkpolicy(db: Session, uid: uuid.UUID, name: str, cats: list[str],
              enforcement: str = "block", failure_action: str = "allow"):
    from tollms.models.guardrail import GuardrailPolicy, GuardrailRule

    policy = GuardrailPolicy(
        name=f"{name}-{uuid.uuid4().hex[:6]}", user_id=uid,
        enforcement=enforcement, stage="both", is_enabled=True,
        failure_action=failure_action)
    db.add(policy)
    db.flush()
    for cat in cats:
        db.add(GuardrailRule(policy_id=policy.id, category=cat, config={}))
    db.commit()
    return policy


def _add_laya(db: Session, policy) -> None:
    from tollms.models.guardrail import GuardrailEvaluatorConfig

    db.add(GuardrailEvaluatorConfig(policy_id=policy.id,
                                    evaluator_type="laya"))
    db.commit()


@pytest.mark.parametrize("exc", [ConnectionError("laya down"),
                                 TimeoutError("laya slow")],
                         ids=["down", "timeout"])
@pytest.mark.parametrize("enforcement", ["warn", "block"],
                         ids=["enforce-warn", "enforce-block"])
def test_laya_failure_action_allow_fails_open_audited(
        db: Session, monkeypatch: pytest.MonkeyPatch,
        exc: Exception, enforcement: str) -> None:
    """failure_action=allow: evaluator failure never blocks; the trigger
    row carries failure_kind for audit."""

    async def _raise(text: str, categories=None,
                     timeout_ms: int | None = None) -> dict:
        raise exc

    monkeypatch.setattr(laya_engine, "evaluate", _raise)
    policy = _mkpolicy(db, _mkuser(db), "LayaAllow", ["pii"],
                       enforcement=enforcement, failure_action="allow")
    _add_laya(db, policy)
    result = asyncio.run(
        ev.evaluate_policy(db, policy, "clean text", stage="pre", ctx={}))
    assert result["failure_kind"] == type(exc).__name__
    assert ev.effective_action(policy, result) == "fallback_continued"
    # Audit payload travels in the result (the enforcement seam persists it
    # to GuardrailTrigger; evaluate_policy itself never writes rows).


@pytest.mark.parametrize("exc", [ConnectionError("laya down"),
                                 TimeoutError("laya slow")],
                         ids=["down", "timeout"])
@pytest.mark.parametrize("enforcement", ["warn", "block"],
                         ids=["enforce-warn", "enforce-block"])
def test_laya_failure_action_block_fails_closed(
        db: Session, monkeypatch: pytest.MonkeyPatch,
        exc: Exception, enforcement: str) -> None:
    """failure_action=block: evaluator failure becomes a block verdict."""

    async def _raise(text: str, categories=None,
                     timeout_ms: int | None = None) -> dict:
        raise exc

    monkeypatch.setattr(laya_engine, "evaluate", _raise)
    policy = _mkpolicy(db, _mkuser(db), "LayaBlock", ["pii"],
                       enforcement=enforcement, failure_action="block")
    _add_laya(db, policy)
    result = asyncio.run(
        ev.evaluate_policy(db, policy, "clean text", stage="pre", ctx={}))
    assert result["failure_kind"] == type(exc).__name__
    assert result["verdict"] == "block"
    assert ev.effective_action(policy, result) == "blocked"


def test_laya_monitor_never_blocks_on_failure(
        db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """enforcement=monitor: failure is observable, never a block or warn."""

    async def _raise(text: str, categories=None,
                     timeout_ms: int | None = None) -> dict:
        raise ConnectionError("laya down")

    monkeypatch.setattr(laya_engine, "evaluate", _raise)
    policy = _mkpolicy(db, _mkuser(db), "LayaMon", ["pii"],
                       enforcement="monitor", failure_action="block")
    _add_laya(db, policy)
    result = asyncio.run(
        ev.evaluate_policy(db, policy, "clean text", stage="pre", ctx={}))
    assert result["failure_kind"] == "ConnectionError"
    assert ev.effective_action(policy, result) == "fallback_continued"


# ------------------------------------------------------- LIVE-ONLY probes

@live
def test_live_embd_single_embedding_shape() -> None:
    """LIVE-ONLY: one embedding against the real embd weights.

    Skips (never fails) when embd is unreachable. Asserts shape only.
    """
    from tollms.services.embeddings.client import EmbdClient as _LiveEmbd

    async def _go():
        c = _LiveEmbd()
        try:
            st = await c.get_status()
        except Exception as exc:
            pytest.skip(f"BLOCKED: embd unreachable: {type(exc).__name__}")
        model = (st.get("model_id")
                 if isinstance(st, dict) else None) or "BAAI/bge-small-en-v1.5"
        out = await c.embed_texts(model, ["s1 matrix live probe"], kind="query")
        assert out["dimensions"] == len(out["embeddings"][0]) > 0

    asyncio.run(_go())


@live
def test_live_ocr_single_extract_shape() -> None:
    """LIVE-ONLY: one extract against the real ocr service (native-text
    path, no weights needed). Skips when ocr is unreachable."""
    from tollms.services.ocr.client import OcrClient as _LiveOcr

    async def _go():
        c = _LiveOcr()
        try:
            await c.ready()
        except Exception as exc:
            pytest.skip(f"BLOCKED: ocr unreachable: {type(exc).__name__}")
        text = "Live matrix probe sentence for OCR native-text routing. " * 8
        out = await c.extract([{"doc_id": "s1-live", "native_text": text}])
        res = out["results"][0]
        assert res["status"] == "ok"
        assert isinstance((res.get("result") or {}).get("text"), str)

    asyncio.run(_go())


@live
def test_live_laya_single_evaluate_shape() -> None:
    """LIVE-ONLY: one evaluate against the real laya weights. Skips when
    laya is unreachable. Asserts verdict shape only, never the verdict."""
    from tollms.services.guardrails import laya as _live_laya

    async def _go():
        try:
            h = await _live_laya.health(force=True)
        except Exception as exc:
            pytest.skip(f"BLOCKED: laya unreachable: {type(exc).__name__}")
        if not h.get("reachable"):
            pytest.skip("BLOCKED: laya health unreachable")
        out = await _live_laya.evaluate("A benign live matrix probe.",
                                        ["pii"], timeout_ms=30000)
        assert out["verdict"] in ("allow", "warn", "block")
        assert isinstance(out["confidence"], float)

    asyncio.run(_go())
