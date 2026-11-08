"""Attachment persistence engine: validate, store, extract, link rows.

Pure infrastructure composed by multiple callers (the `api/attachments`
feature service, the gateway chat flows, and the generation driver), so the
row logic lives here — below the feature-service layer. Engines return rows
(and plain JSON-safe mappings via `attachment_card`); response validation
stays with the routers' `AttachmentRead` model. This package never imports
from ``tollms.api``.
"""

import base64
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.attachment import Attachment
from tollms.services.gateway import attachments as engine

logger = logging.getLogger(__name__)


def _scope(conversation_id: uuid.UUID | None) -> str:
    return str(conversation_id) if conversation_id else "unassigned"


def upload_attachment(
    db: Session,
    *,
    user_id: uuid.UUID | None,
    filename: str,
    content_type: str | None,
    data: bytes,
    conversation_id: uuid.UUID | None = None,
) -> Attachment:
    """Validate, store, extract (documents) and persist one upload."""
    name = (filename or "upload").strip() or "upload"
    kind = engine.detect_kind(name)
    if len(data) == 0:
        raise ValidationError("attachment is empty")
    if len(data) > engine.max_bytes():
        raise ValidationError(f"attachment exceeds {engine.max_bytes() // (1024 * 1024)} MB limit")
    if not engine.sniff_ok(name, data[:16]):
        raise ValidationError(f"{name} content does not match its extension")
    extracted: str | None = None
    if kind == "document":
        extracted = engine.extract_text(data, name)
    relpath = engine.save_bytes(user_id, _scope(conversation_id), name, data)
    row = Attachment(
        user_id=user_id,
        conversation_id=conversation_id,
        filename=engine.safe_name(name),
        mime_type=(content_type or "application/octet-stream").split(";")[0].strip() or "application/octet-stream",
        kind=kind,
        file_size=len(data),
        storage_path=relpath,
        extracted_text=extracted,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    logger.info("attachment uploaded: %s (%s, %d bytes)", row.id, kind, len(data))
    return row


def get_attachment(db: Session, attachment_id: uuid.UUID, user_id: uuid.UUID | None = None) -> Attachment:
    row = db.get(Attachment, attachment_id)
    if row is None or row.is_deleted:
        raise NotFoundError(f"attachment {attachment_id} not found")
    if user_id is not None and row.user_id != user_id:
        raise NotFoundError(f"attachment {attachment_id} not found")
    return row


def get_many(db: Session, ids: list[uuid.UUID], user_id: uuid.UUID | None = None) -> list[Attachment]:
    """Resolve + ownership-check a batch, preserving request order."""
    if not ids:
        return []
    rows = db.scalars(select(Attachment).where(Attachment.id.in_(ids))).all()
    by_id = {r.id: r for r in rows if not r.is_deleted}
    out = []
    for i in ids:
        row = by_id.get(i)
        if row is None:
            raise NotFoundError(f"attachment {i} not found")
        if user_id is not None and row.user_id != user_id:
            raise NotFoundError(f"attachment {i} not found")
        out.append(row)
    return out


def read_content(db: Session, attachment_id: uuid.UUID, user_id: uuid.UUID | None = None) -> tuple[Attachment, bytes]:
    row = get_attachment(db, attachment_id, user_id)
    return row, engine.read_bytes(row.storage_path)


def attachments_for_messages(
    db: Session, message_ids: list[uuid.UUID], user_id: uuid.UUID | None = None
) -> dict[uuid.UUID, list[Attachment]]:
    """Live attachments grouped by message. One query; used for history + reads."""
    if not message_ids:
        return {}
    stmt = (
        select(Attachment)
        .where(Attachment.message_id.in_(message_ids), Attachment.is_deleted.is_(False))
        .order_by(Attachment.created_at)
    )
    if user_id is not None:
        stmt = stmt.where(Attachment.user_id == user_id)
    grouped: dict[uuid.UUID, list[Attachment]] = {}
    for row in db.scalars(stmt):
        if row.message_id is not None:
            grouped.setdefault(row.message_id, []).append(row)
    return grouped


_INLINE_IMAGE_EXT = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}

# Inline chat images ride inside provider payloads (base64), so the raw
# string is bounded *before* decoding — decoding unbounded input is the OOM.
# Cap: ceil(max_bytes / 3) * 4 + slack for padding. Oversized entries skip
# (counted + logged), exactly like invalid base64 does today.
_B64_SLACK = 64

# At most this many images per message, and this many decoded bytes total.
# Per-file max_bytes still enforced by upload_attachment.
_MAX_INLINE_IMAGES = 20


def _b64_len_limit() -> int:
    return engine.max_bytes() // 3 * 4 + _B64_SLACK + 4


def persist_inline_images(
    db,
    *,
    images,
    conversation_id: uuid.UUID | None = None,
    message_id: uuid.UUID,
    user_id: uuid.UUID | None,
    model_label: str = "model",
) -> list:
    """Provider-returned chat images -> attachment rows linked to the message.

    Same upload+link path as media generations (kind derives from the
    filename extension). Failures skip one image, never the chat.
    `conversation_id` scopes the bytes on disk (None = unassigned staging).
    """
    rows: list = []
    total = 0
    skipped = 0
    b64_limit = _b64_len_limit()
    byte_limit = engine.max_bytes()
    for image in images or []:
        if len(rows) >= _MAX_INLINE_IMAGES:
            skipped += 1
            continue
        if isinstance(image, dict):
            mime = image.get("mime_type") or "image/png"
            b64 = image.get("data_b64") or ""
        else:
            mime = getattr(image, "mime_type", None) or "image/png"
            b64 = getattr(image, "data_b64", None) or ""
        mime = str(mime).split(";")[0].strip().lower() or "image/png"
        if len(b64) > b64_limit:
            skipped += 1
            logger.warning(
                "inline image skipped: payload exceeds size cap (message=%s)", message_id
            )
            continue
        try:
            data = base64.b64decode(b64, validate=True)
        except Exception:
            skipped += 1
            logger.warning("inline image skipped: invalid base64 (message=%s)", message_id)
            continue
        if not data:
            skipped += 1
            continue
        if total + len(data) > byte_limit:
            skipped += 1
            logger.warning(
                "inline image skipped: message total exceeds size cap (message=%s)", message_id
            )
            continue
        total += len(data)
        ext = _INLINE_IMAGE_EXT.get(mime, "png")
        filename = f"{model_label}-{uuid.uuid4().hex[:8]}.{ext}"
        try:
            row = upload_attachment(
                db,
                user_id=user_id,
                filename=filename,
                content_type=mime,
                data=data,
                conversation_id=conversation_id,
            )
        except Exception:
            skipped += 1
            logger.warning("inline image skipped: upload rejected (message=%s)", message_id, exc_info=True)
            continue
        link_to_message(db, row, conversation_id, message_id, commit=False)
        rows.append(row)
    if rows:
        try:
            db.commit()
        except Exception:
            db.rollback()
            for row in rows:
                try:
                    engine.delete_bytes(row.storage_path)
                except Exception:
                    logger.warning(
                        "inline image orphan cleanup failed (message=%s)", message_id, exc_info=True
                    )
            logger.warning(
                "inline images discarded: link commit failed (message=%s)", message_id, exc_info=True
            )
            return []
        for row in rows:
            db.refresh(row)
        logger.info(
            "chat images persisted: message=%s count=%d bytes=%d skipped=%d",
            message_id, len(rows), total, skipped,
        )
    elif skipped:
        logger.info("chat images skipped: message=%s skipped=%d", message_id, skipped)
    return rows


def link_to_message(
    db: Session, row: Attachment, conversation_id: uuid.UUID, message_id: uuid.UUID, *, commit: bool = True
) -> None:
    row.conversation_id = conversation_id
    row.message_id = message_id
    if commit:
        db.commit()
        db.refresh(row)


def attachment_card(row: Attachment) -> dict:
    """One JSON-safe mapping with the `AttachmentRead` field shape.

    Used for engine-emitted payloads (generation terminal events) that never
    pass through a router response model. Mirrors
    `AttachmentRead.model_dump(mode="json")` — keep the two in sync.
    """
    return {
        "id": str(row.id),
        "filename": row.filename,
        "mime_type": row.mime_type,
        "kind": row.kind,
        "file_size": row.file_size,
        "conversation_id": str(row.conversation_id) if row.conversation_id is not None else None,
        "message_id": str(row.message_id) if row.message_id is not None else None,
        "created_at": row.created_at.isoformat() if row.created_at is not None else None,
    }


def delete_attachment(db: Session, attachment_id: uuid.UUID, user_id: uuid.UUID | None = None) -> None:
    """Delete staged (unsent) uploads only; sent attachments are conversation history."""
    row = get_attachment(db, attachment_id, user_id)
    if row.message_id is not None:
        raise ValidationError("attachment is part of conversation history and cannot be deleted")
    row.is_deleted = True
    row.deleted_at = datetime.now(timezone.utc)
    db.commit()
    engine.delete_bytes(row.storage_path)
    logger.info("attachment deleted: %s", attachment_id)
