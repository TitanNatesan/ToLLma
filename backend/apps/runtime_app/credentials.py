"""Credential seam (S2 side). No new decrypt code, no material logging.

``CredentialProvider`` is the protocol every credential touch routes through.
Stage 1 ships one implementation — ``LocalCredentialProvider`` — which
resolves ``provider:<uuid>`` refs against the provider row READ-ONLY via the
canonical ``services.provider_health.decrypted_credentials`` path
(same decrypt, same Fernet KEK; nothing reimplemented).

Every touch is audit-logged with purpose only (mirrors ``SecretAccessEvent``
semantics: no material, no args, ref value redacted like key material per
INTER_SERVICE_CONTRACTS.md §17). Durable rows are a REQUEST (S3-owned table;
S2 must not write — see report).

CUTOVER: broker mint/redeem (``vault:s3-cred:*``, ADR-11) is BLOCKED on human
approval. When approved, add a ``BrokerCredentialProvider`` implementing this
protocol; ``LocalCredentialProvider`` is deleted and S2 stops reading the
provider row entirely.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Protocol

from tollms.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from tollms.services.provider_health import decrypted_credentials as _canonical_decrypt

from apps.runtime_app.schemas import CredentialRef

logger = logging.getLogger(__name__)

LOCAL_REF_PREFIX = "provider:"


@dataclass
class ResolvedCredentials:
    """In-memory only. Dropped after the request; never persisted/logged."""

    credentials: dict
    provider_type: str  # ProviderType.value, e.g. "OPENAI"
    provider_id: str | None = None


class CredentialProvider(Protocol):
    """Resolve one credential ref for one request. Plaintext never escapes."""

    async def resolve(self, ref: CredentialRef, *, request_id: str, purpose: str) -> ResolvedCredentials:
        ...


def audit_credential_access(
    *, request_id: str, purpose: str, provider_type: str | None, source: str,
) -> None:
    """Purpose-only audit line. Never carries material, args, or ref values."""
    logger.info(
        "credential.access request_id=%s purpose=%s provider_type=%s source=%s",
        request_id, purpose, provider_type or "unknown", source,
    )


class LocalCredentialProvider:
    """Stage-1 same-process resolution. Read-only; zero new decrypt code."""

    def __init__(self, session_factory=None) -> None:
        self._sessions = session_factory  # lazy default: tollms.db.session.SessionLocal

    def _sessions_factory(self):
        if self._sessions is not None:
            return self._sessions
        from tollms.db.session import SessionLocal

        return SessionLocal

    async def resolve(self, ref: CredentialRef, *, request_id: str, purpose: str) -> ResolvedCredentials:
        from tollms.models.provider import Provider

        raw = (ref.ref or "").strip()
        if not raw.startswith(LOCAL_REF_PREFIX):
            raise ValidationError(
                f"unsupported credential ref (local form is '{LOCAL_REF_PREFIX}<uuid>')"
            )
        try:
            provider_id = uuid.UUID(raw[len(LOCAL_REF_PREFIX):])
        except ValueError:
            raise ValidationError("malformed credential ref") from None
        db = self._sessions_factory()()
        try:
            provider = db.get(Provider, provider_id)  # read-only: no add/commit
            if provider is None or provider.is_deleted:
                raise NotFoundError(f"provider {provider_id} not found")
            credentials = _canonical_decrypt(provider)  # THE existing decrypt path
            provider_type = provider.provider_type.value
        finally:
            db.close()
        audit_credential_access(
            request_id=request_id, purpose=purpose,
            provider_type=provider_type, source="local",
        )
        return ResolvedCredentials(
            credentials=credentials, provider_type=provider_type,
            provider_id=str(provider_id),
        )
