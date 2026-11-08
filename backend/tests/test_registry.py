"""Model registry + conversation tests: CRUD, search/filter, rename, usage totals."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session


def test_model_crud_search_filter(client: TestClient, provider_factory, model_factory) -> None:
    p = provider_factory("P1")
    m1 = model_factory(p["id"], model_id="gpt-x", name="GPT X", supports_vision=True)
    model_factory(p["id"], model_id="emb-y", name="Emb Y", supports_vision=False)

    assert len(client.get("/api/v1/models").json()) == 2
    assert len(client.get("/api/v1/models", params={"provider_id": p["id"]}).json()) == 2
    assert client.get("/api/v1/models", params={"search": "gpt"}).json()[0]["id"] == m1["id"]
    assert client.get("/api/v1/models", params={"capability": "supports_vision"}).json()[0]["id"] == m1["id"]

    updated = client.patch(f"/api/v1/models/{m1['id']}", json={"description": "d", "input_price": "1"}).json()
    assert updated["description"] == "d"

    assert client.delete(f"/api/v1/models/{m1['id']}").status_code == 204
    assert len(client.get("/api/v1/models").json()) == 1


def test_conversation_lifecycle_and_usage(client: TestClient, provider_factory, model_factory) -> None:
    p = provider_factory("P")
    m = model_factory(p["id"])
    conv = client.post(
        "/api/v1/conversations", json={"title": "Hello", "provider_id": p["id"], "model_id": m["id"]}
    ).json()
    cid = conv["id"]

    assert client.get("/api/v1/conversations", params={"search": "hell"}).json()[0]["id"] == cid

    renamed = client.patch(f"/api/v1/conversations/{cid}", json={"title": "Renamed"}).json()
    assert renamed["title"] == "Renamed"

    assert client.get(f"/api/v1/conversations/{cid}/messages").json() == []
    usage = client.get(f"/api/v1/conversations/{cid}/usage").json()
    assert usage == {
        "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
        "cache_read_tokens": 0, "cache_write_tokens": 0, "reasoning_tokens": 0,
        "input_cost": "0", "output_cost": "0", "total_cost": "0",
        "cache_read_cost": "0", "cache_write_cost": "0", "reasoning_cost": "0",
        "cache_savings": "0",
        "by_model": [], "by_provider": [],
    }

    assert client.delete(f"/api/v1/conversations/{cid}").status_code == 204
    assert client.get("/api/v1/conversations").json() == []


def test_model_distinct_capability_flags_filter_and_defaults(
    client: TestClient, provider_factory, model_factory
) -> None:
    """V2 §1.5: new AIModel flags default False, persist, and filter."""
    p = provider_factory("PCap")
    ocr = model_factory(p["id"], model_id="ocr-1", name="OCR One", supports_ocr_extraction=True)
    emb = model_factory(
        p["id"], model_id="emb-1", name="Emb One",
        supports_text_embeddings=True, supports_embeddings=True,
    )
    plain = model_factory(p["id"], model_id="plain-1", name="Plain One")

    # Defaults: omitted flags read back False (never inferred True).
    assert plain["supports_ocr_extraction"] is False
    assert plain["supports_text_embeddings"] is False
    assert plain["supports_multimodal_embeddings"] is False
    assert plain["supports_reranking"] is False
    assert ocr["supports_ocr_extraction"] is True
    assert emb["supports_text_embeddings"] is True and emb["supports_embeddings"] is True

    assert [m["id"] for m in client.get("/api/v1/models", params={"capability": "supports_ocr_extraction"}).json()] == [ocr["id"]]
    assert [m["id"] for m in client.get("/api/v1/models", params={"capability": "supports_text_embeddings"}).json()] == [emb["id"]]
    assert client.get("/api/v1/models", params={"capability": "supports_multimodal_embeddings"}).json() == []
    assert client.get("/api/v1/models", params={"capability": "supports_reranking"}).json() == []

    # Existing flags keep working; repo-only flags still 422 on this endpoint.
    assert client.get("/api/v1/models", params={"capability": "supports_text"}).json() != []
    assert client.get("/api/v1/models", params={"capability": "nope"}).status_code == 422
    assert client.get("/api/v1/models", params={"capability": "supports_vision_input"}).status_code == 422

    # PATCH toggles a new flag.
    updated = client.patch(f"/api/v1/models/{plain['id']}", json={"supports_reranking": True}).json()
    assert updated["supports_reranking"] is True
    assert [m["id"] for m in client.get("/api/v1/models", params={"capability": "supports_reranking"}).json()] == [plain["id"]]


def test_suggest_payload_derives_distinct_flags_from_explicit_signals(db: Session) -> None:
    """suggest_payload sets new flags only from explicit upstream statements."""
    from tollms.api.repository import service
    from tollms.services.model_repository import lookup

    def _entry(model_id: str, **overrides):
        info = {"id": model_id, "name": model_id}
        info.update(overrides)
        return info

    payload = {
        "cohere": {
            "id": "cohere",
            "name": "Cohere",
            "models": {
                "rerank-v3": _entry("rerank-v3", type="reranking"),
                "embed-text": _entry("embed-text", type="embedding"),
                "embed-text-explicit": _entry(
                    "embed-text-explicit", type="embedding",
                    modalities={"input": ["text"], "output": ["text"]},
                ),
                "embed-multi": _entry(
                    "embed-multi", type="embedding", modalities={"input": ["text", "image"], "output": ["text"]}
                ),
                "ocr-doc": _entry("ocr-doc", modalities={"input": ["text", "pdf"], "output": ["text"]}),
                "chat-plain": _entry("chat-plain"),
            },
        },
    }
    run = service.run_sync(db, modelsdev_data=payload)
    assert run.status == "done" and run.errors_count == 0

    by_key = {m.model_key: m for m in service.list_entries(db, active_only=False)[0]}
    assert lookup.suggest_payload(by_key["cohere/rerank-v3"])["supports_reranking"] is True
    text_flags = lookup.suggest_payload(by_key["cohere/embed-text"])
    # No upstream modalities: explicit-only (matches the backfill
    # migration) — embedding/OCR flags stay False. The explicit `type`
    # statement still sets the legacy aggregate flag.
    assert text_flags["supports_text_embeddings"] is False
    assert text_flags["supports_multimodal_embeddings"] is False
    assert text_flags["supports_embeddings"] is True
    explicit_flags = lookup.suggest_payload(by_key["cohere/embed-text-explicit"])
    assert explicit_flags["supports_text_embeddings"] is True
    assert explicit_flags["supports_multimodal_embeddings"] is False
    assert explicit_flags["supports_embeddings"] is True
    multi_flags = lookup.suggest_payload(by_key["cohere/embed-multi"])
    assert multi_flags["supports_multimodal_embeddings"] is True
    assert multi_flags["supports_text_embeddings"] is False
    ocr_flags = lookup.suggest_payload(by_key["cohere/ocr-doc"])
    assert ocr_flags["supports_ocr_extraction"] is True
    assert ocr_flags["supports_text_embeddings"] is False
    plain_flags = lookup.suggest_payload(by_key["cohere/chat-plain"])
    assert plain_flags["supports_ocr_extraction"] is False
    assert plain_flags["supports_text_embeddings"] is False
    assert plain_flags["supports_multimodal_embeddings"] is False
    assert plain_flags["supports_reranking"] is False
