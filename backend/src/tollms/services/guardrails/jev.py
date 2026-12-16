"""Jev evaluator: configurable base_url + key, POST {base}/evaluate.

Never fabricate model access: validation probes /health (else /models) per
the deployment's own config, and reports what the server says.
"""

import ipaddress
import logging
import socket
import time
from typing import Any
from urllib.parse import urlsplit

import httpx  # noqa: F401 - kept so tests can monkeypatch module.httpx.AsyncClient

from tollms.core.egress import is_public_ip
from tollms.services.clients.transport import pooled_client

logger = logging.getLogger(__name__)

_BLOCKED_HOST_SUFFIXES = (
    ".localhost", ".local", ".internal", ".lan", ".localdomain", ".invalid",
)
RESOLVE_TIMEOUT_SECONDS = 5.0


def _parse_ip_literal(host: str) -> ipaddress._BaseAddress | None:
    """Parse standard IPs plus legacy/encoded numeric IPv4 spellings.

    Handles ``2130706433`` (decimal), ``0x7f000001``, ``017700000001`` and
    shorthand ``127.1`` — libc passes all of them to 127.0.0.1 on connect.
    """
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


def _ip_denied(ip: ipaddress._BaseAddress) -> bool:
    return not is_public_ip(ip)


def _resolve_and_check(host: str) -> str | None:
    """Resolve a hostname and deny if ANY A/AAAA answer is non-public."""
    old_timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(RESOLVE_TIMEOUT_SECONDS)
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return "base_url host does not resolve"
    finally:
        socket.setdefaulttimeout(old_timeout)
    if not infos:
        return "base_url host does not resolve"
    for info in infos:
        try:
            raw_ip = str(info[4][0]).split("%", 1)[0]
            ip = ipaddress.ip_address(raw_ip)
        except (IndexError, TypeError, ValueError):
            return "base_url host does not resolve"
        if _ip_denied(ip):
            return "base_url host is not allowed"
    return None


def base_url_error(raw: object) -> str | None:
    """Allowlist for user-supplied evaluator hosts. Returns None when the
    URL is safe to contact, otherwise a short denial reason.

    Only http(s) URLs pass. Embedded credentials are refused. Literal IPs
    (including encoded/decimal/hex/octal IPv4 forms) must be globally
    routable. Hostnames reject localhost/.local/.internal suffixes and are
    DNS-resolved before EVERY validate/evaluate call: any private, loopback,
    link-local/metadata, multicast, reserved or unspecified answer denies
    (fail-closed on resolution errors).

    Callers must check this BEFORE attaching the user's api_key to any
    outbound Authorization header — no request leaves for denied hosts.
    """
    if not raw or not str(raw).strip():
        return "base_url is required"
    try:
        parts = urlsplit(str(raw).strip())
    except Exception:
        return "base_url is not a valid URL"
    if parts.scheme not in ("http", "https"):
        return "base_url must be http(s)"
    if parts.username is not None or parts.password is not None or "@" in (parts.netloc or ""):
        return "base_url must not embed credentials"
    try:
        _ = parts.port
    except ValueError:
        return "base_url has an invalid port"
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        return "base_url must include a host"
    if host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return "base_url host is not allowed"
    literal = _parse_ip_literal(host)
    if literal is not None:
        if _ip_denied(literal):
            return "base_url host is not allowed"
        return None
    resolved = _resolve_and_check(host)
    if resolved is not None:
        return resolved
    return None


def field_errors(config: dict[str, Any] | None) -> list[str]:
    """Static config check (base_url + api_key present). No network use."""
    errors: list[str] = []
    if not isinstance(config, dict):
        return ["configuration object required"]
    if not (config.get("base_url") or "").strip():
        errors.append("base_url is required")
    if not (config.get("api_key") or "").strip():
        errors.append("api_key is required")
    return errors


def _headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"}


async def validate(config: dict[str, Any] | None,
                   timeout_s: float = 10.0) -> tuple[bool, str, float]:
    """Live check: {base}/health, falling back to {base}/models. Never logs keys."""
    errors = field_errors(config)
    if errors:
        return False, "; ".join(errors), 0.0
    denied = base_url_error(config.get("base_url"))
    if denied:
        return False, denied, 0.0
    base = str(config["base_url"]).rstrip("/")
    started = time.monotonic()
    try:
        client = pooled_client()
        response = await client.get(f"{base}/health", headers=_headers(config["api_key"]), timeout=timeout_s)
        if response.status_code == 404:
            response = await client.get(f"{base}/models", headers=_headers(config["api_key"]), timeout=timeout_s)
        latency_ms = (time.monotonic() - started) * 1000
        if response.status_code == 200:
            return True, "jev endpoint reachable", latency_ms
        if response.status_code in (401, 403):
            return False, "jev rejected the api key", latency_ms
        return False, f"jev health check returned {response.status_code}", latency_ms
    except Exception as exc:
        logger.warning("jev validate failed", exc_info=True)
        return False, f"{type(exc).__name__}: request failed", (time.monotonic() - started) * 1000


async def evaluate(text: str, config: dict[str, Any],
                   categories: list[str] | None = None,
                   timeout_ms: int | None = None) -> dict[str, Any]:
    """POST {base}/evaluate. Raises on failure (caller applies failure_action)."""
    errors = field_errors(config)
    if errors:
        raise ValueError("; ".join(errors))
    denied = base_url_error(config.get("base_url"))
    if denied:
        raise ValueError(denied)
    base = str(config["base_url"]).rstrip("/")
    timeout_s = max(1.0, min((timeout_ms or 10000) / 1000, 30.0))
    started = time.monotonic()
    try:
        response = await pooled_client().post(
            f"{base}/evaluate",
            headers=_headers(config["api_key"]),
            json={"text": (text or "")[:32768], "categories": categories or []},
            timeout=timeout_s,
        )
        latency_ms = (time.monotonic() - started) * 1000
        response.raise_for_status()
        data = response.json()
        verdict = str(data.get("verdict", "allow")).lower()
        if verdict not in ("allow", "warn", "block"):
            verdict = "allow"
        return {
            "verdict": verdict,
            "confidence": float(data.get("confidence", 0.5)),
            "matched_categories": list(data.get("matched_categories", []) or []),
            "reason": str(data.get("reason", "") or "")[:500],
            "latency_ms": latency_ms,
            "model_version": data.get("model_version"),
        }
    except Exception:
        logger.warning("jev evaluate failed", exc_info=True)
        raise
