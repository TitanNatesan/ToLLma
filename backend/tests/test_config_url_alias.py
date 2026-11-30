"""ENV-07 URL single-slot: EMBEDDING_BASE_URL canonical, EMBD_URL compat;
OCR_BASE_URL canonical, OCR_URL compat.

Enforced contract (backend/src/tollms/core/config.py:185-204;
graphify index stale — shape verified by read, not the graph):
- ``embedding_base_url`` default ``http://embd:8002`` with
  ``validation_alias=AliasChoices("EMBEDDING_BASE_URL", "EMBD_URL")``.
- ``ocr_base_url`` default ``http://ocr:8003`` with
  ``validation_alias=AliasChoices("OCR_BASE_URL", "OCR_URL")``.
- Clients route via Settings only — no independent os.environ winner
  (backend/src/tollms/services/embeddings/client.py:30-33,
  backend/src/tollms/services/ocr/client.py:41-43).
- Empty string never overrides the default
  (``_empty_url_uses_default`` validator, config.py:195-203).

Isolated: monkeypatch env only + ``_env_file=".nonexistent"`` to ignore
the checked-in root ``.env`` (which keeps legacy present-but-empty URL
slots), following ``tests/test_config_storage_alias.py``. ``get_settings.cache_clear()``
between cases so no shared state. Settings-level only — no lifespan boot, no DB.
"""
import pytest

from tollms.core.config import Settings, get_settings


def _base_kwargs() -> dict:
    return {
        "secret_key": "env07-test-secret",
        "jwt_secret": "env07-test-jwt-secret",
        "postgres_db": "env07_db",
        "postgres_user": "env07_user",
        "postgres_password": "env07_password",
        "postgres_host": "localhost",
        "postgres_port": 5432,
        "_env_file": ".nonexistent",
    }


def _clear_url_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EMBEDDING_BASE_URL", raising=False)
    monkeypatch.delenv("EMBD_URL", raising=False)
    monkeypatch.delenv("OCR_BASE_URL", raising=False)
    monkeypatch.delenv("OCR_URL", raising=False)
    get_settings.cache_clear()


def test_default_neither_set_is_canonical_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neither var set (+ .env ignored): defaults == canonical hosts."""
    _clear_url_env(monkeypatch)
    try:
        s = Settings(**_base_kwargs())
        assert s.embedding_base_url == "http://embd:8002"
        assert s.ocr_base_url == "http://ocr:8003"
    finally:
        get_settings.cache_clear()


def test_embedding_canonical_alone_resolves(monkeypatch: pytest.MonkeyPatch) -> None:
    """EMBEDDING_BASE_URL alone resolves."""
    _clear_url_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://custom-embd:9002")
    try:
        s = Settings(**_base_kwargs())
        assert s.embedding_base_url == "http://custom-embd:9002"
    finally:
        get_settings.cache_clear()


def test_embedding_legacy_alone_resolves(monkeypatch: pytest.MonkeyPatch) -> None:
    """EMBD_URL alone resolves (compat)."""
    _clear_url_env(monkeypatch)
    monkeypatch.setenv("EMBD_URL", "http://legacy-embd:9002")
    try:
        s = Settings(**_base_kwargs())
        assert s.embedding_base_url == "http://legacy-embd:9002"
    finally:
        get_settings.cache_clear()


def test_both_set_embedding_canonical_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both set -> EMBEDDING_BASE_URL wins (AliasChoices order)."""
    _clear_url_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://canonical-embd:9002")
    monkeypatch.setenv("EMBD_URL", "http://legacy-embd:9002")
    try:
        s = Settings(**_base_kwargs())
        assert s.embedding_base_url == "http://canonical-embd:9002"
    finally:
        get_settings.cache_clear()


def test_ocr_canonical_alone_resolves(monkeypatch: pytest.MonkeyPatch) -> None:
    """OCR_BASE_URL alone resolves."""
    _clear_url_env(monkeypatch)
    monkeypatch.setenv("OCR_BASE_URL", "http://custom-ocr:9003")
    try:
        s = Settings(**_base_kwargs())
        assert s.ocr_base_url == "http://custom-ocr:9003"
    finally:
        get_settings.cache_clear()


def test_ocr_legacy_alone_resolves(monkeypatch: pytest.MonkeyPatch) -> None:
    """OCR_URL alone resolves (compat)."""
    _clear_url_env(monkeypatch)
    monkeypatch.setenv("OCR_URL", "http://legacy-ocr:9003")
    try:
        s = Settings(**_base_kwargs())
        assert s.ocr_base_url == "http://legacy-ocr:9003"
    finally:
        get_settings.cache_clear()


def test_both_set_ocr_canonical_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both set -> OCR_BASE_URL wins (AliasChoices order)."""
    _clear_url_env(monkeypatch)
    monkeypatch.setenv("OCR_BASE_URL", "http://canonical-ocr:9003")
    monkeypatch.setenv("OCR_URL", "http://legacy-ocr:9003")
    try:
        s = Settings(**_base_kwargs())
        assert s.ocr_base_url == "http://canonical-ocr:9003"
    finally:
        get_settings.cache_clear()


def test_empty_canonical_falls_back_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty canonical -> default (present-but-empty .env slot never wins)."""
    _clear_url_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "")
    monkeypatch.setenv("OCR_BASE_URL", "")
    try:
        s = Settings(**_base_kwargs())
        assert s.embedding_base_url == "http://embd:8002"
        assert s.ocr_base_url == "http://ocr:8003"
    finally:
        get_settings.cache_clear()
