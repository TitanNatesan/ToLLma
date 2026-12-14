"""Backend smoke tests: health endpoints only."""

from fastapi.testclient import TestClient

from apps.platform_app.main import app

client = TestClient(app)


def test_liveness() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_shape() -> None:
    response = client.get("/health/ready")
    # 200 when Postgres is reachable, 503 (never 200-ok) when degraded.
    assert response.status_code in (200, 503)
    body = response.json()
    assert body["status"] in ("ok", "degraded")
    assert (response.status_code == 200) == (body["status"] == "ok")
