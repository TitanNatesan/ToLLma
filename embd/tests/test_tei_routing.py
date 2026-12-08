"""TEI text-routing contracts on STTextRuntime (hermetic).

Fake TEI client + fake sentence-transformers model: no network, no weights,
no torch import. Covers the TEI routing in runtime.py and the 429 mapping in
tei.py.
"""

import asyncio
import logging

import pytest

from embd.core.exceptions import ErrorCode
from embd.engine.catalog import MINILM
from embd.engine.config import EmbdConfig
from embd.engine.manager import ModelManager
from embd.engine.runtime import STTextRuntime
from embd.engine.types import (
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingModelUnavailableError,
)

ST_VEC = [3.0, 4.0]  # L2-normalizes to [0.6, 0.8]


class _FakeSTModel:
    """Minimal sentence-transformers surface: only plain ``encode``."""

    def __init__(self, vecs=None):
        self.vecs = vecs or [ST_VEC]
        self.calls: list[tuple[str, ...]] = []

    def encode(self, texts, **kwargs):
        self.calls.append(tuple(texts))
        return [list(self.vecs[i % len(self.vecs)]) for i in range(len(texts))]


class _FakeTei:
    """TEI client surface: health() + embed(); records every call."""

    def __init__(self, *, healthy=True, vecs=None, error=None):
        self.healthy = healthy
        self.vecs = vecs or [ST_VEC]
        self.error = error
        self.health_calls = 0
        self.embed_calls: list[tuple[str, ...]] = []

    async def health(self):
        self.health_calls += 1
        return self.healthy

    async def embed(self, texts):
        self.embed_calls.append(tuple(texts))
        if self.error is not None:
            raise self.error
        return [list(self.vecs[i % len(self.vecs)]) for i in range(len(texts))]


def _runtime(tei=None, tei_mode="auto", st_vecs=None, **kw):
    """STTextRuntime with a fake model preloaded (load() never runs)."""
    rt = STTextRuntime("fake/snapshot", tei=tei, tei_mode=tei_mode, **kw)
    rt._model = _FakeSTModel(st_vecs)
    return rt


# --- routing ----------------------------------------------------------------

def test_text_request_routes_to_tei():
    tei = _FakeTei()
    rt = _runtime(tei=tei)

    async def _run():
        return await rt.embed(["hello"]), await rt.embed(["hello"], kind="query")

    doc, query = asyncio.run(_run())
    assert tei.embed_calls == [("hello",), ("hello",)]
    assert tei.health_calls == 1  # probe once per process, then cached
    assert rt._model.calls == []  # ST never touched
    assert doc[0] == pytest.approx([0.6, 0.8])
    assert query[0] == pytest.approx([0.6, 0.8])


def test_kind_accepted_and_ignored_by_tei():
    # TEI has no query/document mode: same payload, same vector source.
    tei = _FakeTei()
    rt = _runtime(tei=tei)

    async def _run():
        q = await rt.embed(["hello"], kind="query")
        d = await rt.embed(["hello"], kind="document")
        return q, d

    q, d = asyncio.run(_run())
    assert q == d
    assert tei.embed_calls == [("hello",), ("hello",)]

    # kind only selects the operator prefix, exactly like the ST path.
    prefixed = _FakeTei()
    rt2 = _runtime(tei=prefixed, query_prefix="q: ", doc_prefix="d: ")

    async def _run2():
        await rt2.embed(["hello"], kind="query")
        await rt2.embed(["hello"], kind="document")

    asyncio.run(_run2())
    assert prefixed.embed_calls == [("q: hello",), ("d: hello",)]


def test_empty_string_input_stays_on_st():
    tei = _FakeTei()
    rt = _runtime(tei=tei)

    vecs = asyncio.run(rt.embed(["", "hello"]))
    assert tei.health_calls == 0 and tei.embed_calls == []  # never TEI
    assert rt._model.calls == [("", "hello")]
    assert vecs[0] == pytest.approx([0.6, 0.8])


# --- dimension guard (shared across both paths) ------------------------------

def test_tei_dimension_mismatch_raises():
    tei = _FakeTei()
    rt = _runtime(tei=tei)

    async def _run():
        await rt.embed(["hello"])  # pins dims=2
        tei.vecs = [[1.0, 2.0, 3.0]]  # served width changed mid-process
        await rt.embed(["hello"])

    with pytest.raises(EmbeddingDimensionError, match="TEI dimension mismatch"):
        asyncio.run(_run())
    assert rt._model.calls == []  # never silently falls back to ST


def test_st_dimension_mismatch_shares_guard():
    tei = _FakeTei()
    rt = _runtime(tei=tei)

    async def _run():
        await rt.embed(["hello"])  # TEI pins dims=2
        rt._model.vecs = [[1.0, 2.0, 3.0]]
        await rt.embed([""])  # empty stays ST; 3 != 2 must hard-fail

    with pytest.raises(EmbeddingDimensionError,
                       match="text model dimension mismatch"):
        asyncio.run(_run())


# --- fallback policy --------------------------------------------------------

def test_tei_unavailable_is_sticky_fallback():
    tei = _FakeTei(error=EmbeddingModelUnavailableError("tei down"))
    rt = _runtime(tei=tei)

    async def _run():
        first = await rt.embed(["hello"])
        second = await rt.embed(["hello"])
        return first, second

    first, second = asyncio.run(_run())
    assert rt._tei_auto is False  # disabled for the process
    assert tei.embed_calls == [("hello",)]  # second call never retried TEI
    assert len(rt._model.calls) == 2
    assert first[0] == pytest.approx([0.6, 0.8]) and second == first


def test_request_rejection_keeps_tei_enabled():
    tei = _FakeTei(error=EmbeddingError("invalid batch"))
    rt = _runtime(tei=tei)

    async def _run():
        with pytest.raises(EmbeddingError):
            await rt.embed(["hello"])
        assert rt._tei_auto is True  # request rejection is not unavailability
        with pytest.raises(EmbeddingError):
            await rt.embed(["hello"])

    asyncio.run(_run())
    assert tei.embed_calls == [("hello",), ("hello",)]  # TEI retried
    assert rt._model.calls == []  # no ST fallback


# --- tei.py HTTP mapping -----------------------------------------------------

def test_tei_429_maps_to_rate_limited(monkeypatch):
    import httpx

    from embd.engine.tei import TeiClient

    request = httpx.Request("POST", "http://tei:80/v1/embeddings")
    response = httpx.Response(429, request=request, text="rate limited")

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json=None):
            return response

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    with pytest.raises(EmbeddingError) as ei:
        asyncio.run(TeiClient("http://tei:80").embed(["hello"]))
    assert ei.value.code == ErrorCode.RATE_LIMITED
    assert ei.value.status_code == 429


# --- manager: explicit tei mode on a non-compatible model --------------------

def test_tei_mode_non_compatible_model_warns_and_uses_st(tmp_path, caplog):
    cfg = EmbdConfig(model_id=MINILM.model_id, revision=MINILM.revision,
                     cache_dir=str(tmp_path), auto_download=False,
                     auto_load=False, text_backend="tei")
    manager = ModelManager(cfg)
    with caplog.at_level(logging.WARNING, logger="embd.engine.manager"):
        kind, rt = manager._build_runtime(MINILM.model_id, cfg.revision,
                                     str(tmp_path))
    assert kind == "st-text"
    assert rt._tei is None  # no TEI route for a non-compatible model
    assert rt._tei_mode == "tei"
    assert "no TEI route" in caplog.text
    rt._model = _FakeSTModel()  # skip load(): no torch, no weights
    vecs = asyncio.run(rt.embed(["hello"]))
    assert rt._model.calls == [("hello",)]
    assert vecs[0] == pytest.approx([0.6, 0.8])
