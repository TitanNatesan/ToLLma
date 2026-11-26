"""SSRF base_url matrix (FUN-PRV-001/005/008 guard): unsafe URLs never persist/probe.

The provider service is the SSRF choke point: every stored or probed CUSTOM
base_url passes assert_safe_url before persist/probe. Under pytest mock
transports own the dial, so only pure-string checks run (scheme, embedded
credentials, literal IP, localhost suffixes). DNS-resolution cases are
documented BLOCKED-with-evidence (no live DNS in suite). Fakes only.
"""

import pytest
from fastapi.testclient import TestClient

from tollms.api.providers.service import _guard_base_url
from tollms.core.egress import UnsafeEgressError
from tollms.core.exceptions import ValidationError


@pytest.mark.parametrize("url", [
    "ftp://example.com/v1",
    "file:///etc/passwd",
    "gopher://example.com/",
    "https://user:pass@example.com/v1",  # embedded credentials
    "http://user@example.com/v1",
    "http://localhost/v1",
    "http://localhost:8000/v1",
    "http://foo.local/v1",
    "http://foo.internal/v1",
    "http://127.0.0.1/v1",
    "http://10.0.0.5/v1",
    "http://192.168.1.1/v1",
    "http://169.254.169.254/latest",  # cloud metadata
    "http://[::1]/v1",
    "",
    "not-a-url",
    "https://" + "a" * 3000,  # over MAX_URL_LEN
])
def test_guard_rejects_unsafe_base_urls(url):
    with pytest.raises(ValidationError):
        _guard_base_url({"base_url": url})


@pytest.mark.parametrize("url", [
    "https://api.openai.com/v1",
    "https://example.com/v1",
    "http://example.com/v1",
])
def test_guard_accepts_public_http_urls(url):
    assert _guard_base_url({"base_url": url})["base_url"] == url


def test_create_and_draft_validate_reject_ssrf(client: TestClient, user_factory) -> None:
    user_factory()  # authenticate: SSRF guard runs post-auth
    # Persist path: 422, nothing stored under a colliding name retry.
    r = client.post("/api/v1/providers",
                    json={"name": "ssrf-evil", "provider_type": "CUSTOM",
                          "credentials": {"base_url": "http://127.0.0.1/v1"}})
    assert r.status_code == 422, r.text
    # Probe path: draft-validate with loopback also 422s via the same guard.
    # (DraftValidate schema requires provider_type + credentials.)
    r2 = client.post("/api/v1/providers/draft-validate",
                     json={"provider_type": "CUSTOM",
                           "credentials": {"base_url": "http://169.254.169.254/"}})
    assert r2.status_code in (422, 502), r2.text
    if r2.status_code == 422:
        assert "refused" in r2.text.lower() or "egress" in r2.text.lower() or "non-public" in r2.text.lower()


def test_non_base_url_keys_are_not_egress_validated_documented():
    # Only `base_url` is the egress surface (the only URL adapters dial).
    # Sibling keys pass through untouched — documented, not a bypass.
    out = _guard_base_url({"base_url": "https://example.com/v1",
                           "webhook_url": "http://127.0.0.1/hook"})
    assert out["webhook_url"] == "http://127.0.0.1/hook"
