"""SSRF destination validation for provider egress (stdlib only).

`assert_safe_url` runs BEFORE any dial: http(s)-only, DNS resolve-and-
validate (rejects private/loopback/link-local/multicast/reserved/
unspecified for EVERY resolved A/AAAA record — kills DNS rebinding at
validation time), and `safe_join` re-validates each redirect hop.
Timeouts/response caps enforced by callers. Note: validation checks the
records resolved here; the returned URL still carries the hostname, so
callers dial by name — there is no connect-time IP pinning.

Non-prod exception: the exact hostname `host.docker.internal` (any port) is
allowed when `settings.environment != "prod"` so the containerized backend
can reach the host-side local e2e mock LLM server
(frontend/e2e/helpers.ts `MOCK_URL`). The hostname still resolves to a
private address, so its resolved-IP pinning is skipped as well — but ONLY
for this exact hostname, and NEVER in prod (prod behavior is byte-identical
to the deny-all path). No other private/loopback/metadata host is exempted.
"""

import ipaddress
import logging
import socket
import urllib.parse

from tollms.core.config import get_settings

logger = logging.getLogger(__name__)

MAX_URL_LEN = 2048
RESOLVE_TIMEOUT_SECONDS = 5.0

# Exact Docker Desktop / bridge magic hostname for the dev host. Matched by
# equality only — never suffix/prefix — so subdomains
# (`evil.host.docker.internal`) and lookalikes
# (`host.docker.internal.evil.com`) still fall through to the deny path.
_E2E_MOCK_HOST = "host.docker.internal"


def _non_prod_env() -> bool:
    """True unless the app runs in prod. Fail-closed: unreadable settings deny."""
    try:
        env = get_settings().environment
    except Exception:
        return False
    return str(env or "").strip().lower() != "prod"


class UnsafeEgressError(ValueError):
    """Raised when a provider URL must not be dialed. Message is log/display safe."""


# RFC 6052 well-known NAT64 prefix: 64:ff9b::/96 embeds an IPv4 address in the
# low 32 bits. Python marks the whole block reserved, so unwrap/validate the
# embedded IPv4 instead of rejecting valid dual-stack providers (e.g. NVIDIA).
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")


def _unwrap_embedded_ipv4(addr: ipaddress._BaseAddress) -> ipaddress._BaseAddress:
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return addr.ipv4_mapped
        if addr in _NAT64_WELL_KNOWN:
            return ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    return addr


def _is_public_addr(addr: ipaddress._BaseAddress) -> bool:
    return not (
        addr.is_private or addr.is_loopback or addr.is_link_local
        or addr.is_multicast or addr.is_reserved or addr.is_unspecified
        or not addr.is_global
    )


def is_public_ip(value: ipaddress._BaseAddress | str) -> bool:
    """True only when the address (or NAT64/IPv4-mapped embedded IPv4) is public."""
    if isinstance(value, str):
        try:
            value = ipaddress.ip_address(value)
        except ValueError:
            return False
    return _is_public_addr(_unwrap_embedded_ipv4(value))


def _reject_ip(addr: ipaddress._BaseAddress, *, what: str) -> None:
    if not is_public_ip(addr):
        raise UnsafeEgressError(f"refused egress to non-public address ({what})")


def _parse_ip_literal(host: str) -> ipaddress._BaseAddress | None:
    """Parse standard IPs plus legacy/encoded numeric IPv4 forms.

    ``2130706433``, ``0x7f000001``, ``017700000001`` and shorthand forms like
    ``127.1`` all reach 127.0.0.1 via libc; reject them as literals instead of
    letting DNS/connect-time parsing decide.
    """
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    if not host or any(c not in "0123456789abcdefABCDEFxX." for c in host):
        return None
    try:
        import socket

        return ipaddress.IPv4Address(socket.inet_aton(host))
    except (OSError, ValueError):
        return None


def assert_safe_url(raw_url: str, *, resolve_dns: bool = True) -> str:
    """Validate + normalize a provider base URL. Returns the URL (hostname unchanged — validation only, no connect-time IP pinning).

    Raises UnsafeEgressError (caller maps to 422) on any refusal. Never
    raises on DNS failure with details — message stays generic. With
    resolve_dns=False only the pure-string checks run (scheme, credentials,
    literal IPs) — used under pytest where mock transports own the dial.
    """
    if not raw_url or len(raw_url) > MAX_URL_LEN:
        raise UnsafeEgressError("invalid provider URL")
    try:
        parts = urllib.parse.urlsplit(raw_url.strip())
    except ValueError:
        raise UnsafeEgressError("invalid provider URL") from None
    if parts.scheme not in ("http", "https"):
        raise UnsafeEgressError("provider URL must be http(s)")
    if not parts.hostname:
        raise UnsafeEgressError("invalid provider URL")
    if "@" in (parts.netloc or ""):
        raise UnsafeEgressError("provider URL must not embed credentials")
    host = parts.hostname.lower()
    # SECURITY: narrow non-prod exception for the local e2e mock LLM server
    # (containerized backend -> host gateway). Exact hostname + non-prod only;
    # every other private/local/metadata host is still refused in ALL envs.
    e2e_mock_host = host == _E2E_MOCK_HOST and _non_prod_env()
    if not e2e_mock_host and (
        host == "localhost"
        or host.endswith(
            (".localhost", ".local", ".internal", ".lan", ".localdomain", ".invalid")
        )
    ):
        raise UnsafeEgressError("refused egress to non-public address (local)")
    literal = _parse_ip_literal(host)
    if literal is not None:
        _reject_ip(literal, what="literal")
        return parts.geturl()
    if not resolve_dns:
        return parts.geturl()
    old_timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(RESOLVE_TIMEOUT_SECONDS)
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        raise UnsafeEgressError("provider host does not resolve") from None
    finally:
        socket.setdefaulttimeout(old_timeout)
    if not infos:
        raise UnsafeEgressError("provider host does not resolve")
    for info in infos:
        try:
            resolved = ipaddress.ip_address(info[4][0])
        except ValueError:
            raise UnsafeEgressError("provider host does not resolve") from None
        # The e2e mock host deliberately resolves to a private gateway IP;
        # its exemption was granted above (exact host + non-prod only).
        if not e2e_mock_host:
            _reject_ip(resolved, what="resolved")
    return parts.geturl()


def safe_join(base_url: str, path: str) -> str:
    """Join + re-validate (redirect hops must pass `assert_safe_url`)."""
    joined = urllib.parse.urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))
    return assert_safe_url(joined)
