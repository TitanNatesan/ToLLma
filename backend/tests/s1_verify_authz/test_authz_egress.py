"""Egress deny-list edges (owned module: core/egress.py).

`assert_safe_url` runs before any dial: http(s)-only, no embedded
credentials, literal-IP and resolved-IP pinning against non-public space,
length cap. `safe_join` re-validates redirect hops.
"""

import pytest

from tollms.core.egress import UnsafeEgressError, assert_safe_url, safe_join


def test_scheme_and_credentials_refused() -> None:
    for bad in ("gopher://evil.example/x", "ftp://example.com/x",
                "http://user:pass@example.com/", "https://a:b@10.0.0.1/",
                "//example.com/x", "", "notaurl://", "http://"):
        with pytest.raises(UnsafeEgressError):
            assert_safe_url(bad, resolve_dns=False)
    assert assert_safe_url("http://example.com/", resolve_dns=False)
    assert assert_safe_url("https://example.com/a?b=c", resolve_dns=False)


def test_literal_nonpublic_ips_refused() -> None:
    for bad in ("http://127.0.0.1/", "http://10.0.0.1/", "http://192.168.1.1/",
                "http://169.254.169.254/", "http://[::1]/", "http://[fe80::1]/",
                "http://0.0.0.0/", "http://localhost/", "http://x.local/",
                "http://x.internal/", "http://224.0.0.1/"):
        with pytest.raises(UnsafeEgressError):
            assert_safe_url(bad, resolve_dns=False)


def test_length_cap_refused() -> None:
    with pytest.raises(UnsafeEgressError):
        assert_safe_url("http://example.com/" + "a" * 2048, resolve_dns=False)


def test_safe_join_revalidates_redirect_hops() -> None:
    assert safe_join("http://example.com/base", "a/b") == "http://example.com/base/a/b"
    with pytest.raises(UnsafeEgressError):
        safe_join("http://example.com/base", "http://169.254.169.254/x")
    # Protocol-relative "redirects" cannot escape the base: leading slashes
    # are stripped to a same-origin relative path (fail-closed, never dialed
    # off-base).
    assert safe_join("http://example.com/base", "//evil.internal/x") == \
        "http://example.com/base/evil.internal/x"
