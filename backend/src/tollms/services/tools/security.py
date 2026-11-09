"""Tool execution security (V2 Phase 5, 5.8): egress guard + guardrail hooks.

SSRF rule: HTTP tool endpoints and MCP server URLs allow only public
http(s) targets. Literal or resolved IPs that are loopback, private,
link-local (covers the 169.254.169.254 metadata endpoint), multicast,
reserved, or unspecified are denied, as are non-http(s) schemes and
redirects landing on denied targets. An optional per-call ``allowlist``
restricts further to named hosts. Redirects are walked manually (max 3)
so every hop is re-validated — never delegate to a client that follows
redirects silently.

Residual: validation resolves the hostname and the fetch re-resolves it,
so a hostile DNS that flips answers between the two (DNS rebinding)
could steer the socket elsewhere. There is no DNS pinning available at
this layer (no custom resolver with pinned answers), so short-TTL
hostile domains are an accepted known residual; the allowlist narrows it
to named hosts when set.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import uuid
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from sqlalchemy.orm import Session

from tollms.core.exceptions import ForbiddenError

logger = logging.getLogger(__name__)

MAX_REDIRECTS = 3
MAX_OUTPUT_CHARS = 4000

_METADATA_NOTE = "metadata endpoints are never reachable from tools"

# Highest-signal secret shapes for full-length tool *output* (log/excerpt
# paths keep using deterministic.redact_text, which caps at 500 chars).
_OUTPUT_SECRET_RES = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9\-._~+/=]{8,}"),
    re.compile(r"(?i)\baws_secret_access_key['\"\s:=]+[A-Za-z0-9/+=]{16,}"),
    re.compile(r"\bsk-(?:live|test)-[A-Za-z0-9]{8,}\b"),
]


def _default_resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ForbiddenError(f"egress_blocked: cannot resolve host: {exc}") from exc
    return list({info[4][0] for info in infos})


def _ip_denied(ip: str) -> str | None:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return f"not an IP address: {ip}"
    if (addr.is_loopback or addr.is_private or addr.is_link_local
            or addr.is_multicast or addr.is_reserved
            or addr.is_unspecified):
        return f"non-public IP {ip}"
    if ip == "0.0.0.0":
        return "non-public IP 0.0.0.0"
    return None


def assert_url_allowed(url: str, *, allowlist: list[str] | None = None,
                       resolve: Callable[[str], list[str]] | None = None) -> str:
    """Validate an outbound tool/MCP URL. Returns the URL or raises 403."""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        raise ForbiddenError("egress_blocked: only http(s) URLs are allowed")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ForbiddenError("egress_blocked: URL has no host")
    if allowlist is not None and host not in {h.lower() for h in allowlist}:
        raise ForbiddenError(f"egress_blocked: host not in allowlist ({_METADATA_NOTE})")
    try:
        ipaddress.ip_address(host)
        ips = [host]
    except ValueError:
        ips = (resolve or _default_resolve)(host)
    for ip in ips:
        reason = _ip_denied(ip)
        if reason is not None:
            raise ForbiddenError(f"egress_blocked: {reason} ({_METADATA_NOTE})")
    return url


def walk_redirects(url: str, *, fetch: Callable[[str], tuple[int, dict, Any]],
                   allowlist: list[str] | None = None,
                   resolve: Callable[[str], list[str]] | None = None,
                   max_redirects: int = MAX_REDIRECTS) -> tuple[Any, str]:
    """GET-less redirect walk: every hop re-validated. Returns (body, final_url)."""
    current = assert_url_allowed(url, allowlist=allowlist, resolve=resolve)
    for _ in range(max_redirects + 1):
        status, headers, body = fetch(current)
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            current = assert_url_allowed(
                urljoin(current, headers["location"]),
                allowlist=allowlist, resolve=resolve)
            continue
        return body, current
    raise ForbiddenError("egress_blocked: too many redirects")


def pre_tool_guardrails(db: Session, *, user_id: uuid.UUID | None,
                        org_id: uuid.UUID | None, text: str,
                        endpoint: str = "tool_invoke") -> None:
    """Pre-execution guardrail gate. Blocks raise; engine errors fail open."""
    try:
        from tollms.services.guardrails import enforcement as guardrail_engine

        guardrail_engine.check_pre_sync(
            db, text=text[:32000], user_id=user_id, org_id=org_id,
            source="tool", endpoint=endpoint,
            request_id=f"tool_{uuid.uuid4().hex[:12]}")
    except ForbiddenError:
        raise
    except Exception:
        logger.warning("tools: guardrail pre failed (fail-open)", exc_info=True)


def post_tool_guardrails(db: Session, *, user_id: uuid.UUID | None,
                         org_id: uuid.UUID | None, text: str,
                         endpoint: str = "tool_invoke") -> None:
    """Post-execution audit hook. Never raises, never blocks delivery."""
    try:
        from tollms.services.guardrails import enforcement as guardrail_engine

        guardrail_engine.record_post_sync(
            db, text=text[:32000], user_id=user_id, org_id=org_id,
            source="tool", endpoint=endpoint,
            request_id=f"tool_{uuid.uuid4().hex[:12]}")
    except Exception:
        logger.warning("tools: guardrail post failed (audit-only)", exc_info=True)


def sanitize_output(output: Any, *, max_chars: int = MAX_OUTPUT_CHARS) -> str:
    """Cap + redact tool output. Secret shapes become [redacted-secret]."""
    text = output if isinstance(output, str) else str(output or "")
    text = text[:max_chars]
    for pattern in _OUTPUT_SECRET_RES:
        try:
            text = pattern.sub("[redacted-secret]", text)
        except Exception:
            logger.warning("tools: output redaction failed", exc_info=True)
    return text
