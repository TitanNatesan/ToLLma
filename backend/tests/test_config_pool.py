"""BE-13 pool boot gates: invalid pool sizing refuses boot (ConfigurationError).

Enforced contract (backend/src/tollms/core/config.py:162-185;
graphify index stale — shape verified by read, not the graph):
- defaults: db_pool_size=5, db_max_overflow=10, db_pool_timeout_s=30,
  db_pool_recycle_s=-1 (prior implicit QueuePool behavior).
- boot-validated: size/timeout must be > 0; overflow must be >= 0;
  recycle must be >= -1 (-1 = no recycle). Invalid values
  (0/negative/below-floor/non-numeric) raise ConfigurationError at
  Settings construction.
- wiring (backend/src/tollms/db/session.py:20-27): engine built with
  pool_size/max_overflow/pool_timeout/pool_recycle from Settings; the
  parity case below pins those kwarg names against QueuePool attrs.

Isolated: monkeypatch env only + ``_env_file=".nonexistent"`` to ignore
the checked-in root ``.env``, following ``tests/test_config.py:40`` and
``tests/test_config_kb_tunables.py``. ``get_settings.cache_clear()``
before/after each case so the cached singleton never leaks between tests.
Settings-level only — engine construction is lazy (no DB connection).
"""

import pytest

from tollms.core.config import ConfigurationError, Settings, get_settings

POOL_VARS = (
    "DB_POOL_SIZE",
    "DB_MAX_OVERFLOW",
    "DB_POOL_TIMEOUT_S",
    "DB_POOL_RECYCLE_S",
)


def _base_kwargs() -> dict:
    return {
        "secret_key": "be13-test-secret",
        "jwt_secret": "be13-test-jwt-secret",
        "postgres_db": "be13_db",
        "postgres_user": "be13_user",
        "postgres_password": "be13_password",
        "postgres_host": "localhost",
        "postgres_port": 5432,
        "_env_file": ".nonexistent",
    }


def _clear_pool_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in POOL_VARS:
        monkeypatch.delenv(var, raising=False)
    get_settings.cache_clear()


def test_pool_defaults_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    """No pool var set (+ .env ignored): prior implicit QueuePool behavior."""
    _clear_pool_env(monkeypatch)
    try:
        s = Settings(**_base_kwargs())
        assert s.db_pool_size == 5
        assert s.db_max_overflow == 10
        assert s.db_pool_timeout_s == 30
        assert s.db_pool_recycle_s == -1
    finally:
        get_settings.cache_clear()


def test_pool_env_override_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each deployable-sized value rides its env var into Settings."""
    _clear_pool_env(monkeypatch)
    monkeypatch.setenv("DB_POOL_SIZE", "7")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "3")
    monkeypatch.setenv("DB_POOL_TIMEOUT_S", "11")
    monkeypatch.setenv("DB_POOL_RECYCLE_S", "60")
    try:
        s = Settings(**_base_kwargs())
        assert s.db_pool_size == 7
        assert s.db_max_overflow == 3
        assert s.db_pool_timeout_s == 11
        assert s.db_pool_recycle_s == 60
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("var,value", [("DB_POOL_RECYCLE_S", "0"), ("DB_POOL_RECYCLE_S", "-1"),
                                       ("DB_MAX_OVERFLOW", "0"), ("DB_POOL_SIZE", "1")])
def test_pool_floor_boundaries_valid(
    monkeypatch: pytest.MonkeyPatch, var: str, value: str
) -> None:
    """Floor edges boot: recycle 0/-1, overflow 0, size 1."""
    _clear_pool_env(monkeypatch)
    monkeypatch.setenv(var, value)
    try:
        s = Settings(**_base_kwargs())
        assert getattr(s, var.lower()) == int(value)
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    "var,value",
    [
        ("DB_POOL_SIZE", "0"),
        ("DB_POOL_SIZE", "-1"),
        ("DB_POOL_SIZE", "bogus"),
        ("DB_POOL_TIMEOUT_S", "0"),
        ("DB_POOL_TIMEOUT_S", "-30"),
        ("DB_POOL_TIMEOUT_S", "bogus"),
        ("DB_MAX_OVERFLOW", "-1"),
        ("DB_MAX_OVERFLOW", "bogus"),
        ("DB_POOL_RECYCLE_S", "-2"),
        ("DB_POOL_RECYCLE_S", "bogus"),
    ],
)
def test_invalid_pool_value_refuses_boot(
    monkeypatch: pytest.MonkeyPatch, var: str, value: str
) -> None:
    """Each invalid pool value raises ConfigurationError at Settings
    construction — never a silently mis-sized pool."""
    _clear_pool_env(monkeypatch)
    monkeypatch.setenv(var, value)
    try:
        with pytest.raises(ConfigurationError, match=var):
            Settings(**_base_kwargs())
    finally:
        get_settings.cache_clear()


def test_engine_exposes_configured_pool_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """Parity with db/session.py wiring: the constructed QueuePool carries
    the configured size/overflow/timeout/recycle (kwarg typo would TypeError)."""
    from sqlalchemy import create_engine

    _clear_pool_env(monkeypatch)
    monkeypatch.setenv("DB_POOL_SIZE", "7")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "3")
    monkeypatch.setenv("DB_POOL_TIMEOUT_S", "11")
    monkeypatch.setenv("DB_POOL_RECYCLE_S", "60")
    try:
        s = Settings(**_base_kwargs())
        engine = create_engine(
            s.database_url,
            pool_pre_ping=True,
            pool_size=s.db_pool_size,
            max_overflow=s.db_max_overflow,
            pool_timeout=s.db_pool_timeout_s,
            pool_recycle=s.db_pool_recycle_s,
        )
        try:
            pool = engine.pool
            assert pool._pool.maxsize == 7
            assert pool._max_overflow == 3
            assert pool._timeout == 11
            assert pool._recycle == 60
        finally:
            engine.dispose()
    finally:
        get_settings.cache_clear()
