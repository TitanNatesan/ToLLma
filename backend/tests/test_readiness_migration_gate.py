"""Readiness migration gate: /health/ready version-match behavior.

Enforced contract (backend/src/tollms/api/health/router.py:66-111; shapes
verified by read, not the graph):
- DB unreachable -> 503 degraded/unreachable (unchanged baseline).
- Reachable + ``sorted(expected_heads) != live alembic_version`` -> 503
  degraded with body ``migration`` naming ``expected`` + ``live``.
- Reachable + match -> 200 ok with the same ``migration`` shape.
- ``catalog_seeded`` is REPORTED only and present in both bodies — it never
  gates readiness.

Hermetic: ``router.engine`` + ``router._expected_heads`` are monkeypatched
fakes — no real Postgres, no lifespan boot, no container restarts. Autouse
conftest fixtures still isolate TEST DB / Valkey DB 15 serially.
"""

from fastapi.testclient import TestClient

from tollms.api.health import router
from apps.platform_app.main import app

client = TestClient(app)

EXPECTED_HEAD = "rev-expected-001"
LIVE_OTHER = "rev-live-999"


class _Rows:
    def __init__(self, rows: tuple = (), scalar: int = 0) -> None:
        self._rows = list(rows)
        self._scalar = scalar

    def __iter__(self):
        return iter(self._rows)

    def scalar(self):
        return self._scalar


class _FakeConn:
    def __init__(self, live: list[str], catalog_count: int = 0) -> None:
        self._live = live
        self._catalog_count = catalog_count

    def execute(self, statement, *args, **kwargs):
        sql = str(statement)
        if "alembic_version" in sql:
            return _Rows(rows=[(v,) for v in self._live])
        if "provider_catalog" in sql:
            return _Rows(scalar=self._catalog_count)
        return _Rows()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeEngine:
    def __init__(self, live: list[str], catalog_count: int = 0) -> None:
        self._live = live
        self._catalog_count = catalog_count

    def connect(self):
        return _FakeConn(self._live, self._catalog_count)


class _UnreachableEngine:
    def connect(self):
        raise RuntimeError("test-only: database down")


def _patch(monkeypatch, engine, expected: frozenset[str] | None) -> None:
    monkeypatch.setattr(router, "engine", engine)
    monkeypatch.setattr(router, "_expected_heads", lambda: expected)


def test_mismatch_503_names_expected_live(monkeypatch) -> None:
    """Reachable + version mismatch: 503, body migration names
    expected + live, catalog_seeded present (False, non-gating)."""
    _patch(monkeypatch, _FakeEngine([LIVE_OTHER]), frozenset({EXPECTED_HEAD}))
    response = client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["migration"]["expected"] == [EXPECTED_HEAD]
    assert body["migration"]["live"] == [LIVE_OTHER]
    assert body["catalog_seeded"] is False


def test_match_200_with_seeded_reported(monkeypatch) -> None:
    """Reachable + version match: 200 ok, same migration shape,
    catalog_seeded present (True here — still non-gating)."""
    _patch(
        monkeypatch,
        _FakeEngine([EXPECTED_HEAD], catalog_count=3),
        frozenset({EXPECTED_HEAD}),
    )
    response = client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["migration"]["expected"] == [EXPECTED_HEAD]
    assert body["migration"]["live"] == [EXPECTED_HEAD]
    assert body["catalog_seeded"] is True


def test_unreachable_503_unchanged(monkeypatch) -> None:
    """DB unreachable baseline: 503 degraded/unreachable (unchanged)."""
    _patch(monkeypatch, _UnreachableEngine(), frozenset({EXPECTED_HEAD}))
    response = client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "unreachable"
