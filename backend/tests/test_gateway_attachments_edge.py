"""Gateway edge: chat attachment routes mounted with session auth, fail-closed.

The Rust edge is not serving yet (gateway-python-legacy); the deployable
mounts the workspace attachments router so chat uploads ride the edge
(apps/gateway_app/main.py:142). Pins: every attachment route is mounted on
the edge app, and every one rejects unauthenticated callers (401) — the
service layer is never reached without a session. No lifespan boot (plain
TestClient, no scheduler/cache threads); no fixtures beyond a random UUID.
"""

import uuid

from fastapi.testclient import TestClient

from apps.gateway_app.main import app as gateway_app

# One entry per route object (the original router keeps GET and DELETE on
# "/{attachment_id}" as distinct entries; matching merges them at serve time).
ATTACHMENT_ROUTES = [
    ("", ("POST",)),
    ("/{attachment_id}", ("GET",)),
    ("/{attachment_id}", ("DELETE",)),
    ("/{attachment_id}/content", ("GET",)),
]


def _edge_routes():
    found: list = []
    top_level = list(gateway_app.routes)
    for route in top_level:
        # Newer Starlette keeps included routers nested; the edge app still
        # serves their routes (verified live below).
        orig = getattr(route, "original_router", None)
        nested = list(getattr(orig, "routes", [])) if orig is not None else []
        for candidate in [route, *nested]:
            path = getattr(candidate, "path", "")
            if not path.startswith("/api/v1/chat/attachments"):
                continue
            suffix = path[len("/api/v1/chat/attachments"):]
            found.append((suffix, tuple(sorted(getattr(candidate, "methods", set())))))
    return sorted(found)


def test_attachments_routes_mounted_on_gateway_edge():
    assert _edge_routes() == sorted(ATTACHMENT_ROUTES)


def test_attachments_reject_unauthenticated_upload():
    client = TestClient(gateway_app, raise_server_exceptions=False)
    r = client.post(
        "/api/v1/chat/attachments",
        files={"file": ("a.txt", b"hello", "text/plain")},
    )
    assert r.status_code == 401, r.text


def test_attachments_reject_unauthenticated_read_and_delete():
    client = TestClient(gateway_app, raise_server_exceptions=False)
    missing = str(uuid.uuid4())
    assert client.get(f"/api/v1/chat/attachments/{missing}").status_code == 401
    assert client.get(f"/api/v1/chat/attachments/{missing}/content").status_code == 401
    assert client.delete(f"/api/v1/chat/attachments/{missing}").status_code == 401
