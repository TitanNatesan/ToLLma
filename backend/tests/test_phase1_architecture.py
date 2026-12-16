"""Phase 1 architecture regressions (tests only).

Pins the landed source changes:
- ``apps/gateway_app`` deleted; platform-workspace owns the stale sweep.
- Removed internal routes (GET provider-entry/pricing-snapshot/model-entry/
  key-context, POST summarize) are not mounted (404 on the platform app).
- ``Settings`` rejects non-"internal" embedding/ocr providers at boot.
- ``transport.base_url`` alias precedence mirrors Settings AliasChoices:
  first *present* env alias wins (even empty), else the Settings field.

Hermetic: monkeypatch env only + ``_env_file=".nonexistent"`` for Settings
(follows tests/test_config_url_alias.py); the route test uses the suite
``client`` fixture (platform app on the isolated TEST DB). No DB writes
beyond the fixture's own lifecycle, no external calls.
"""

import importlib.util
import pathlib
from types import SimpleNamespace

import pytest

from tollms.core.config import ConfigurationError, Settings
from tollms.services.clients import transport

_APPS = pathlib.Path(__file__).resolve().parent.parent / "apps"


def _settings_kwargs(**overrides) -> dict:
    kw = {
        "secret_key": "phase1-test-secret",
        "jwt_secret": "phase1-test-jwt-secret",
        "postgres_db": "phase1_db",
        "postgres_user": "phase1_user",
        "postgres_password": "phase1_password",
        "postgres_host": "localhost",
        "postgres_port": 5432,
        "_env_file": ".nonexistent",
    }
    kw.update(overrides)
    return kw


def test_gateway_app_absent() -> None:
    assert not (_APPS / "gateway_app").exists()
    assert importlib.util.find_spec("apps.gateway_app") is None


def test_platform_owns_sweep_startup_before_cache_clear_and_shutdown() -> None:
    src = (_APPS / "platform_app" / "main.py").read_text()
    # Startup: sweep call precedes the cache clear in lifespan source.
    sweep_at = src.index("_sweep_stale_generations(")
    clear_at = src.index("clear_all_cached_state")
    assert sweep_at < clear_at
    # Shutdown path routes through the same helper after stopping drivers.
    shutdown = src[src.index("async def _shutdown_generations"):]
    assert "stop_generation_tasks" in shutdown
    assert "_sweep_stale_generations" in shutdown


def test_removed_internal_routes_404_on_platform(client) -> None:
    # Fully removed paths 404; paths whose POST form survives (key-context,
    # model-entry) answer 405 to GET — the GET form is not mounted either way.
    removed = [
        ("GET", "/internal/v1/provider-entry", 404),
        ("GET", "/internal/v1/pricing-snapshot", 404),
        ("GET", "/internal/v1/model-entry", 405),
        ("GET", "/internal/v1/key-context", 405),
        ("POST", "/internal/v1/summarize", 404),
    ]
    for method, path, expected in removed:
        r = client.request(method, path, json={} if method == "POST" else None)
        assert r.status_code == expected, (method, path, r.status_code, r.text)


@pytest.mark.parametrize(
    "field,value",
    [("embedding_provider", "openai"), ("embedding_provider", ""),
     ("ocr_provider", "thirdparty"), ("ocr_provider", "stub")],
)
def test_settings_rejects_unsupported_providers(field, value) -> None:
    # Settings wraps pydantic ValidationError into ConfigurationError.
    with pytest.raises(ConfigurationError):
        Settings(**_settings_kwargs(**{field: value}))


def test_settings_internal_providers_accepted() -> None:
    s = Settings(**_settings_kwargs(embedding_provider="internal", ocr_provider="internal"))
    assert s.embedding_provider == "internal"
    assert s.ocr_provider == "internal"
    # Whitespace around the one supported value is normalized by the validator.
    s2 = Settings(**_settings_kwargs(embedding_provider=" internal "))
    assert s2.embedding_provider == "internal"


_ALIAS_ENV = (
    "PROVIDER_RUNTIME_BASE_URL", "PLATFORM_BASE_URL",
    "WORKSPACE_BASE_URL", "PLATFORM_WORKSPACE_BASE_URL",
)


def _clear_alias_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ALIAS_ENV:
        monkeypatch.delenv(name, raising=False)


def test_transport_canonical_alias_wins_over_shared(monkeypatch) -> None:
    _clear_alias_env(monkeypatch)
    monkeypatch.setenv("PLATFORM_BASE_URL", "http://platform:8000")
    monkeypatch.setenv("PLATFORM_WORKSPACE_BASE_URL", "http://shared:8000")
    monkeypatch.setenv("WORKSPACE_BASE_URL", "http://workspace:8000")
    assert transport.base_url("platform") == "http://platform:8000"
    assert transport.base_url("workspace") == "http://workspace:8000"


def test_transport_shared_alias_used_when_canonical_absent(monkeypatch) -> None:
    _clear_alias_env(monkeypatch)
    monkeypatch.setenv("PLATFORM_WORKSPACE_BASE_URL", "http://shared:8000")
    assert transport.base_url("platform") == "http://shared:8000"
    assert transport.base_url("workspace") == "http://shared:8000"


def test_transport_present_empty_canonical_wins_over_shared(monkeypatch) -> None:
    """First *present* env alias wins even when empty (-> same-process None),
    matching Settings AliasChoices semantics; .env/settings is not consulted."""
    _clear_alias_env(monkeypatch)
    monkeypatch.setenv("PLATFORM_BASE_URL", "")
    monkeypatch.setenv("PLATFORM_WORKSPACE_BASE_URL", "http://shared:8000")
    assert transport.base_url("platform") is None


def test_transport_falls_back_to_settings_field(monkeypatch) -> None:
    _clear_alias_env(monkeypatch)
    fake = SimpleNamespace(
        platform_base_url="http://settings-platform:8000",
        workspace_base_url="",
        provider_runtime_base_url="http://settings-runtime:8102",
    )
    monkeypatch.setattr("tollms.core.config.get_settings", lambda: fake)
    assert transport.base_url("platform") == "http://settings-platform:8000"
    assert transport.base_url("provider_runtime") == "http://settings-runtime:8102"
    assert transport.base_url("workspace") is None
    # Any present env alias overrides the Settings field.
    monkeypatch.setenv("PLATFORM_WORKSPACE_BASE_URL", "http://env-shared:8000")
    assert transport.base_url("platform") == "http://env-shared:8000"
