"""S4 model-entry tail fallback: hint-prefixed labels resolve the bare tail.

Live-proven gap: the edge ``resolve_model`` splits hint/tail while S4
``POST /internal/v1/model-entry`` exact-matched the full label, so
``custom/stub-mini`` 503d on Rust (S4 miss -> no provider -> fail-closed)
while Python 200d via its own resolution.

Contract pinned here:
* exact full-label rows keep priority over the tail fallback;
* a total miss stays denied (same status as before the fix).
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from apps.platform_app.main import app as platform_app
from tollms.core.deps import get_db


TEST_TOKEN = "tail-fallback-pytest-token"


@pytest.fixture()
def pclient(db, monkeypatch: pytest.MonkeyPatch):
    # Test-only service token (same pattern as
    # tests/s1_verify_contracts/conftest.py:35); the no/wrong/unset-token
    # 401/503 polarity lives in tests/test_internal_auth_gates.py.
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)

    def _override():
        yield db

    platform_app.dependency_overrides[get_db] = _override
    with TestClient(platform_app) as c:
        yield c
    platform_app.dependency_overrides.clear()


def _post(pclient: TestClient, label: str, provider_type: str | None = "CUSTOM"):
    payload = {"model": label}
    if provider_type is not None:
        payload["provider_type"] = provider_type
    return pclient.post(
        "/internal/v1/model-entry",
        json=payload,
        headers={
            "X-Request-ID": f"tail-fb-{uuid.uuid4().hex[:8]}",
            "Authorization": f"Bearer {TEST_TOKEN}",
            "X-Service-Name": "gateway",
        },
    )


def test_exact_hit(pclient, user_factory, provider_factory, model_factory) -> None:
    user_factory()
    provider = provider_factory(name="TailExactP")
    model_factory(provider["id"], model_id="stub-mini",
                  input_price="2.5", output_price="10")
    r = _post(pclient, "stub-mini")
    assert r.status_code == 200, r.text
    assert r.json()["model_id"] == "stub-mini"


def test_tail_fallback_hit(pclient, user_factory, provider_factory, model_factory) -> None:
    user_factory()
    provider = provider_factory(name="TailFbP")
    model_factory(provider["id"], model_id="stub-mini",
                  input_price="2.5", output_price="10")
    r = _post(pclient, "custom/stub-mini")
    assert r.status_code == 200, r.text
    assert r.json()["model_id"] == "stub-mini"


def test_both_miss_stays_denied(pclient, user_factory, provider_factory, model_factory) -> None:
    user_factory()
    provider = provider_factory(name="TailMissP")
    model_factory(provider["id"], model_id="stub-mini",
                  input_price="2.5", output_price="10")
    r = _post(pclient, "custom/no-such-model-xyz")
    # Unknown-label denial is preserved (ValidationError -> 422); only the
    # deny itself is pinned so the fallback can never mask a real miss.
    assert r.status_code == 422, r.text


def test_explicit_full_row_wins_over_tail(pclient, user_factory, provider_factory, model_factory) -> None:
    user_factory()
    bare_provider = provider_factory(name="TailBareP")
    model_factory(bare_provider["id"], model_id="stub-mini",
                  input_price="2.5", output_price="10")
    full_provider = provider_factory(name="TailFullP")
    model_factory(full_provider["id"], model_id="custom/stub-mini",
                  input_price="99", output_price="100")
    r = _post(pclient, "custom/stub-mini")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model_id"] == "custom/stub-mini"
    assert body["input_price"].startswith("99")
