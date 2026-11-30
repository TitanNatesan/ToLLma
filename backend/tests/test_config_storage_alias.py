"""ENV-01 storage alias: STORAGE_DIR canonical, LOCAL_STORAGE_PATH compat.

Enforced contract (backend/src/tollms/core/config.py:159-163;
graphify index stale — shape verified by read, not the graph):
- ``storage_dir`` default ``storage/uploads``.
- ``validation_alias=AliasChoices("STORAGE_DIR", "LOCAL_STORAGE_PATH")``:
  STORAGE_DIR wins when both set; LOCAL_STORAGE_PATH alone resolves.

Isolated: monkeypatch env only + ``_env_file=".nonexistent"`` to ignore
the checked-in root ``.env`` (``LOCAL_STORAGE_PATH=./storage``), following
``tests/test_config.py:40``. ``get_settings.cache_clear()`` between cases
so no shared state. Settings-level only — no lifespan boot, no DB.
"""
import pytest

from tollms.core.config import Settings, get_settings


def _base_kwargs() -> dict:
    return {
        "secret_key": "env01-test-secret",
        "jwt_secret": "env01-test-jwt-secret",
        "postgres_db": "env01_db",
        "postgres_user": "env01_user",
        "postgres_password": "env01_password",
        "postgres_host": "localhost",
        "postgres_port": 5432,
        "_env_file": ".nonexistent",
    }


def _clear_storage_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("STORAGE_DIR", raising=False)
    monkeypatch.delenv("LOCAL_STORAGE_PATH", raising=False)
    get_settings.cache_clear()


def test_default_neither_set_is_storage_uploads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neither var set (+ .env ignored): default == storage/uploads."""
    _clear_storage_env(monkeypatch)
    try:
        s = Settings(**_base_kwargs())
        assert s.storage_dir == "storage/uploads"
    finally:
        get_settings.cache_clear()


def test_storage_dir_set_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """STORAGE_DIR alone resolves."""
    _clear_storage_env(monkeypatch)
    monkeypatch.setenv("STORAGE_DIR", "/tmp/env01-storage-dir")
    try:
        s = Settings(**_base_kwargs())
        assert s.storage_dir == "/tmp/env01-storage-dir"
    finally:
        get_settings.cache_clear()


def test_local_storage_path_alone_resolves(monkeypatch: pytest.MonkeyPatch) -> None:
    """LOCAL_STORAGE_PATH alone resolves (compat)."""
    _clear_storage_env(monkeypatch)
    monkeypatch.setenv("LOCAL_STORAGE_PATH", "/tmp/env01-local-path")
    try:
        s = Settings(**_base_kwargs())
        assert s.storage_dir == "/tmp/env01-local-path"
    finally:
        get_settings.cache_clear()


def test_both_set_storage_dir_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both set -> STORAGE_DIR wins (AliasChoices order)."""
    _clear_storage_env(monkeypatch)
    monkeypatch.setenv("STORAGE_DIR", "/tmp/env01-storage-dir")
    monkeypatch.setenv("LOCAL_STORAGE_PATH", "/tmp/env01-local-path")
    try:
        s = Settings(**_base_kwargs())
        assert s.storage_dir == "/tmp/env01-storage-dir"
    finally:
        get_settings.cache_clear()
