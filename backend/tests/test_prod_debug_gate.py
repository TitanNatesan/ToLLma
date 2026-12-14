"""L1 prod-debug boot gate: ensure_prod_debug_off fail-closed behavior.

Enforced contract (backend/src/tollms/core/config.py:463-492; shapes
verified by read, not the graph):
- ``ENVIRONMENT.strip().lower().startswith("prod")`` selects prod; every
  other environment (local/dev/staging/test/...) boots unchanged.
- Prod + ``debug=True`` -> ``ConfigurationError`` naming DEBUG (refuses
  rather than silently forcing ``debug=False``).
- Prod + ``debug=False`` -> returns None (boots).
- Non-prod + ``debug=True/False`` -> returns None (dev unaffected).
- ``get_settings`` enforces the gate (lru_cached Settings construction
  refuses prod+debug even if the explicit lifespan call is missed).

Settings-level only (direct ``ensure_prod_debug_off`` calls with
constructed objects + one ``get_settings`` env path) — no lifespan boot,
no container restarts, no DB. Test-only values via constructor kwargs +
``monkeypatch`` — never real secrets.
"""

import pytest

from tollms.core.config import (
    ConfigurationError,
    Settings,
    ensure_prod_debug_off,
    get_settings,
)


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "secret_key": "proddbg-test-secret",
        "jwt_secret": "proddbg-test-jwt-secret",
        "postgres_db": "proddbg_db",
        "postgres_user": "proddbg_user",
        "postgres_password": "proddbg_password",
        "postgres_host": "localhost",
        "postgres_port": 5432,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "environment", ["prod", "production", "PROD", "prod-eu"]
)
def test_prod_debug_true_raises(environment: str) -> None:
    """Prod-like env (startswith prod) + debug on: refuses, naming DEBUG."""
    settings = _settings(environment=environment, debug=True)
    with pytest.raises(ConfigurationError, match="DEBUG"):
        ensure_prod_debug_off(settings)


@pytest.mark.parametrize("environment", ["prod", "production", "PROD"])
def test_prod_debug_false_boots(environment: str) -> None:
    """Prod + debug off: boots (None)."""
    settings = _settings(environment=environment, debug=False)
    assert ensure_prod_debug_off(settings) is None


@pytest.mark.parametrize("environment", ["local", "dev", "staging", "test"])
def test_nonprod_debug_true_boots(environment: str) -> None:
    """Non-prod + debug on: boots unchanged (None) — dev unaffected."""
    settings = _settings(environment=environment, debug=True)
    assert ensure_prod_debug_off(settings) is None


@pytest.mark.parametrize("environment", ["local", "dev", "staging", "test"])
def test_nonprod_debug_false_boots(environment: str) -> None:
    """Non-prod + debug off: boots (None)."""
    settings = _settings(environment=environment, debug=False)
    assert ensure_prod_debug_off(settings) is None


def test_get_settings_enforces_prod_debug(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prod env through get_settings with DEBUG true: refuses (fail-closed)."""
    get_settings.cache_clear()
    try:
        monkeypatch.setenv("ENVIRONMENT", "prod")
        monkeypatch.setenv("DEBUG", "true")
        with pytest.raises(ConfigurationError, match="DEBUG"):
            get_settings()
    finally:
        get_settings.cache_clear()


def test_get_settings_nonprod_debug_true_boots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local env through get_settings with DEBUG true: boots (dev usable)."""
    get_settings.cache_clear()
    try:
        monkeypatch.setenv("ENVIRONMENT", "local")
        monkeypatch.setenv("DEBUG", "true")
        assert get_settings().debug is True
    finally:
        get_settings.cache_clear()
