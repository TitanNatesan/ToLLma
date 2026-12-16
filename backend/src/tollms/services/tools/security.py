"""Tool execution security (V2 Phase 5, 5.8): egress guard + guardrail hooks.

SSRF rule: HTTP tool endpoints and MCP server URLs allow only public
http(s) targets. Literal or resolved IPs that are loopback, private,
link-local (covers the 169.254.169.254 metadata endpoint), multicast,
reserved, or unspecified are denied, as are non-http(s) schemes and
redirects landing on denied targets. An optional per-call ``allowlist``
restricts further to named hosts. Redirects are walked manually (max 3)
so every hop is re-validated — never delegate to a client that follows
redirects silently.

DNS rebinding: every validated hostname→IPs answer is pinned for the
request duration (``pinned_dns`` scopes ``socket.getaddrinfo``), so the
fetch dials only the validated answer set — a hostile DNS that flips
answers mid-request cannot steer the socket. Pinning covers the full
validated set (failover across answers preserved), keeps SNI/Host
untouched (no cert breakage), and re-resolves per request (no stale TTL).
The ``pinned_dns`` patch is process-global while held: concurrent
requests for *other* hosts fall through to real DNS, and overlapping pins
for the same host each held validated-public answers, so the worst case
dials a validated-public IP. The allowlist still narrows to named hosts.
"""

from __future__ import annotations

import contextlib
import ipaddress
import logging
import re
import socket
import threading
import uuid
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from sqlalchemy.orm import Session

from tollms.core.egress import is_public_ip
from tollms.core.exceptions import ForbiddenError

logger = logging.getLogger(__name__)

MAX_REDIRECTS = 3
MAX_OUTPUT_CHARS = 4000

# Process-global getaddrinfo patch gate: pin+fetch stays atomic per request
# so concurrent requests for other hosts cannot interleave a restore between
# our validate and our fetch (rebinding window). Held across the fetch body.
_PIN_LOCK = threading.Lock()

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


def _parse_ip_literal(host: str) -> ipaddress._BaseAddress | None:
    """Standard IPs plus legacy/encoded numeric IPv4 (decimal/hex/octal)."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    if not host or any(c not in "0123456789abcdefABCDEFxX." for c in host):
        return None
    try:
        return ipaddress.IPv4Address(socket.inet_aton(host))
    except (OSError, ValueError):
        return None


def _ip_denied(ip: str) -> str | None:
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        return f"not an IP address: {ip}"
    if not is_public_ip(ip):
        return f"non-public IP {ip}"
    return None


@contextlib.contextmanager
def pinned_dns(pins: dict[str, list[str]]):
    """Scope ``socket.getaddrinfo`` to validated answers (rebinding guard).

    Pinned hosts resolve to exactly their validated IP set; every other
    host falls through to real DNS. Yields the pins. Restores on exit.

    The module lock is held for the whole scope so the validate→fetch atom
    survives concurrent requests: the patch is process-global while held.
    IPv6 answers use the 4-tuple sockaddr form ``(ip, port, flow, scope)``.
    """
    real = socket.getaddrinfo
    table = {h.lower(): list(ips) for h, ips in pins.items()}

    def _patched(host, port, *args, **kwargs):  # type: ignore[no-untyped-def]
        hit = table.get((host or "").lower())
        if hit is None:
            return real(host, port, *args, **kwargs)
        out = []
        for ip in hit:
            if ":" in ip:
                out.append((socket.AF_INET6, socket.SOCK_STREAM,
                            socket.IPPROTO_TCP, "", (ip, port, 0, 0)))
            else:
                out.append((socket.AF_INET, socket.SOCK_STREAM,
                            socket.IPPROTO_TCP, "", (ip, port)))
        return out

    _PIN_LOCK.acquire()
    socket.getaddrinfo = _patched  # type: ignore[method-assign]
    try:
        yield dict(table)
    finally:
        socket.getaddrinfo = real  # type: ignore[method-assign]
        _PIN_LOCK.release()


def assert_url_allowed(url: str, *, allowlist: list[str] | None = None,
                       resolve: Callable[[str], list[str]] | None = None,
                       _pins: dict[str, list[str]] | None = None) -> str:
    """Validate an outbound tool/MCP URL. Returns the URL or raises 403."""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        raise ForbiddenError("egress_blocked: only http(s) URLs are allowed")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ForbiddenError("egress_blocked: URL has no host")
    if allowlist is not None and host not in {h.lower() for h in allowlist}:
        raise ForbiddenError(f"egress_blocked: host not in allowlist ({_METADATA_NOTE})")
    literal = _parse_ip_literal(host)
    if literal is not None:
        ips = [str(literal)]
    else:
        ips = (resolve or _default_resolve)(host)
    if _pins is not None:
        _pins[host] = list(ips)
    for ip in ips:
        reason = _ip_denied(ip)
        if reason is not None:
            raise ForbiddenError(f"egress_blocked: {reason} ({_METADATA_NOTE})")
    return url


def walk_redirects(url: str, *, fetch: Callable[[str], tuple[int, dict, Any]],
                   allowlist: list[str] | None = None,
                   resolve: Callable[[str], list[str]] | None = None,
                   max_redirects: int = MAX_REDIRECTS) -> tuple[Any, str]:
    """GET-less redirect walk: every hop re-validated. Returns (body, final_url).

    DNS is always pinned: each hop's validated answers pin
    ``socket.getaddrinfo`` around that hop's fetch (module lock held for the
    fetch body), closing the validate-to-fetch rebinding gap without
    touching SNI/Host. No opt-out — unpinned fetches re-open rebinding.
    """
    pins: dict[str, list[str]] = {}
    current = assert_url_allowed(url, allowlist=allowlist, resolve=resolve,
                                 _pins=pins)
    for _ in range(max_redirects + 1):
        with pinned_dns(pins):
            status, headers, body = fetch(current)
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            current = assert_url_allowed(
                urljoin(current, headers["location"]),
                allowlist=allowlist, resolve=resolve, _pins=pins)
            continue
        return body, current
    raise ForbiddenError("egress_blocked: too many redirects")


def pre_tool_guardrails(db: Session, *, user_id: uuid.UUID | None,
                        org_id: uuid.UUID | None, text: str,
                        endpoint: str = "tool_invoke",
                        agent_version_id: uuid.UUID | None = None) -> None:
    """Pre-execution guardrail gate. Blocks raise; engine errors fail open."""
    try:
        from tollms.services.guardrails import enforcement as guardrail_engine

        guardrail_engine.check_pre_sync(
            db, text=text[:32000], user_id=user_id, org_id=org_id,
            source="tool", endpoint=endpoint,
            agent_version_id=agent_version_id,
            request_id=f"tool_{uuid.uuid4().hex[:12]}")
    except ForbiddenError:
        raise
    except Exception:
        logger.warning("tools: guardrail pre failed (fail-open)", exc_info=True)


def post_tool_guardrails(db: Session, *, user_id: uuid.UUID | None,
                         org_id: uuid.UUID | None, text: str,
                         endpoint: str = "tool_invoke",
                         agent_version_id: uuid.UUID | None = None) -> None:
    """Post-execution audit hook. Never raises, never blocks delivery."""
    try:
        from tollms.services.guardrails import enforcement as guardrail_engine

        guardrail_engine.record_post_sync(
            db, text=text[:32000], user_id=user_id, org_id=org_id,
            source="tool", endpoint=endpoint,
            agent_version_id=agent_version_id,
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
