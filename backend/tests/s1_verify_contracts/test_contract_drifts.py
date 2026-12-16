"""Contract-drift regressions from live verification (S1 platform side).

D2 — ledger-append fail-closed consistency (contract §3): the row-carried
``request_id`` must agree with the envelope ``request_id`` (which itself must
match the ``X-Request-ID`` header). A mismatch is rejected with 422 and
writes no row, instead of silently adopting the row id while echoing the
envelope id.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

RID = "drifts-pytest"

# Test-only service token (same value the iclient fixture puts in
# INTERNAL_SERVICE_TOKEN; mirrors test_contract_internal_routes.py:28-40).
# Every open-oracle call below carries it via _auth.
TEST_TOKEN = "contracts-pytest-token"


def _auth(headers: dict | None = None) -> dict:
    base = dict(headers or {})
    base.setdefault("Authorization", f"Bearer {TEST_TOKEN}")
    base.setdefault("X-Service-Name", "gateway")
    return base


def test_ledger_append_row_envelope_mismatch_is_422_and_writes_no_row(iclient, db: Session):
    """D2: row request_id != envelope request_id -> 422, no row written."""
    env = f"{RID}-{uuid.uuid4().hex[:6]}"
    other = f"{env}-row"
    r = iclient.post("/internal/v1/ledger-append", json={
        "target": "api_request_logs", "request_id": env,
        "row": {"request_id": other, "endpoint": "chat_completions",
                "status": "success", "latency_ms": 10,
                "input_tokens": 1, "output_tokens": 1, "total_tokens": 2}},
        headers=_auth({"X-Request-ID": env}))
    assert r.status_code == 422, r.text
    from tollms.models.api_key import ApiRequestLog

    assert db.scalar(select(ApiRequestLog.id).where(
        ApiRequestLog.request_id == env).limit(1)) is None
    assert db.scalar(select(ApiRequestLog.id).where(
        ApiRequestLog.request_id == other).limit(1)) is None


def test_ledger_append_envelope_header_mismatch_with_matching_row_is_422(iclient, db: Session):
    """D2: envelope != header but row == header -> 422 (contract §3)."""
    env = f"{RID}-{uuid.uuid4().hex[:6]}"
    hdr = f"{env}-hdr"
    r = iclient.post("/internal/v1/ledger-append", json={
        "target": "api_request_logs", "request_id": env,
        "row": {"request_id": hdr, "endpoint": "chat_completions",
                "status": "success", "latency_ms": 10,
                "input_tokens": 1, "output_tokens": 1, "total_tokens": 2}},
        headers=_auth({"X-Request-ID": hdr}))
    assert r.status_code == 422, r.text
    from tollms.models.api_key import ApiRequestLog

    assert db.scalar(select(ApiRequestLog.id).where(
        ApiRequestLog.request_id == hdr).limit(1)) is None


def test_ledger_append_match_still_200(iclient):
    """D2: envelope == header == row still appends 200 (no regression)."""
    rid = f"{RID}-{uuid.uuid4().hex[:6]}"
    r = iclient.post("/internal/v1/ledger-append", json={
        "target": "api_request_logs", "request_id": rid,
        "row": {"request_id": rid, "endpoint": "chat_completions",
                "status": "success", "latency_ms": 10,
                "input_tokens": 1, "output_tokens": 1, "total_tokens": 2}},
        headers=_auth({"X-Request-ID": rid}))
    assert r.status_code == 200, r.text
    assert r.json()["deduped"] is False
