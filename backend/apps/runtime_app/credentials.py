"""Credential seam (provider-runtime side). No new decrypt code, no material logging.

``CredentialProvider`` is the protocol every credential touch routes through.
HTTP-only since the broker cutover (REQ-P0-01): ``LocalCredentialProvider``
resolves ``provider:<uuid>`` refs via HTTP
``POST /internal/v1/credential/resolve`` and ``BrokerCredentialProvider``
redeems ``vault:s3-cred:*`` refs via HTTP
``POST /internal/v1/credential/redeem`` (ADR-11 APPROVED 2026-11-26),
both requiring ``PLATFORM_BASE_URL`` (or
``PLATFORM_WORKSPACE_BASE_URL``). The providers-table read and canonical
decrypt live platform-side — provider-runtime opens no DB connections at
all. ``LocalCredentialProvider`` remains as a constructor-compatible test
seam only. Rollback: restore the previous same-process credential resolution.

Every touch is audit-logged with purpose only (mirrors ``SecretAccessEvent``
semantics: no material, no args, ref value redacted like key material per
INTER_SERVICE_CONTRACTS.md §17). Durable rows belong in a platform-owned
table; provider-runtime must not write them.
"""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from tollms import __version__ as SERVICE_VERSION
from tollms.core.sanitize import sanitize_validation_message
from tollms.core.exceptions import (
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from apps.runtime_app.schemas import CredentialRef

logger = logging.getLogger(__name__)

LOCAL_REF_PREFIX = "provider:"
RESOLVE_PATH = "/internal/v1/credential/resolve"
SERVICE_NAME = "provider-runtime"  # N-01 caller identity (platform allow-lists this)
RESOLVE_TIMEOUT_SECONDS = 5.0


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
    """``provider:<uuid>`` resolution through the platform seam (BE-09, HTTP-only).

    HTTP ``POST /internal/v1/credential/resolve`` (``PLATFORM_BASE_URL`` or
    ``PLATFORM_WORKSPACE_BASE_URL`` required, fail-closed 503 when unset) —
    the providers-table read and decrypt stay platform-side. Fail-closed on
    seam failure, mirroring the broker status mapping (404/410 -> NotFound,
    403 -> Forbidden, else ServiceUnavailable); never logs material.
    """

    def __init__(
        self, session_factory=None, *, platform_base_url=None,
        service_token=None, http_client=None,
    ) -> None:
        self._sessions = session_factory  # retained for constructor compat (test seam); unused, no DB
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

    async def resolve(self, ref: CredentialRef, *, request_id: str, purpose: str) -> ResolvedCredentials:
        raw = (ref.ref or "").strip()
        if not raw.startswith(LOCAL_REF_PREFIX):
            raise ValidationError(
                f"unsupported credential ref (local form is '{LOCAL_REF_PREFIX}<uuid>')"
            )
        try:
            provider_id = uuid.UUID(raw[len(LOCAL_REF_PREFIX):])
        except ValueError:
            raise ValidationError("malformed credential ref") from None
        if not self._platform_base_url:
            raise ServiceUnavailableError(
                "credential platform base URL not configured (HTTP-only cutover)"
            )
        return await self._resolve_via_http(
            provider_id, request_id=request_id, purpose=purpose,
        )

    async def _resolve_via_http(
        self, provider_id: uuid.UUID, *, request_id: str, purpose: str,
    ) -> ResolvedCredentials:
        """CUTOVER path: resolve against the platform resolve endpoint."""
        import httpx

        client = self._http_client
        owned = False
        if client is None:
            client = httpx.AsyncClient(timeout=RESOLVE_TIMEOUT_SECONDS)
            owned = True
        try:
            try:
                response = await client.post(
                    f"{self._platform_base_url}{RESOLVE_PATH}",
                    json={"provider_id": str(provider_id), "request_id": request_id,
                          "purpose": purpose},
                    headers={
                        "Authorization": f"Bearer {self._service_token}",
                        "X-Service-Name": SERVICE_NAME,
                        "X-Service-Version": SERVICE_VERSION,
                        "X-Request-ID": request_id,
                        "X-Deadline-Ms": str(int(RESOLVE_TIMEOUT_SECONDS * 1000)),
                    },
                )
            except Exception as exc:
                detail = sanitize_validation_message(str(exc)) or type(exc).__name__
                raise ServiceUnavailableError(f"credential resolve unreachable: {detail}") from None
            if response.status_code in (404, 410):
                raise NotFoundError(f"provider {provider_id} not found")
            if response.status_code == 403:
                raise ForbiddenError("credential resolve denied")
            if response.status_code != 200:
                raise ServiceUnavailableError(
                    f"credential resolve failed (status {response.status_code})"
                )
            try:
                data = response.json()
            except ValueError:
                raise ServiceUnavailableError("credential resolve returned a bad payload") from None
        finally:
            if owned:
                await client.aclose()
        try:
            material = dict(data["credentials"])
            provider_type = str(data["provider_type"])
            resolved_id = str(data.get("provider_id") or provider_id)
        except (KeyError, TypeError, ValueError):
            raise ServiceUnavailableError("credential resolve returned a bad payload") from None
        del data
        audit_credential_access(
            request_id=request_id, purpose=purpose,
            provider_type=provider_type, source="local-http",
        )
        resolved = ResolvedCredentials(
            credentials=material, provider_type=provider_type,
            provider_id=resolved_id,
        )
        del material
        return resolved


BROKER_REF_PREFIX = "vault:s3-cred:"
REDEEM_PATH = "/internal/v1/credential/redeem"
REDEEM_TIMEOUT_SECONDS = 5.0


class BrokerCredentialProvider:
    """ADR-11 broker redeem (APPROVED 2026-11-26). Single-use 60s refs minted
    by platform: redeem once, decrypt via the canonical path, zero temps after use.

    HTTP-only since the broker cutover (REQ-P0-01): platform HTTP
    (`PLATFORM_BASE_URL` + shared service token, required, fail-closed 503
    when unset). Double-redeem (or expired or unknown ref) => NotFoundError
    (404/410 upstream); a ref bound to another request_id => ForbiddenError.
    Material is never logged.
    """

    def __init__(
        self, session_factory=None, *, manager=None, platform_base_url=None,
        service_token=None, http_client=None,
    ) -> None:
        self._sessions = session_factory  # retained for constructor compat (test seam); unused, no DB
        self._manager = manager  # retained for constructor compat (test seam); unused, HTTP-only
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
        if not self._platform_base_url:
            raise ServiceUnavailableError(
                "credential platform base URL not configured (HTTP-only cutover)"
            )
        return await self._resolve_via_http(raw, request_id=request_id, purpose=purpose)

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
                    headers={
                        "Authorization": f"Bearer {self._service_token}",
                        "X-Service-Name": SERVICE_NAME,
                        "X-Service-Version": SERVICE_VERSION,
                        "X-Request-ID": request_id,
                        "X-Deadline-Ms": str(int(REDEEM_TIMEOUT_SECONDS * 1000)),
                    },
                )
            except Exception as exc:
                detail = sanitize_validation_message(str(exc)) or type(exc).__name__
                raise ServiceUnavailableError(f"credential redeem unreachable: {detail}") from None
            if response.status_code in (404, 410):
                raise NotFoundError("credential ref unknown, expired, or already redeemed")
            if response.status_code == 403:
                raise ForbiddenError("credential redeem denied")
            if response.status_code != 200:
                raise ServiceUnavailableError(
                    f"credential redeem failed (status {response.status_code})"
                )
            try:
                data = response.json()
            except ValueError:
                raise ServiceUnavailableError("credential redeem returned a bad payload") from None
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


class CredentialProviderRouter:
    """Dispatch by ref form: broker redeem for ``vault:s3-cred:*``, else local resolve."""

    def __init__(
        self,
        local: CredentialProvider | None = None,
        broker: CredentialProvider | None = None,
    ) -> None:
        self._local = local if local is not None else LocalCredentialProvider()
        self._broker = broker if broker is not None else BrokerCredentialProvider()

    async def resolve(self, ref: CredentialRef, *, request_id: str, purpose: str) -> ResolvedCredentials:
        raw = (ref.ref or "").strip()
        provider = self._broker if raw.startswith(BROKER_REF_PREFIX) else self._local
        return await provider.resolve(ref, request_id=request_id, purpose=purpose)
