"""ENV-05 boot-gate matrix: ensure_internal_service_token fail-closed behavior.

Enforced contract (backend/src/tollms/core/config.py:137-139,212-246;
graphify index stale — shape verified by read, not the graph):
- M1 ``ensure_internal_service_token``: non-empty token must ``re.fullmatch``
  ``[0-9a-fA-F]{64}`` (32-byte hex); weak/non-hex raises ``ConfigurationError``.
- M2 prod gate: ``environment.strip().lower().startswith("prod")`` without
  token -> ``ConfigurationError`` (covers ``prod``/``production``/``PROD`` and
  ``prod-*`` prefixes such as ``prod-eu``/``PROD-STAGING``).
- M3 merged-source wired check: canonical ``provider_runtime/platform/
  workspace_base_url`` Settings fields — ``.env`` values merge here,
  so the gate reads the fields, not ``os.environ`` alone; a ``.env``-only
  wired URL still trips it.
- Empty token + non-prod + unwired: warn + return None (local dev bootable,
  per-request 503 when unset).

Settings-level only (direct ``ensure_internal_service_token`` calls with
constructed objects) — no lifespan boot, no container restarts, no DB.
Test-only tokens via constructor kwargs + ``monkeypatch`` — never real
secrets. Does not duplicate SEC-01 per-request 401/503 coverage
(``tests/test_internal_auth_gates.py``).
"""

import logging

import pytest

from tollms.core.config import (
    ConfigurationError,
    Settings,
    ensure_internal_service_token,
)

# Canonical env names (transport.py + config.py canonical-only).
CANONICAL_VARS = (
    "PROVIDER_RUNTIME_BASE_URL",
    "PLATFORM_BASE_URL",
    "WORKSPACE_BASE_URL",
)
# Clearing also covers the shared PLATFORM_WORKSPACE_BASE_URL alias (it is a
# validation alias for BOTH platform and workspace fields).
WIRED_VARS = CANONICAL_VARS + ("PLATFORM_WORKSPACE_BASE_URL",)

_CANONICAL_FIELDS = (
    "provider_runtime_base_url",
    "platform_base_url",
    "workspace_base_url",
)

FIELD_FOR_VAR = {
    "PROVIDER_RUNTIME_BASE_URL": "provider_runtime_base_url",
    "PLATFORM_BASE_URL": "platform_base_url",
    "WORKSPACE_BASE_URL": "workspace_base_url",
}
# NOTE: PLATFORM_WORKSPACE_BASE_URL is intentionally absent from
# FIELD_FOR_VAR — it aliases both platform and workspace fields, so one env
# var cannot map 1:1 (covered separately in
# test_shared_alias_wires_both_fields).

# Constructor-kwarg spellings that bind (canonical field names).
FIELD_FOR_KWARG = {
    "provider_runtime_base_url": "provider_runtime_base_url",
    "platform_base_url": "platform_base_url",
    "workspace_base_url": "workspace_base_url",
}

# 64-hex-char positive vector — test-only fixture, never a real secret.
VALID_HEX_TOKEN = "0123456789abcdef" * 4
VALID_HEX_TOKEN_UPPER = "ABCDEF0123456789" * 4


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "secret_key": "env05-test-secret",
        "jwt_secret": "env05-test-jwt-secret",
        "postgres_db": "env05_db",
        "postgres_user": "env05_user",
        "postgres_password": "env05_password",
        "postgres_host": "localhost",
        "postgres_port": 5432,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def _clear_wired(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in WIRED_VARS:
        monkeypatch.delenv(var, raising=False)


def _unwired_kwargs() -> dict[str, object]:
    # Explicit empties neutralize a checked-in .env so the "unwired" rows
    # really are unwired (merged-source gate reads Settings fields).
    return {field: "" for field in _CANONICAL_FIELDS}


def _kwargs_wiring_only(wire_kwarg: str) -> dict[str, object]:
    # Row-3b kwargs: wire exactly one field via ``wire_kwarg`` (canonical
    # spelling), neutralize the OTHER fields only — an explicit kwarg
    # beats env, so neutralizing the wired field itself would mask it.
    target = FIELD_FOR_KWARG[wire_kwarg]
    kwargs: dict[str, object] = {
        "environment": "local",
        "internal_service_token": "",
    }
    for field in _CANONICAL_FIELDS:
        if field != target:
            kwargs[field] = ""
    kwargs[wire_kwarg] = "http://env05-test-only:8000"
    return kwargs


def test_dev_empty_boots_with_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Row 1 — local + no base URLs + no token: boots (None) with warning."""
    _clear_wired(monkeypatch)
    settings = _settings(
        environment="local", internal_service_token="", **_unwired_kwargs()
    )
    with caplog.at_level(logging.WARNING, logger="tollms.core.config"):
        assert ensure_internal_service_token(settings) is None
    assert "INTERNAL_SERVICE_TOKEN" in caplog.text


@pytest.mark.parametrize(
    "environment", ["prod", "production", "PROD", "prod-eu", "PROD-STAGING"]
)
def test_prod_empty_raises(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """Row 2 — prod-like env (incl. prod-* prefix) + no token: refuses."""
    _clear_wired(monkeypatch)
    settings = _settings(
        environment=environment, internal_service_token="", **_unwired_kwargs()
    )
    with pytest.raises(ConfigurationError, match="INTERNAL_SERVICE_TOKEN"):
        ensure_internal_service_token(settings)


@pytest.mark.parametrize("var", sorted(FIELD_FOR_VAR))
def test_wired_without_token_raises(
    monkeypatch: pytest.MonkeyPatch, var: str
) -> None:
    """Row 3 — any internal base URL in env (canonical spelling)
    without token: refuses to boot."""
    _clear_wired(monkeypatch)
    monkeypatch.setenv(var, "http://env05-test-only:8000")
    # Neutralize the sibling FIELDS so only ``var`` (via env) wires the gate
    # (same-field aliases must not be neutralized — an explicit kwarg beats
    # env and would mask the wired var).
    target = FIELD_FOR_VAR[var]
    overrides: dict[str, object] = {
        "environment": "local",
        "internal_service_token": "",
    }
    for field in _CANONICAL_FIELDS:
        if field != target:
            overrides[field] = ""
    settings = _settings(**overrides)
    with pytest.raises(ConfigurationError, match=var):
        ensure_internal_service_token(settings)


@pytest.mark.parametrize("kwarg", sorted(FIELD_FOR_KWARG))
def test_dotenv_only_wired_raises(
    monkeypatch: pytest.MonkeyPatch, kwarg: str
) -> None:
    """Row 3b — .env-only wired URL (constructor kwarg, no env var,
    canonical spelling): refuses."""
    _clear_wired(monkeypatch)
    settings = _settings(**_kwargs_wiring_only(kwarg))
    label = {
        "provider_runtime_base_url": "PROVIDER_RUNTIME_BASE_URL",
        "platform_base_url": "PLATFORM_BASE_URL",
        "workspace_base_url": "WORKSPACE_BASE_URL",
    }[FIELD_FOR_KWARG[kwarg]]
    with pytest.raises(ConfigurationError, match=label):
        ensure_internal_service_token(settings)


def test_shared_alias_wires_both_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shared PLATFORM_WORKSPACE_BASE_URL alias wires platform + workspace."""
    _clear_wired(monkeypatch)
    monkeypatch.setenv(
        "PLATFORM_WORKSPACE_BASE_URL", "http://env05-test-only:8000"
    )
    settings = _settings(
        environment="local",
        internal_service_token="",
        provider_runtime_base_url="",
    )
    assert settings.platform_base_url == "http://env05-test-only:8000"
    assert settings.workspace_base_url == "http://env05-test-only:8000"
    with pytest.raises(ConfigurationError, match="PLATFORM_BASE_URL"):
        ensure_internal_service_token(settings)


@pytest.mark.parametrize(
    "token",
    [
        "short",
        "env05-test-only-token",
        "z" * 64,
        "ab" * 31,  # 62 hex chars — too short
        "ab" * 32 + "zz",  # 64 chars but non-hex tail
    ],
)
def test_weak_token_raises(
    monkeypatch: pytest.MonkeyPatch, token: str
) -> None:
    """Row 4 — weak/non-hex set token: refuses (names format, leaks no value)."""
    _clear_wired(monkeypatch)
    settings = _settings(
        environment="local", internal_service_token=token, **_unwired_kwargs()
    )
    with pytest.raises(ConfigurationError, match="INTERNAL_SERVICE_TOKEN") as excinfo:
        ensure_internal_service_token(settings)
    assert "64 hex" in str(excinfo.value)
    assert token not in str(excinfo.value)


@pytest.mark.parametrize("environment", ["local", "prod"])
@pytest.mark.parametrize("token", [VALID_HEX_TOKEN, VALID_HEX_TOKEN_UPPER])
def test_valid_hex_token_early_returns(
    monkeypatch: pytest.MonkeyPatch, environment: str, token: str
) -> None:
    """Row 5 — 64-hex-char token (test-only): boots even when wired/prod."""
    _clear_wired(monkeypatch)
    monkeypatch.setenv("PROVIDER_RUNTIME_BASE_URL", "http://env05-test-only:8000")
    monkeypatch.setenv(
        "WORKSPACE_BASE_URL", "http://env05-test-only:8000"
    )
    settings = _settings(environment=environment, internal_service_token=token)
    assert ensure_internal_service_token(settings) is None
