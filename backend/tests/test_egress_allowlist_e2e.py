"""Egress non-prod exception for the local e2e mock LLM host (owned: core/egress.py).

The containerized backend must reach the host-side mock LLM at
`http://host.docker.internal:4899` (frontend/e2e/helpers.ts `MOCK_URL`) in
non-prod envs. The guard trips two ways for that host: the `.internal`
suffix reject (string stage) and the resolved-IP pinning (it resolves to a
private gateway IP inside containers). The exception is exact-hostname-only
(`host == "host.docker.internal"`, any port) and non-prod-only; prod
behavior is byte-identical to the deny path.

All settings are monkeypatched fakes — the real .env is never touched.
"""

import socket
from types import SimpleNamespace

import pytest

import tollms.core.egress as egress
from tollms.core.egress import UnsafeEgressError, assert_safe_url, safe_join

MOCK = "http://host.docker.internal:4899"


def _env(monkeypatch: pytest.MonkeyPatch, environment: str | None) -> None:
    """Point the guard at a fake settings object (real .env untouched)."""
    monkeypatch.setattr(
        egress, "get_settings", lambda: SimpleNamespace(environment=environment)
    )


def _private_dns(monkeypatch: pytest.MonkeyPatch, ip: str = "192.168.65.2") -> None:
    """Fake container DNS: the mock host resolves to a private gateway IP."""
    def _fake_getaddrinfo(host, *args, **kwargs):
        assert host == "host.docker.internal", host
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)


# --- prod: byte-identical deny -----------------------------------------------

@pytest.mark.parametrize("env", ["prod", "PROD", " Prod "])
@pytest.mark.parametrize("url", [
    MOCK,
    "http://host.docker.internal/",
    "http://host.docker.internal:80/x",
    "https://host.docker.internal:4899/v1",
    "http://HOST.DOCKER.INTERNAL:4899/",
])
def test_prod_blocks_mock_host(monkeypatch, env, url) -> None:
    _env(monkeypatch, env)
    with pytest.raises(UnsafeEgressError):
        assert_safe_url(url, resolve_dns=False)


def test_prod_blocks_before_dns(monkeypatch) -> None:
    """Prod refusal happens at the string stage — DNS is never consulted."""
    _env(monkeypatch, "prod")

    def _no_dns(*args, **kwargs):  # pragma: no cover - must not run
        raise AssertionError("DNS must not be consulted for a refused host")

    monkeypatch.setattr(socket, "getaddrinfo", _no_dns)
    with pytest.raises(UnsafeEgressError):
        assert_safe_url(MOCK)


def test_unreadable_settings_fail_closed(monkeypatch) -> None:
    def _boom():
        raise RuntimeError("settings unavailable")
    monkeypatch.setattr(egress, "get_settings", _boom)
    with pytest.raises(UnsafeEgressError):
        assert_safe_url(MOCK, resolve_dns=False)


# --- non-prod: ONLY the exact host is exempt ---------------------------------

@pytest.mark.parametrize("env", ["local", "dev", "test", "staging", ""])
@pytest.mark.parametrize("url,expected", [
    (MOCK, MOCK),
    ("http://host.docker.internal/", "http://host.docker.internal/"),
    ("http://host.docker.internal:80/x", "http://host.docker.internal:80/x"),
    ("https://host.docker.internal:4899/v1", "https://host.docker.internal:4899/v1"),
    ("http://HOST.DOCKER.INTERNAL:4899/", "http://HOST.DOCKER.INTERNAL:4899/"),
])
def test_nonprod_allows_exact_mock_host_string_stage(monkeypatch, env, url, expected) -> None:
    _env(monkeypatch, env)
    assert assert_safe_url(url, resolve_dns=False) == expected


@pytest.mark.parametrize("ip", ["192.168.65.2", "10.0.0.5", "127.0.0.1"])
def test_nonprod_allows_mock_host_despite_private_dns(monkeypatch, ip) -> None:
    """Container DNS resolves the mock host to a private IP — still allowed."""
    _env(monkeypatch, "dev")
    _private_dns(monkeypatch, ip)
    assert assert_safe_url(MOCK) == MOCK


@pytest.mark.parametrize("url", [
    # Subdomains / lookalikes still hit the `.internal` suffix reject.
    "http://evil.host.docker.internal:4899/",
    "http://x.internal/",
    "http://x.local/",
    "http://x.lan/",
    "http://localhost/",
    # Literal non-public IPs are never exempted.
    "http://127.0.0.1:4899/",
    "http://10.0.0.1/",
    "http://192.168.1.1/",
    "http://169.254.169.254/",  # cloud metadata
    "http://[::1]/",
    "http://[fe80::1]/",
    "http://0.0.0.0:4899/",
    "http://224.0.0.1/",
])
def test_nonprod_still_blocks_non_mock_hosts_string_stage(monkeypatch, url) -> None:
    _env(monkeypatch, "dev")
    with pytest.raises(UnsafeEgressError):
        assert_safe_url(url, resolve_dns=False)


@pytest.mark.parametrize("url", [
    "http://internal.example/",
    "http://host.docker.internal.evil.com/",  # public-suffix lookalike: no exemption
])
def test_nonprod_blocks_private_dns_for_other_hosts(monkeypatch, url) -> None:
    """A non-exempt hostname resolving to a private IP is still refused."""
    _env(monkeypatch, "dev")

    def _fake_getaddrinfo(host, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)
    with pytest.raises(UnsafeEgressError):
        assert_safe_url(url)


def test_nonprod_blocks_unresolvable_host(monkeypatch) -> None:
    _env(monkeypatch, "dev")

    def _fake_getaddrinfo(host, *args, **kwargs):
        raise socket.gaierror("mocked NXDOMAIN")

    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)
    with pytest.raises(UnsafeEgressError):
        assert_safe_url("http://nonexistent.invalid-tld-xyz/")


def test_nonprod_blocks_credentials_and_scheme_on_mock_host(monkeypatch) -> None:
    """The exemption skips only the local/resolved-IP checks — the rest stands."""
    _env(monkeypatch, "dev")
    for bad in (
        "ftp://host.docker.internal:4899/",
        "http://user:pass@host.docker.internal:4899/",
    ):
        with pytest.raises(UnsafeEgressError):
            assert_safe_url(bad, resolve_dns=False)


# --- safe_join inherits the exemption ----------------------------------------

def test_safe_join_allows_mock_host_nonprod(monkeypatch) -> None:
    _env(monkeypatch, "dev")
    _private_dns(monkeypatch)
    assert safe_join(MOCK + "/base", "v1/models") == MOCK + "/base/v1/models"


def test_safe_join_blocks_mock_host_prod(monkeypatch) -> None:
    _env(monkeypatch, "prod")
    with pytest.raises(UnsafeEgressError):
        safe_join(MOCK + "/base", "v1/models")
