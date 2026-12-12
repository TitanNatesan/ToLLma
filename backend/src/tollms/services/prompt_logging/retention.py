"""Prompt-log retention: expire bodies past their per-row expires_at.

Metadata rows are never deleted; audit rows and billing rows are untouched.

Accepted gap (M3): the daily job writes no per-org audit ledger rows, and
personal purges are unaudited — at daily-job volume a per-org ledger row per
expiry pass is noise, and personal workspaces have no org ledger to write
to. User-invoked purges ARE audited at the API layer (records.purge_logs);
revisit if compliance ever needs per-org proof of job runs.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from tollms.models.prompt_logging import PromptLog

logger = logging.getLogger(__name__)


def apply_expiry(db: Session, *predicates) -> int:
    """NULL ciphers + flag content_expired where predicates match.

    No commit/flush: callers own transaction boundaries (expire_* commit
    here; records.purge_logs commits after audit, so an audit failure
    rolls the expiry back with it). Returns affected rowcount. Empty predicates return 0 without executing
    (never a blanket UPDATE).
    """
    if not predicates:
        return 0
    result = db.execute(
        update(PromptLog)
        .where(*predicates)
        .values(input_cipher=None, output_cipher=None, content_expired=True)
    )
    return result.rowcount or 0


def expire_due_logs(db: Session, *, now: datetime | None = None) -> int:
    """NULL expired bodies (content_expired=True), keep metadata. Returns rows."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        count = apply_expiry(
            db,
            PromptLog.expires_at.is_not(None),
            PromptLog.expires_at < moment,
            PromptLog.content_expired.is_(False),
        )
        db.commit()
        if count:
            logger.info("promptlog retention expired %d rows", count)
        return count
    except Exception:
        db.rollback()
        logger.warning("promptlog retention failed", exc_info=True)
        return 0


#: Data category governed by the zero-retention retroactive pass.
ZERO_RETENTION_CATEGORY = "prompt_logs"


def expire_zero_retention_logs(db: Session) -> int:
    """Null bodies captured BEFORE a zero-retention policy was set.

    Capture-time suppression stops new rows, but rows written while capture
    was allowed keep their ciphers until per-row ``expires_at``. Flipping a
    scope to zero-retention must promptly expire those leftovers: any
    still-sealed row whose owner scope carries a live zero-retention policy
    for ``prompt_logs`` is expired here (metadata kept, same shape as the TTL
    pass). Idempotent (``content_expired`` flag), fail-open 0 on error.
    """
    from tollms.models.privacy import RetentionPolicy

    try:
        personal_zero = (
            select(RetentionPolicy.user_id)
            .where(RetentionPolicy.is_deleted.is_(False),
                   RetentionPolicy.zero_retention.is_(True),
                   RetentionPolicy.data_category == ZERO_RETENTION_CATEGORY,
                   RetentionPolicy.user_id.is_not(None),
                   RetentionPolicy.org_id.is_(None))
        )
        org_zero = (
            select(RetentionPolicy.org_id)
            .where(RetentionPolicy.is_deleted.is_(False),
                   RetentionPolicy.zero_retention.is_(True),
                   RetentionPolicy.data_category == ZERO_RETENTION_CATEGORY,
                   RetentionPolicy.org_id.is_not(None))
        )
        personal_hit = (
            PromptLog.user_id.is_not(None),
            PromptLog.org_id.is_(None),  # personal policies never touch org rows
            PromptLog.user_id.in_(personal_zero),
        )
        org_hit = (
            PromptLog.org_id.is_not(None),
            PromptLog.org_id.in_(org_zero),
        )
        count = apply_expiry(
            db,
            PromptLog.content_expired.is_(False),
            or_(and_(*personal_hit), and_(*org_hit)),
        )
        db.commit()
        if count:
            logger.info("promptlog zero-retention expired %d rows", count)
        return count
    except Exception:
        db.rollback()
        logger.warning("promptlog zero-retention pass failed", exc_info=True)
        return 0


def due_count(db: Session, *, now: datetime | None = None) -> int:
    """Rows past expiry still holding content (for tests/ops checks)."""
    from sqlalchemy import func

    moment = now or datetime.now(timezone.utc)
    try:
        return int(db.scalar(
            select(func.count())
            .select_from(PromptLog)
            .where(PromptLog.expires_at.is_not(None), PromptLog.expires_at < moment, PromptLog.content_expired.is_(False))
        ) or 0)
    except Exception:
        logger.warning("promptlog due-count failed", exc_info=True)
        return 0
