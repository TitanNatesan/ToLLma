"""ENV-13 KB boot gates: invalid tunables refuse boot (ConfigurationError).

Enforced contract (backend/src/tollms/core/config.py:222-278;
graphify index stale — shape verified by read, not the graph):
- defaults: kb_max_doc_chars=500000, kb_max_doc_bytes=104857600,
  kb_max_chunk_chars=8000, pdf_raster_dpi=150, pdf_raster_max_pages=50,
  pdf_raster_timeout_s=30.0.
- boot-validated: kb_* must be > 0; dpi must be 72-300;
  max_pages must be >= 1; timeout_s must be > 0. Invalid values
  (0/negative/out-of-range/non-numeric) raise ConfigurationError at
  Settings construction — never a silent per-request default.

Isolated: monkeypatch env only + ``_env_file=".nonexistent"`` to ignore
the checked-in root ``.env``, following ``tests/test_config.py:40`` and
``tests/test_config_storage_alias.py``. ``get_settings.cache_clear()``
before/after each case so the cached singleton never leaks between tests.
Settings-level only — no lifespan boot, no DB.
"""

import pytest

from tollms.core.config import ConfigurationError, Settings, get_settings

KB_VARS = (
    "KB_MAX_DOC_CHARS",
    "KB_MAX_DOC_BYTES",
    "KB_MAX_CHUNK_CHARS",
    "PDF_RASTER_DPI",
    "PDF_RASTER_MAX_PAGES",
    "PDF_RASTER_TIMEOUT_S",
)


def _base_kwargs() -> dict:
    return {
        "secret_key": "env13-test-secret",
        "jwt_secret": "env13-test-jwt-secret",
        "postgres_db": "env13_db",
        "postgres_user": "env13_user",
        "postgres_password": "env13_password",
        "postgres_host": "localhost",
        "postgres_port": 5432,
        "_env_file": ".nonexistent",
    }


def _clear_kb_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in KB_VARS:
        monkeypatch.delenv(var, raising=False)
    get_settings.cache_clear()


def test_defaults_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    """No tunable set (+ .env ignored): all six defaults resolve."""
    _clear_kb_env(monkeypatch)
    try:
        s = Settings(**_base_kwargs())
        assert s.kb_max_doc_chars == 500000
        assert s.kb_max_doc_bytes == 104857600
        assert s.kb_max_chunk_chars == 8000
        assert s.pdf_raster_dpi == 150
        assert s.pdf_raster_max_pages == 50
        assert s.pdf_raster_timeout_s == 30.0
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("value", ["72", "300"])
def test_dpi_boundaries_valid(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """DPI edges 72/300 boot (inclusive range)."""
    _clear_kb_env(monkeypatch)
    monkeypatch.setenv("PDF_RASTER_DPI", value)
    try:
        assert Settings(**_base_kwargs()).pdf_raster_dpi == int(value)
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    "var,value",
    [
        ("KB_MAX_DOC_CHARS", "0"),
        ("KB_MAX_DOC_CHARS", "-1"),
        ("KB_MAX_DOC_CHARS", "bogus"),
        ("KB_MAX_DOC_BYTES", "0"),
        ("KB_MAX_DOC_BYTES", "-100"),
        ("KB_MAX_DOC_BYTES", "bogus"),
        ("KB_MAX_CHUNK_CHARS", "0"),
        ("KB_MAX_CHUNK_CHARS", "-5"),
        ("KB_MAX_CHUNK_CHARS", "bogus"),
        ("PDF_RASTER_DPI", "71"),
        ("PDF_RASTER_DPI", "301"),
        ("PDF_RASTER_DPI", "0"),
        ("PDF_RASTER_DPI", "-10"),
        ("PDF_RASTER_DPI", "bogus"),
        ("PDF_RASTER_MAX_PAGES", "0"),
        ("PDF_RASTER_MAX_PAGES", "-2"),
        ("PDF_RASTER_MAX_PAGES", "bogus"),
        ("PDF_RASTER_TIMEOUT_S", "0"),
        ("PDF_RASTER_TIMEOUT_S", "-3"),
        ("PDF_RASTER_TIMEOUT_S", "bogus"),
    ],
)
def test_invalid_tunable_refuses_boot(
    monkeypatch: pytest.MonkeyPatch, var: str, value: str
) -> None:
    """Each invalid tunable (0/negative/out-of-range/non-numeric) raises
    ConfigurationError at Settings construction — no silent default."""
    _clear_kb_env(monkeypatch)
    monkeypatch.setenv(var, value)
    try:
        with pytest.raises(ConfigurationError, match=var):
            Settings(**_base_kwargs())
    finally:
        get_settings.cache_clear()
