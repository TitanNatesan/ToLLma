"""Live OpenWebUI verification (P0.1): REAL provider, REAL gateway, REAL rows.

Run (from backend/):
  set -a; source ~/.tollms-live-keys.env; set +a
  TOLLMS_TEST_DB=tollms_test_owui VALKEY_DB=12 POSTGRES_HOST=localhost VALKEY_HOST=localhost \
  TOLLMS_LIVE_OWUI=1 .venv/bin/pytest tests/test_live_owui_verify.py -s -q

Gated on TOLLMS_LIVE_OWUI=1 so the default suite never dials the network.
Credentials come ONLY from $OPENWEBUI_BASE_URL / $OPENWEBUI_API_KEY (env);
tests NEVER print them (only latencies, token counts, dims, statuses).
Bulk model: gpt-oss:20b. Total live calls: ~15 (plus one partial stream).
"""

import asyncio
import json
import os
import time
import uuid

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

LIVE = os.environ.get("TOLLMS_LIVE_OWUI") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="live OpenWebUI probe (needs TOLLMS_LIVE_OWUI=1)")

CHAT_MODEL = "gpt-oss:20b"
VISION_MODEL = "ucx0204/glm-4.6V-Flash-Q8:latest"
EMBED_MODEL = "nomic-embed-text:latest"
TINY = "Reply with exactly: PONG"


def _run(coro):
    return asyncio.run(coro)


def _env() -> tuple[str, str]:
    base = os.environ.get("OPENWEBUI_BASE_URL", "").rstrip("/")
    key = os.environ.get("OPENWEBUI_API_KEY", "")
    assert base and key, "OPENWEBUI_BASE_URL / OPENWEBUI_API_KEY must be set"
    return base, key


@pytest.fixture()
def owui_provider(provider_factory):
    base, key = _env()
    return provider_factory(
        "owui-live", ptype="CUSTOM",
        creds={"base_url": base, "api_key": key},
    )


@pytest.fixture()
def owui_model(model_factory, owui_provider):
    return model_factory(
        owui_provider["id"], model_id=CHAT_MODEL, name=CHAT_MODEL,
        endpoint_type="chat_completions", supports_streaming=True,
    )


def _req(pid: str, mid: str, msg: str = TINY, **kw):
    from tollms.api.gateway.schemas import ChatRequest

    return ChatRequest(
        provider_id=uuid.UUID(pid), model_id=uuid.UUID(mid), message=msg, **kw
    )


async def _await_active(generation_id: uuid.UUID) -> None:
    """Await the background driver on THIS loop (same loop that spawned it).

    A task awaited from a different loop (or after asyncio.run closed its
    loop) is cancelled -> 'generation interrupted'. Existing streaming tests
    use this same-loop pattern.
    """
    from tollms.services import generation as generation_engine

    active = generation_engine.manager.get(generation_id)
    if active is not None and active.task is not None:
        await active.task


# --- 1. provider validation + discovery -------------------------------------


def test_live_01_validate_and_discover(client, owui_provider) -> None:
    t0 = time.monotonic()
    r = client.post(f"/api/v1/providers/{owui_provider['id']}/validate")
    ms = (time.monotonic() - t0) * 1000
    assert r.status_code == 200, r.text
    body = r.json()
    print(f"\nvalidate: valid={body['valid']} latency={ms:.0f}ms msg={body['message']!r}")
    assert body["valid"] is True, body

    t0 = time.monotonic()
    d = client.post(f"/api/v1/providers/{owui_provider['id']}/discover")
    ms = (time.monotonic() - t0) * 1000
    assert d.status_code == 200, d.text
    found = [m["model_id"] for m in d.json().get("discovered", [])]
    print(f"discover: total={d.json().get('total')} latency={ms:.0f}ms has_gptoss={CHAT_MODEL in found} has_vision={VISION_MODEL in found}")
    assert CHAT_MODEL in found, found
    assert VISION_MODEL in found, found


# --- 2. chat completion through the real gateway ------------------------------


def test_live_02_chat_completion_persists_usage_cost_attribution(
    db: Session, owui_provider, owui_model
) -> None:
    from tollms.api.gateway import service as gateway_service
    from tollms.models.message import Message
    from tollms.models.request_log import RequestLog
    from tollms.models.message_history import GenerationRun

    t0 = time.monotonic()
    result = _run(gateway_service.run_chat(db, _req(owui_provider["id"], owui_model["id"])))
    ms = (time.monotonic() - t0) * 1000
    db.expire_all()
    print(f"\nchat: latency={ms:.0f}ms prompt={result.prompt_tokens} completion={result.completion_tokens} "
          f"total={result.total_tokens} estimated={result.usage_estimated} cost={result.total_cost} "
          f"text={result.content[:60]!r}")
    assert result.content.strip(), "empty completion"
    assert result.prompt_tokens > 0 and result.completion_tokens > 0
    assert result.total_tokens >= result.prompt_tokens + result.completion_tokens
    assert result.usage_estimated is False  # provider reported real usage

    rows = db.scalars(
        select(Message).where(Message.conversation_id == result.conversation_id)
    ).all()
    assert len(rows) == 2  # user + assistant persisted
    log = db.scalar(select(RequestLog).where(RequestLog.message_id == result.message_id))
    assert log is not None and log.prompt_tokens == result.prompt_tokens
    assert str(log.provider_id) == owui_provider["id"] and str(log.model_id) == owui_model["id"]
    run = db.scalar(select(GenerationRun).where(GenerationRun.message_id == result.message_id))
    assert run is not None and run.status == "completed"


# --- 3. streaming: partial chunks arrive ---------------------------------------


def test_live_03_stream_partial_chunks_before_terminal(db: Session, owui_provider, owui_model) -> None:
    import uuid as _uuid

    from tollms.api.providers import service as providers_service
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel
    from tollms.services.gateway.factory import build_adapter

    provider = db.get(Provider, _uuid.UUID(owui_provider["id"]))
    model = db.get(AIModel, _uuid.UUID(owui_model["id"]))
    adapter = build_adapter(provider, model, providers_service.decrypted_credentials(provider))

    async def _collect():
        from tollms.services.gateway.adapters.base import ChatMessage

        chunks, first_ms, t0 = [], None, time.monotonic()
        async for c in adapter.chat_stream([ChatMessage(role="user", content="Count to 5 slowly.")]):
            if first_ms is None and c.delta:
                first_ms = (time.monotonic() - t0) * 1000
            chunks.append(c)
        return chunks, first_ms, (time.monotonic() - t0) * 1000

    chunks, first_ms, total_ms = _run(_collect())
    texts = [c.delta for c in chunks if c.delta]
    usage_chunks = [c for c in chunks if c.prompt_tokens]
    finish = [c.finish_reason for c in chunks if c.finish_reason]
    print(f"\nstream: chunks={len(chunks)} text_deltas={len(texts)} first_delta_ms={first_ms:.0f} "
          f"total_ms={total_ms:.0f} finish={finish} usage={[(c.prompt_tokens, c.completion_tokens) for c in usage_chunks]}")
    assert len(texts) >= 2, "no partial chunks: streaming never incrementally delivered"
    assert usage_chunks, "terminal usage chunk missing"
    assert "".join(texts).strip(), "streamed text empty"


# --- 4. gateway streaming generation: RUNNING -> COMPLETED + SSE terminal ------


def test_live_04_gateway_stream_generation_lifecycle(db: Session, owui_provider, owui_model) -> None:
    from tollms.api.gateway import service as gateway_service
    from tollms.models.message import Message

    async def _main():
        started = await gateway_service.start_generation(
            db, _req(owui_provider["id"], owui_model["id"])
        )
        await _await_active(started.generation_id)
        return started

    started = _run(_main())
    print(f"\nstart_generation: status={started.status}")
    db.expire_all()
    assistant = db.get(Message, started.message_id)
    print(f"\nrow status={assistant.status if assistant else None} error={getattr(assistant, 'error', None)!r}")
    assert assistant is not None and assistant.status.value == "completed", (
        assistant.status if assistant else None
    )
    assert assistant.content.strip(), "streamed content empty"

    async def _drain():
        return [raw async for raw in gateway_service.stream_events(db, started.generation_id, None)]

    frames = _run(_drain())
    terminal = next(
        (json.loads(f.split("data:", 1)[1]) for f in frames if '"done": true' in f), None
    )
    print(f"sse_frames={len(frames)} terminal_status={terminal and terminal.get('status')} "
          f"terminal_tokens={terminal and terminal.get('usage')} text_len={len(assistant.content)}")
    assert terminal is not None and terminal.get("status") == "completed"
    assert (terminal["usage"]["prompt_tokens"] or 0) > 0


# --- 5. history + regeneration/branching ----------------------------------------


def test_live_05_history_then_regenerate_branches(db: Session, owui_provider, owui_model) -> None:
    from tollms.api.gateway import service as gateway_service
    from tollms.models.message import Message, Role

    first = _run(gateway_service.run_chat(db, _req(owui_provider["id"], owui_model["id"], "Say the word BLUE.")))
    second = _run(gateway_service.run_chat(
        db, _req(owui_provider["id"], owui_model["id"], "What word did I ask for?", conversation_id=first.conversation_id)
    ))
    assert second.conversation_id == first.conversation_id
    rows = db.scalars(
        select(Message).where(Message.conversation_id == first.conversation_id)
    ).all()
    print(f"\nhistory: conv_messages={len(rows)} second_reply={second.content[:60]!r}")
    assert len(rows) == 4  # two user + two assistant turns persisted

    async def _regen():
        started = await gateway_service.start_regeneration(db, second.message_id, user_id=None)
        await _await_active(started.message_id)
        return started

    started = _run(_regen())
    db.expire_all()
    sibs = db.scalars(
        select(Message).where(
            Message.conversation_id == first.conversation_id,
            Message.role == Role.ASSISTANT,
        )
    ).all()
    print(f"regenerate: assistant_siblings={len(sibs)} new_status={db.get(Message, started.message_id).status.value}")
    assert len(sibs) == 3  # original + regenerated sibling (+ earlier turn)
    assert db.get(Message, started.message_id).content.strip()


# --- 6. negative paths (each live, cheapest call) ---------------------------------


def test_live_06_negative_paths(db: Session, client, owui_provider, owui_model, model_factory) -> None:
    import uuid as _uuid

    from tollms.api.gateway import service as gateway_service
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel
    from tollms.services.gateway.factory import build_adapter

    # a. invalid key: validation fails closed, never raises.
    bad = client.post("/api/v1/providers/draft-validate", json={
        "provider_type": "CUSTOM",
        "credentials": {"base_url": _env()[0], "api_key": "sk-live-bad-key-0000"},
    })
    assert bad.status_code == 200, bad.text
    print(f"\nneg invalid-key: valid={bad.json()['valid']} msg={bad.json()['message'][:80]!r}")
    assert bad.json()["valid"] is False

    # b. unsupported model: provider error surfaces; gateway still serves after.
    ghost = model_factory(owui_provider["id"], model_id="no-such-model-xyz", name="Ghost")
    with pytest.raises(Exception) as exc:
        _run(gateway_service.run_chat(db, _req(owui_provider["id"], ghost["id"], "hi")))
    print(f"neg bad-model: {type(exc.value).__name__}: {str(exc.value)[:120]!r}")
    ok = _run(gateway_service.run_chat(db, _req(owui_provider["id"], owui_model["id"], "Say OK.")))
    assert ok.content.strip(), "gateway did not recover after failure"
    print(f"neg recovery: ok_len={len(ok.content)}")

    # c. invalid params: malformed JSON body -> provider 4xx (wire shape the
    # adapter maps to RuntimeError("provider error NNN")). A wrong-typed
    # `messages` is TOLERATED upstream (200 'null'), recorded here as-is.
    base, key = _env()
    r = httpx.post(f"{base}/chat/completions", content=b"this is not json{{{",
                   headers={"Authorization": f"Bearer {key}",
                            "Content-Type": "application/json"}, timeout=60.0)
    print(f"neg bad-params: http={r.status_code} body={r.text[:120]!r}")
    assert r.status_code >= 400
    r2 = httpx.post(f"{base}/chat/completions",
                    json={"model": CHAT_MODEL, "messages": "not-a-list"},
                    headers={"Authorization": f"Bearer {key}"}, timeout=60.0)
    print(f"neg wrong-typed-messages (provider tolerance): http={r2.status_code} body={r2.text[:60]!r}")

    # d. timeout shape: client-side, zero server cost.
    from tollms.services.gateway.adapters.openai import OpenAIChatAdapter

    onesie = OpenAIChatAdapter(
        credentials={"base_url": base, "api_key": key},
        model_id=CHAT_MODEL, timeout=0.0001,
    )
    from tollms.services.gateway.adapters.base import ChatMessage as _CM

    with pytest.raises(RuntimeError) as texc:
        _run(onesie.chat([_CM(role="user", content="hi")]))
    print(f"neg timeout: RuntimeError: {str(texc.value)[:100]!r}")
    assert "streaming failed" in str(texc.value)

    # e. interrupted stream: partial text survives; adapter reusable after.
    provider = db.get(Provider, _uuid.UUID(owui_provider["id"]))
    model = db.get(AIModel, _uuid.UUID(owui_model["id"]))
    from tollms.services.gateway.adapters.base import ChatMessage

    from tollms.api.providers import service as _psvc

    adapter = build_adapter(provider, model, _psvc.decrypted_credentials(provider))

    async def _interrupt():
        agen = adapter.chat_stream([ChatMessage(role="user", content="Count to 50 slowly.")])
        partial: list[str] = []
        try:
            async for c in agen:
                if c.delta:
                    partial.append(c.delta)
                    if len(partial) >= 2:
                        break
        finally:
            await agen.aclose()
        return "".join(partial)

    partial = _run(_interrupt())
    print(f"neg interrupted: partial_len={len(partial)} partial={partial[:60]!r}")
    assert partial, "no partial text before interrupt"


# --- 7. vision model text probe + image endpoint existence -------------------------


def test_live_07_vision_probe_and_image_endpoint(db: Session, owui_provider, model_factory) -> None:
    from tollms.api.gateway import service as gateway_service

    vmodel = model_factory(
        owui_provider["id"], model_id=VISION_MODEL, name=VISION_MODEL,
        endpoint_type="chat_completions", supports_vision=True, supports_streaming=True,
    )
    t0 = time.monotonic()
    result = _run(gateway_service.run_chat(
        db, _req(owui_provider["id"], vmodel["id"], "Reply with exactly: SEEN")))
    ms = (time.monotonic() - t0) * 1000
    print(f"\nvision: latency={ms:.0f}ms prompt={result.prompt_tokens} completion={result.completion_tokens} "
          f"text={result.content[:80]!r}")
    assert result.content.strip(), "vision model text probe empty"

    base, key = _env()
    r = httpx.post(f"{base}/images/generations", json={},
                   headers={"Authorization": f"Bearer {key}"}, timeout=30.0)
    print(f"images-endpoint: http={r.status_code} body={r.text[:150]!r} (404/405=no route; 400/422=route exists)")
    assert r.status_code in (400, 401, 403, 404, 405, 422)


# --- 8. embeddings probe -------------------------------------------------------------


def test_live_08_embeddings_probe(db: Session, owui_provider, model_factory) -> None:
    import uuid as _uuid

    from tollms.api.providers import service as providers_service
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel
    from tollms.services.gateway.factory import build_adapter

    emodel = model_factory(
        owui_provider["id"], model_id=EMBED_MODEL, name=EMBED_MODEL,
        endpoint_type="embeddings", supports_embeddings=True,
    )
    provider = db.get(Provider, _uuid.UUID(owui_provider["id"]))
    model = db.get(AIModel, _uuid.UUID(emodel["id"]))
    adapter = build_adapter(provider, model, providers_service.decrypted_credentials(provider))
    t0 = time.monotonic()
    vecs = _run(adapter.embed(["hello world"]))
    ms = (time.monotonic() - t0) * 1000
    print(f"\nembeddings: latency={ms:.0f}ms vectors={len(vecs)} dims={len(vecs[0]) if vecs else 0}")
    assert len(vecs) == 1 and len(vecs[0]) > 0
