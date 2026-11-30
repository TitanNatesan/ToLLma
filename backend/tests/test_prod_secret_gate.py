"""M2 prod-secret boot gate: ensure_prod_secrets fail-closed behavior.

Enforced contract (backend/src/tollms/core/config.py:357-407; shapes
verified by read, not the graph):
- ``ENVIRONMENT.strip().lower().startswith("prod")`` selects prod; every
  other environment (local/dev/staging/test/...) boots unchanged.
- Prod + blank ``jwt_secret`` -> ``ConfigurationError`` naming JWT_SECRET.
- Prod + blank/placeholder ``secret_key`` -> ``ConfigurationError`` naming
  SECRET_KEY (placeholder = blank or substring marker: changeme /
  change-me / change-in-prod / placeholder).
- Prod + strong values for both -> returns None (boots).
- Non-prod + empty/placeholder values -> returns None (boots).
- ``get_settings`` is ``lru_cache``d: identical object until cache_clear.

Settings-level only (direct ``ensure_prod_secrets`` calls with constructed
objects) — no lifespan boot, no container restarts, no DB. Test-only
secrets via constructor kwargs — never real secrets.
"""

import pytest

from tollms.core.config import (
    ConfigurationError,
    Settings,
    ensure_prod_secrets,
    get_settings,
)

# Strong test-only secrets: contain none of the placeholder markers.
STRONG_JWT = "9f8e7d6c5b4a3928173645a6b7c8d9e0f1a2b3c4"
STRONG_SECRET = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4"
# Repo dev-default placeholder (backend .env.example spelling).
PLACEHOLDER_SECRET = "local-dev-secret-key-change-in-prod-32chars!!"


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "secret_key": STRONG_SECRET,
        "jwt_secret": STRONG_JWT,
        "postgres_db": "prodgate_db",
        "postgres_user": "prodgate_user",
        "postgres_password": "prodgate_password",
        "postgres_host": "localhost",
        "postgres_port": 5432,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize("blank", ["", "   "])
def test_prod_blank_jwt_raises(blank: str) -> None:
    """Prod + blank JWT_SECRET: refuses, naming JWT_SECRET."""
    settings = _settings(environment="prod", jwt_secret=blank)
    with pytest.raises(ConfigurationError, match="JWT_SECRET"):
        ensure_prod_secrets(settings)


@pytest.mark.parametrize("environment", ["prod", "production", "PROD", "prod-eu"])
def test_prod_placeholder_secret_key_raises(environment: str) -> None:
    """Prod-like env (startswith prod) + placeholder SECRET_KEY: refuses,
    naming SECRET_KEY without echoing the value."""
    settings = _settings(environment=environment, secret_key=PLACEHOLDER_SECRET)
    with pytest.raises(ConfigurationError, match="SECRET_KEY") as excinfo:
        ensure_prod_secrets(settings)
    assert PLACEHOLDER_SECRET not in str(excinfo.value)


def test_prod_placeholder_jwt_raises() -> None:
    """Prod + placeholder JWT_SECRET: refuses, naming JWT_SECRET."""
    settings = _settings(environment="prod", jwt_secret="changeme-12345")
    with pytest.raises(ConfigurationError, match="JWT_SECRET"):
        ensure_prod_secrets(settings)


@pytest.mark.parametrize("environment", ["prod", "production", "PROD"])
def test_prod_strong_values_boot(environment: str) -> None:
    """Prod + strong values for both secrets: boots (None)."""
    settings = _settings(environment=environment)
    assert ensure_prod_secrets(settings) is None


@pytest.mark.parametrize("environment", ["local", "dev", "staging", "test"])
@pytest.mark.parametrize(
    "secrets",
    [
        {"jwt_secret": "", "secret_key": ""},
        {"jwt_secret": "changeme-12345", "secret_key": PLACEHOLDER_SECRET},
    ],
)
def test_nonprod_empty_or_placeholder_boots(
    environment: str, secrets: dict[str, str]
) -> None:
    """Non-prod + empty/placeholder secrets: boots unchanged (None)."""
    settings = _settings(environment=environment, **secrets)
    assert ensure_prod_secrets(settings) is None


def test_get_settings_lru_cached_until_clear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """get_settings is lru_cached: same object across calls, env swap
    visible only after cache_clear."""
    get_settings.cache_clear()
    try:
        monkeypatch.setenv("ENVIRONMENT", "local")
        assert get_settings() is get_settings()
        assert get_settings().environment == "local"
        monkeypatch.setenv("ENVIRONMENT", "staging")
        assert get_settings().environment == "local"  # stale until clear
        get_settings.cache_clear()
        assert get_settings().environment == "staging"
    finally:
        get_settings.cache_clear()
