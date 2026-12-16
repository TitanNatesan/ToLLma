"""Runtime contract-test seams: fakes only, no DB, no network.

The app under test is built with injectable ``credential_provider``,
``adapter_factory`` and ``probe_fn`` — production defaults (canonical
factory / canonical draft_validate) are covered by the adapter suites, not
here. These tests prove the runtime wire layer validates against
``docs/migration/contracts/*.schema.json``.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from tollms.services.adapters.base import (
    BaseProviderAdapter,
    ChatResult,
    DiscoveredModel,
    StreamChunk,
)

from apps.runtime_app.credentials import ResolvedCredentials
from apps.runtime_app.main import create_app

TEST_TOKEN = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"  # test-only 32-byte hex, never a secret
PROVIDER_ID = "11111111-2222-4333-8444-555555555555"


@pytest.fixture()
def _token(monkeypatch):
    """Boot-gate token: the runtime lifespan fail-closes when PROVIDER_RUNTIME_BASE_URL is set
    without INTERNAL_SERVICE_TOKEN (config.py:234), and get_settings is
    lru_cached — so set the test-only token AND bust the cache, then clear
    again on teardown so no token leaks into later settings reads."""
    from tollms.core.config import get_settings

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    get_settings.cache_clear()
    try:
        yield TEST_TOKEN
    finally:
        get_settings.cache_clear()


@pytest.fixture()
def auth_headers(_token):
    # Phase 4/5: runtime app routes also require the exact X-Service-Name
    # identity header (gateway/platform-workspace allowlist), bound to any
    # service JWT subject.
    return {"Authorization": f"Bearer {_token}", "X-Service-Name": "gateway"}


def future_ref(ref="provider:" + PROVIDER_ID) -> dict:
    return {
        "ref": ref,
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    }


def invoke_body(**overrides) -> dict:
    body = {
        "endpoint": "chat_completions",
        "model_identifier": "openai/mock-model",
        "messages": [{"role": "user", "content": "Say hi"}],
        "stream": False,
        "request_id": uuid.uuid4().hex,
        "deadline_ms": 60000,
        "credential_ref": future_ref(),
        "service_identity": "gateway/0.1.0",
    }
    body.update(overrides)
    return body


class FakeCredentialProvider:
    """Resolves any ref without touching the DB or decrypt path."""

    def __init__(self, provider_type="OPENAI", provider_id=PROVIDER_ID) -> None:
        self.provider_type = provider_type
        self.provider_id = provider_id
        self.calls: list[dict] = []

    async def resolve(self, ref, *, request_id, purpose):
        self.calls.append({"ref": ref.ref, "request_id": request_id, "purpose": purpose})
        return ResolvedCredentials(
            credentials={"api_key": "fake"},
            provider_type=self.provider_type,
            provider_id=self.provider_id,
        )


CANNED_CHUNKS = [
    StreamChunk(delta="Hello"),
    StreamChunk(delta=" world", prompt_tokens=5, completion_tokens=7,
                total_tokens=12, cache_read_tokens=0, cache_write_tokens=0,
                reasoning_tokens=0, finish_reason="stop"),
]


class FakeAdapter(BaseProviderAdapter):
    """Canned provider. Non-streaming reuses the REAL base.chat accumulation."""

    endpoint = "chat_completions"
    chunks: list[StreamChunk] = list(CANNED_CHUNKS)
    fail_after: int | None = None

    async def chat_stream(self, messages, tools=None, tool_choice=None):
        self.seen_messages = list(messages)
        self.seen_tools = tools
        self.seen_tool_choice = tool_choice
        if getattr(self, "raise_error", None) is not None:
            raise self.raise_error
        for index, chunk in enumerate(self.chunks):
            if self.fail_after is not None and index >= self.fail_after:
                raise RuntimeError("provider boom")
            yield chunk

    async def validate_credentials(self):
        return True, "credentials valid", 1.0

    async def discover_models(self):
        from tollms.services.adapters.base import DiscoveredModel as DM

        return [DM(model_id="mock-model", name="Mock")]

    async def embed(self, inputs):
        self.seen_embed_inputs = list(inputs)
        return [[0.1, 0.2, 0.3] for _ in inputs]

    # Phase 2 canonical media endpoints (recorded for contract assertions).
    async def generate_image(self, prompt, image_bytes=None, **options):
        self.seen_image = {"prompt": prompt, "image_bytes": image_bytes, "options": options}
        self.last_media_usage = {"input_tokens": 60, "output_tokens": 4160}
        return b"\x89PNG-fake-image"

    async def transcribe(self, audio, filename, mime_type):
        self.seen_transcribe = {"audio": audio, "filename": filename, "mime_type": mime_type}
        return "fake transcript"

    async def speak(self, text, **options):
        self.seen_speak = {"text": text, "options": options}
        return b"fake-speech-bytes"

    async def generate_video(self, prompt, **options):
        self.seen_video = {"prompt": prompt, "options": options}
        return b"fake-video-bytes"


def make_adapter_factory(seen: list, **adapter_kw):
    def factory(provider_type_value, endpoint, model_identifier, credentials, transport=None):
        adapter = FakeAdapter(credentials=credentials or {}, model_id=model_identifier)
        for key, value in adapter_kw.items():
            setattr(adapter, key, value)
        seen.append({
            "provider_type": provider_type_value, "endpoint": endpoint,
            "model_identifier": model_identifier, "adapter": adapter,
        })
        return adapter

    return factory


async def fake_probe_ok(provider_type, credentials):
    return True, "credentials valid", 1.5, [
        DiscoveredModel(model_id="mock-model", name="Mock",
                        endpoint_type="chat_completions",
                        primary_endpoint="chat_completions",
                        supported_endpoints=["chat_completions"]),
    ]


@pytest.fixture()
def runtime_client(auth_headers):
    seen: list[dict] = []
    app = create_app(
        credential_provider=FakeCredentialProvider(),
        adapter_factory=make_adapter_factory(seen),
        probe_fn=fake_probe_ok,
    )
    app.state.seen = seen
    with TestClient(app) as client:
        yield client


def sse_events(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.strip().split("\n\n"):
        event, data = "message", None
        for line in block.strip().splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:])
        if data is not None:
            out.append((event, data))
    return out


def canned_result() -> ChatResult:
    return ChatResult(text="Hello world", prompt_tokens=5, completion_tokens=7,
                      total_tokens=12, finish_reason="stop")
