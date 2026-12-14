"""workspace internal ledger-append (same-process seam).

Contract: docs/migration/architecture/INTER_SERVICE_CONTRACTS.md §13 +
docs/migration/contracts/ledger_append.schema.json.

Targets route to the owning service; gateway never opens PG to owner tables.
In same-process (one Python deployable) all three targets live in-process:

- ``api_request_logs`` -> platform engine ``services.gateway.api_logs.log_request``
  (imported read-only; owned by the platform sibling).
- ``request_logs`` -> ``services.request_logs.record`` (this side owns it).
- ``messages`` -> messages-triplet finalize (mirrors the field mapping in
  ``services.generation._store_final``; that module is NOT edited — the
  gateway sibling owns it. See REQUESTS in the S1-04 report).

Idempotency (no new tables, no new migrations):

- ``api_request_logs``: best-effort check-then-adopt on indexed ``request_id``.
  The public path never dedupes (it inserts unconditionally); only this
  internal path adopts. Concurrent duplicates can still double-append —
  tracked as a known risk for S1-06 (outbox).
- ``request_logs``: ``RequestLog`` has no ``request_id`` column, so the
  envelope ``request_id`` maps to the generation identity: adopt when a row
  with the same ``message_id`` already exists (same rule the generation
  driver relies on — one row per finished generation).
- ``messages``: adopt when the row is already terminal
  (``models.message.TERMINAL_STATUSES``); same-key creation races keep
  failing on ``ix_messages_client_key`` (existing dedupe, untouched).

Transactional: one row per call, single owner commit. ``api_request_logs``
commits inside ``log_request`` (existing behavior, kept); the other two
targets commit here. Append failures never poison the caller's tx: the
handler rolls back and returns 500 (gateway fails closed on unlogged success).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tollms.api.internal_auth import require_internal_auth
from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.services.ledger.seams import ledger_append, prompt_log_append

logger = logging.getLogger(__name__)

internal_router = APIRouter(prefix="/internal/v1", tags=["internal-ledger"])


def _require_request_id(x_request_id: str | None) -> str:
    if not x_request_id or not x_request_id.strip():
        raise ValidationError("X-Request-ID header is required")
    return x_request_id.strip()


def _check_idempotency_shape(idempotency_key: str | None) -> str | None:
    if idempotency_key is None:
        return None
    from tollms.services.reliability import idempotency as _idem

    return _idem.normalize_key(idempotency_key)


class LedgerAppendRequest(BaseModel):
    target: Literal["api_request_logs", "request_logs", "messages"]
    request_id: str = Field(min_length=1, max_length=128)
    idempotency_key: str | None = Field(default=None, max_length=128)
    row: dict[str, Any]


class LedgerAppendResponse(BaseModel):
    ok: bool = True
    target: str
    request_id: str
    deduped: bool = False
    id: str | None = None


@internal_router.post("/ledger-append", response_model=LedgerAppendResponse)
def post_ledger_append(
    data: LedgerAppendRequest,
    _: None = Depends(require_internal_auth),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> LedgerAppendResponse:
    header_rid = _require_request_id(x_request_id)
    # Envelope request_id must match the transport header (end-to-end §3).
    if data.request_id != header_rid:
        raise ValidationError("envelope request_id must match X-Request-ID")
    # Fail-closed consistency: a row-carried request_id must agree with the
    # envelope instead of being silently adopted (contract §3).
    row_rid = data.row.get("request_id")
    if row_rid is not None and str(row_rid) != data.request_id:
        raise ValidationError("row request_id must match envelope request_id")
    _check_idempotency_shape(idempotency_key if idempotency_key is not None else data.idempotency_key)
    try:
        deduped, row_id = ledger_append(db, target=data.target, request_id=data.request_id, row=data.row)
    except (ValidationError, NotFoundError):
        try:
            db.rollback()
        except Exception:
            pass
        raise
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning("ledger-append target=%s failed", data.target, exc_info=True)
        raise
    return LedgerAppendResponse(target=data.target, request_id=data.request_id, deduped=deduped, id=row_id)


# --- prompt-log append ------------------------------------------------------
# Additive internal seam for the Rust gateway cutover: the gateway ships one
# capture payload (the kwargs of ``services.prompt_logging.capture.build_row_kwargs``)
# and the workspace owner persists it through the SAME capture engine it runs
# in-process. The router never touches ``PromptLog`` directly.
#
# Idempotency is the ledger's own delivery key, not a new one: the partial
# unique index ``uq_prompt_logs_request_delivery`` on (request_id,
# generation_id) WHERE request_id IS NOT NULL
# (models/prompt_logging.py:150-162). A redelivery therefore adopts the
# existing row and returns its id with ``deduped=true`` (200), the same
# adopt-not-conflict semantics ``/ledger-append`` uses and the queue's
# duplicate-suppressed path already relies on - no 409.
#
# A request_id WITHOUT generation_id never dedupes: Postgres treats NULL
# generation_ids as distinct in that index, and internal chat deliberately
# reuses one request_id across generations. A policy-disabled workspace
# stores nothing (``stored=false``, 200): capture is fail-open by design and
# the gateway must never block a generation on the ledger.


class PromptLogAppendRequest(BaseModel):
    """Capture-input payload (``capture.build_row_kwargs`` kwargs).

    Bodies travel as plain text and are clipped + Fernet-encrypted by the
    capture engine; the endpoint never logs them. Decimal-as-string for the
    cost mapping, matching the ledger envelope convention.
    """

    input_text: str | None = None
    output_text: str | None = None
    user_id: uuid.UUID | None = None
    org_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    key_provenance: str | None = None
    provider_id: uuid.UUID | None = None
    model_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    endpoint: str = ""
    source: str = "internal"
    request_id: str = Field(min_length=1, max_length=128)
    generation_id: uuid.UUID | None = None
    status: str = "completed"
    tokens: dict[str, int] | None = None
    latency_ms: float | None = None
    error_code: str | None = None
    allow_store: bool = True
    trace_id: str | None = None
    session_key: str | None = None
    estimated: bool | None = None
    full_tokens: dict[str, int] | None = None
    cost: dict[str, Any] | None = None
    currency: str | None = None
    pricing_version: str | None = None
    finish_reason: str | None = None
    model_params: dict[str, Any] | None = None
    level: str | None = None
    status_message: str | None = None


class PromptLogAppendResponse(BaseModel):
    ok: bool = True
    request_id: str
    generation_id: str | None = None
    id: str | None = None
    deduped: bool = False
    stored: bool = False


@internal_router.post("/prompt-log-append", response_model=PromptLogAppendResponse)
def post_prompt_log_append(
    data: PromptLogAppendRequest,
    _: None = Depends(require_internal_auth),
    db: Session = Depends(get_db),
) -> PromptLogAppendResponse:
    from tollms.models.prompt_logging import SOURCES, STATUSES

    if data.status not in STATUSES:
        raise ValidationError(f"invalid prompt-log status: {data.status!r}")
    if data.source not in SOURCES:
        raise ValidationError(f"invalid prompt-log source: {data.source!r}")
    payload = data.model_dump()
    try:
        deduped, row_id, stored = prompt_log_append(db, payload=payload)
    except ValidationError:
        raise
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning("prompt-log-append request_id=%s failed", data.request_id, exc_info=True)
        raise
    logger.info(
        "prompt-log-append request_id=%s generation_id=%s deduped=%s stored=%s",
        data.request_id, data.generation_id, deduped, stored,
    )
    return PromptLogAppendResponse(
        request_id=data.request_id,
        generation_id=str(data.generation_id) if data.generation_id is not None else None,
        id=row_id,
        deduped=deduped,
        stored=stored,
    )
