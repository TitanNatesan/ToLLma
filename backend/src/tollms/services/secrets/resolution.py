"""Executor-only secret resolution (V2 Phase 5, 5.7).

The tool runtime resolves secret *material* here — never through the
metadata endpoints in ``api/agents`` (those are read-metadata/write-material
only). Plaintext lives in memory for the single call and is dropped; every
resolution appends a ``secret_access_events`` row carrying purpose only
(no material, no args, ever). Callers must never log or persist the return.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.core import crypto
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.secrets import Secret, SecretAccessEvent, SecretVersion

logger = logging.getLogger(__name__)


def _decrypt_material(blob: str) -> str:
    """Decrypt one version blob to its material string. Any failure —
    undecryptable blob, malformed JSON, missing/empty material — raises a
    generic ValidationError so no material or cipher detail leaks."""
    try:
        payload = json.loads(crypto.decrypt(blob))
    except Exception as exc:
        raise ValidationError("secret material is unreadable") from exc
    material = payload.get("material") if isinstance(payload, dict) else None
    if not material:
        raise ValidationError("secret material is unreadable")
    return material


def _audit(db: Session, secret: Secret, *,
           actor_user_id: uuid.UUID | None, purpose: dict) -> None:
    db.add(SecretAccessEvent(secret_id=secret.id,
                             actor_user_id=actor_user_id,
                             purpose=dict(purpose)))


def masked_hint(material: str) -> str:
    """Last-4 hint. Only for non-API diagnostics; metadata reads expose the
    fixed ``'****'`` sentinel instead (never derived from live material)."""
    return crypto.mask(material)


def assert_secret_scope(secret: Secret, *,
                        owner_user_id: uuid.UUID | None,
                        owner_org_id: uuid.UUID | None) -> None:
    """Defense-in-depth: a secret may only back a tool/server in its own
    owner scope (personal binds personal, org binds same-org). Mismatches
    are a 404-oracle, never a leak."""
    if secret.owner_user_id is not None:
        if owner_user_id is not None and secret.owner_user_id == owner_user_id:
            return
    elif secret.owner_org_id is not None:
        if owner_org_id is not None and secret.owner_org_id == owner_org_id:
            return
    raise NotFoundError("secret not found")


def append_secret_version(db: Session, secret: Secret, *, version_no: int,
                          encrypted_blob: str, kek_id: str,
                          created_by: uuid.UUID) -> SecretVersion:
    """Construct + ``db.add`` a SecretVersion row. Add-only: no flush/commit.

    Callers keep version_no computation (literal 1 or max+1), encryption,
    current-KID selection, and flush/commit/audit/pointer updates at the
    call site — KEK handling stays with the caller.
    """
    version = SecretVersion(secret_id=secret.id, version_no=version_no,
                            encrypted_blob=encrypted_blob, kek_id=kek_id,
                            created_by=created_by)
    db.add(version)
    return version


def _reencrypt_version(db: Session, secret: Secret, material: str,
                       actor_user_id: uuid.UUID | None) -> None:
    """Append a same-material version sealed under the current KEK.

    SecretVersion rows are IMMUTABLE (no UPDATE): lazy re-encryption is a
    rotation-shaped insert + pointer bump, audited as action=reencrypt
    (no material, no args, ever).
    """
    max_no = db.scalar(select(func.max(SecretVersion.version_no)).where(
        SecretVersion.secret_id == secret.id)) or 0
    append_secret_version(
        db, secret, version_no=max_no + 1,
        encrypted_blob=crypto.encrypt(json.dumps({"material": material})),
        kek_id=crypto.current_kid(),
        created_by=actor_user_id or secret.created_by)
    secret.current_version_no = max_no + 1
    secret.rotated_at = datetime.now(timezone.utc)
    _audit(db, secret, actor_user_id=actor_user_id,
           purpose={"action": "reencrypt"})
    logger.info("secret re-encrypted under current KEK (id=%s version=%s)",
                secret.id, secret.current_version_no)


def resolve_secret_material(db: Session, *, secret_id: uuid.UUID,
                            actor_user_id: uuid.UUID | None,
                            purpose: dict,
                            reencrypt_stale: bool = False) -> str:
    """Decrypt the live version in memory + audit the read.

    Executor-only: the plaintext must be used for the single outbound call
    and dropped — never persisted, logged, or embedded in rows or spans.

    `reencrypt_stale` (default False: reads stay pure) additionally reseals
    a non-current-KEK blob under the current KEK via a rotation-shaped
    insert + pointer bump (audited, no material logged).
    """
    secret = db.get(Secret, secret_id)
    if secret is None or secret.is_deleted:
        raise NotFoundError("secret not found")
    version = db.scalar(select(SecretVersion).where(
        SecretVersion.secret_id == secret.id,
        SecretVersion.version_no == secret.current_version_no))
    if version is None:
        raise NotFoundError("secret version not found")
    material = _decrypt_material(version.encrypted_blob)
    if reencrypt_stale and crypto.needs_reencrypt(version.encrypted_blob):
        _reencrypt_version(db, secret, material, actor_user_id)
    _audit(db, secret, actor_user_id=actor_user_id, purpose=purpose)
    db.commit()
    logger.info("secret resolved (id=%s action=%s)", secret.id,
                purpose.get("action"))
    return material


def rotate_secret_material(db: Session, *, secret_id: uuid.UUID,
                           material: str,
                           actor_user_id: uuid.UUID | None) -> dict:
    """Append an immutable version + move the pointer. Returns metadata only."""
    if not material:
        raise ValidationError("material is required")
    secret = db.get(Secret, secret_id)
    if secret is None or secret.is_deleted:
        raise NotFoundError("secret not found")
    max_no = db.scalar(select(func.max(SecretVersion.version_no)).where(
        SecretVersion.secret_id == secret.id)) or 0
    append_secret_version(
        db, secret, version_no=max_no + 1,
        encrypted_blob=crypto.encrypt(json.dumps({"material": material})),
        kek_id=crypto.current_kid(),
        created_by=actor_user_id or secret.created_by)
    secret.current_version_no = max_no + 1
    secret.rotated_at = datetime.now(timezone.utc)
    _audit(db, secret, actor_user_id=actor_user_id,
           purpose={"action": "rotate"})
    db.commit()
    db.refresh(secret)
    logger.info("secret rotated (id=%s version=%s)", secret.id,
                secret.current_version_no)
    return {
        "id": secret.id, "name": secret.name, "kind": secret.kind,
        "current_version_no": secret.current_version_no,
        "rotated_at": secret.rotated_at,
        "masked_hint": "****",
    }
