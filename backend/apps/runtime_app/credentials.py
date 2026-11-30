"""Credential seam (provider-runtime side). No new decrypt code, no material logging.

``CredentialProvider`` is the protocol every credential touch routes through.
same-process ships one implementation — ``LocalCredentialProvider`` — which
resolves ``provider:<uuid>`` refs against the provider row READ-ONLY via the
canonical ``services.provider_health.decrypted_credentials`` path
(same decrypt, same Fernet KEK; nothing reimplemented).

Every touch is audit-logged with purpose only (mirrors ``SecretAccessEvent``
semantics: no material, no args, ref value redacted like key material per
INTER_SERVICE_CONTRACTS.md §17). Durable rows are a REQUEST (platform-owned table;
provider-runtime must not write — see report).

CUTOVER: broker mint/redeem (``vault:s3-cred:*``, ADR-11 APPROVED 2026-11-26)
is implemented below as ``BrokerCredentialProvider``. ``LocalCredentialProvider``
remains the same-process default until gateway pass-through wiring (C-02) lands; then
provider-runtime stops reading the provider row entirely and Local is deleted.
"""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from tollms.core.exceptions import (
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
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
    """same-process resolution. Read-only; zero new decrypt code."""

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


BROKER_REF_PREFIX = "vault:s3-cred:"
REDEEM_PATH = "/internal/v1/credential/redeem"
REDEEM_TIMEOUT_SECONDS = 5.0


class BrokerCredentialProvider:
    """ADR-11 broker redeem (APPROVED 2026-11-26). Single-use 60s refs minted
    by platform: redeem once, decrypt via the canonical path, zero temps after use.

    Primary path is platform HTTP (`PLATFORM_BASE_URL` + shared
    service token); when the env is unset it falls back to a same-process
    import of the mint store
    (# SEAM: same Valkey, no HTTP cut yet). Double-redeem (or expired
    or unknown ref) => NotFoundError (404/410 upstream); a ref bound to
    another request_id => ForbiddenError. Material is never logged.
    """

    def __init__(
        self, session_factory=None, *, manager=None, platform_base_url=None,
        service_token=None, http_client=None,
    ) -> None:
        self._sessions = session_factory  # lazy default: tollms.db.session.SessionLocal
        self._manager = manager  # lazy default: cache get_manager()
        if platform_base_url is None:
            platform_base_url = (
                os.environ.get("PLATFORM_BASE_URL", "")
                or os.environ.get("PLATFORM_WORKSPACE_BASE_URL", "")
            )
        self._platform_base_url = (platform_base_url or "").rstrip("/")
        if service_token is None:
            service_token = os.environ.get("INTERNAL_SERVICE_TOKEN", "")
        self._service_token = service_token
        self._http_client = http_client  # test seam (httpx.AsyncClient-like)

    def _sessions_factory(self):
        if self._sessions is not None:
            return self._sessions
        from tollms.db.session import SessionLocal

        return SessionLocal

    async def resolve(self, ref: CredentialRef, *, request_id: str, purpose: str) -> ResolvedCredentials:
        raw = (ref.ref or "").strip()
        if not raw.startswith(BROKER_REF_PREFIX):
            raise ValidationError(
                f"unsupported credential ref (broker form is '{BROKER_REF_PREFIX}<rand>')"
            )
        expires_at = ref.expires_at
        if expires_at is not None:
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= datetime.now(timezone.utc):
                raise NotFoundError("credential ref expired")
        if self._platform_base_url:
            return await self._resolve_via_http(raw, request_id=request_id, purpose=purpose)
        return await self._resolve_same_process(raw, request_id=request_id, purpose=purpose)

    async def _resolve_via_http(
        self, raw: str, *, request_id: str, purpose: str,
    ) -> ResolvedCredentials:
        """CUTOVER path: redeem against the platform redeem endpoint (server enforces
        single-use atomically + request binding; second use => 404/410)."""
        import httpx

        client = self._http_client
        owned = False
        if client is None:
            client = httpx.AsyncClient(timeout=REDEEM_TIMEOUT_SECONDS)
            owned = True
        try:
            try:
                response = await client.post(
                    f"{self._platform_base_url}{REDEEM_PATH}",
                    json={"credential_ref": raw, "request_id": request_id,
                          "purpose": purpose},
                    headers={"Authorization": f"Bearer {self._service_token}"},
                )
            except Exception as exc:
                raise ServiceUnavailableError(f"credential redeem unreachable: {exc}") from None
            if response.status_code in (404, 410):
                raise NotFoundError("credential ref unknown, expired, or already redeemed")
            if response.status_code == 403:
                raise ForbiddenError("credential redeem denied")
            if response.status_code != 200:
                raise ServiceUnavailableError(
                    f"credential redeem failed (status {response.status_code})"
                )
            data = response.json()
        finally:
            if owned:
                await client.aclose()
        try:
            material = dict(data["credentials"])
            provider_type = str(data["provider_type"])
            provider_id = str(data.get("provider_id") or "")
        except (KeyError, TypeError, ValueError):
            raise ServiceUnavailableError("credential redeem returned a bad payload") from None
        del data
        audit_credential_access(
            request_id=request_id, purpose=purpose,
            provider_type=provider_type, source="broker-http",
        )
        resolved = ResolvedCredentials(
            credentials=material, provider_type=provider_type,
            provider_id=provider_id or None,
        )
        del material
        return resolved

    async def _resolve_same_process(
        self, raw: str, *, request_id: str, purpose: str,
    ) -> ResolvedCredentials:
        """# SEAM: same-process import of the platform mint store (same Valkey,
        no HTTP cut yet). CUTOVER: delete this method; HTTP path only."""
        from tollms.api.keys.internal import consume_credential_ref

        from tollms.models.provider import Provider

        entry = await consume_credential_ref(raw, manager=self._manager)
        if entry is None:
            raise NotFoundError("credential ref unknown, expired, or already redeemed")
        if entry.get("request_id") != request_id:
            del entry
            raise ForbiddenError("credential ref bound to a different request")
        try:
            provider_id = uuid.UUID(str(entry.get("provider_id")))
        except ValueError:
            raise ValidationError("malformed credential binding") from None
        finally:
            del entry
        db = self._sessions_factory()()
        try:
            provider = db.get(Provider, provider_id)  # read-only: no add/commit
            if provider is None or provider.is_deleted:
                raise NotFoundError(f"provider {provider_id} not found")
            material = _canonical_decrypt(provider)  # THE existing decrypt path
            provider_type = provider.provider_type.value
        finally:
            db.close()
        audit_credential_access(
            request_id=request_id, purpose=purpose,
            provider_type=provider_type, source="broker",
        )
        resolved = ResolvedCredentials(
            credentials=material, provider_type=provider_type,
            provider_id=str(provider_id),
        )
        del material
        return resolved
