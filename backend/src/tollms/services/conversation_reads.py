"""Batched conversation reads (PY-01 cycle 6 break-out).

Schema-free query + grouping cores for the read models: `list_messages_batched`
moved verbatim from `tollms.api.conversations.service`, and the `message_reads`
/ `run_reads` query cores moved verbatim from `tollms.api.conversations.service`
/ `tollms.api.messages.service` (`_names` + the GenerationRunRead field mapping).

Why cores, not the Read models themselves: `MessageRead` /
`GenerationRunRead` / `AttachmentRead` validators live in `tollms.api.*`
schemas, and services/ must never import tollms.api (hard boundary
test_services_never_import_tollms_api). The thin api shells
(`conversations.service.message_reads`, `messages.service.run_reads`) apply
the schemas to these cores, so behavior and return types are unchanged.
Callers that need no validation (exports, privacy) import straight from here.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.models.message import Message
from tollms.models.message_history import GenerationRun, MessageVersion
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.services.attachments import attachments_for_messages


def _names(db: Session, runs: list[GenerationRun]) -> dict[uuid.UUID, tuple[str | None, str | None]]:
    provider_ids = {run.provider_id for run in runs if run.provider_id}
    model_ids = {run.model_id for run in runs if run.model_id}
    providers = dict(
        db.execute(select(Provider.id, Provider.name).where(Provider.id.in_(provider_ids or [None]))).all()
    )
    models = dict(
        db.execute(select(AIModel.id, AIModel.name).where(AIModel.id.in_(model_ids or [None]))).all()
    )
    return {run.id: (providers.get(run.provider_id), models.get(run.model_id)) for run in runs}


def run_payloads(db: Session, runs: list[GenerationRun]) -> list[dict]:
    """GenerationRun rows -> GenerationRunRead field mappings (plain dicts).

    Field-for-field verbatim from `messages.service.run_reads`; validation
    (`GenerationRunRead(**payload)`) stays in the api shells. Batching
    preserved: exactly two name queries total via `_names`.
    """
    names = _names(db, runs)
    return [
        {
            "id": run.id,
            "generation_number": run.generation_number,
            "provider_id": run.provider_id,
            "model_id": run.model_id,
            "provider_name": names[run.id][0],
            "model_name": names[run.id][1],
            "content": run.content,
            "status": run.status,
            "is_active": run.is_active,
            "total_tokens": run.total_tokens,
            "total_cost": run.total_cost,
            "latency_ms": float(run.latency_ms) if run.latency_ms is not None else None,
            "error": run.error,
            "created_at": run.created_at,
        }
        for run in runs
    ]


def message_read_data(
    db: Session, messages: list[Message], user_id: uuid.UUID | None = None
) -> tuple[
    dict[uuid.UUID, list],
    list[GenerationRun],
    dict[uuid.UUID, list[GenerationRun]],
    dict[uuid.UUID, int],
]:
    """Schema-free query + grouping core of `message_reads`.

    Three grouped queries total, independent of message count (verbatim from
    `conversations.service.message_reads`). Returns
    (attachments_by_message, run_rows, runs_by_message, version_counts) for
    the api shell to validate into MessageReads.
    """
    ids = [m.id for m in messages]
    grouped = attachments_for_messages(db, ids, user_id)
    run_rows = list(
        db.execute(
            select(GenerationRun)
            .where(GenerationRun.message_id.in_(ids or [None]))
            .order_by(GenerationRun.generation_number.asc())
        ).scalars()
    )
    runs_by_message: dict[uuid.UUID, list[GenerationRun]] = {}
    for run in run_rows:
        runs_by_message.setdefault(run.message_id, []).append(run)
    version_counts = dict(
        db.execute(
            select(MessageVersion.message_id, func.count())
            .where(MessageVersion.message_id.in_(ids or [None]))
            .group_by(MessageVersion.message_id)
        ).all()
    )
    return grouped, run_rows, runs_by_message, version_counts


def list_messages_batched(
    db: Session, conversation_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[Message]]:
    """Single-query message fetch for exports.

    Same filter/order as list_messages per conversation. Ownership/404 is
    enforced once by the caller's load_conversations scope — no per-row
    check here. Every requested id gets a key (missing → [] via .get).
    """
    if not conversation_ids:
        return {}
    stmt = (
        select(Message)
        .where(Message.conversation_id.in_(conversation_ids), Message.is_deleted.is_(False))
        .order_by(Message.created_at, Message.id)
    )
    grouped: dict[uuid.UUID, list[Message]] = {cid: [] for cid in conversation_ids}
    for m in db.scalars(stmt):
        grouped.setdefault(m.conversation_id, []).append(m)
    return grouped
