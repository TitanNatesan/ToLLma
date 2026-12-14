"""N-08 log-redaction sweep: secret-hygiene across the redaction surface.

Baseline (existing, NOT duplicated): sk-echo scrub through check_provider
is pinned by s1_verify_providers/test_probe_cache.py; draft/register scrub
by test_draft_register_scrub.py; trigger-excerpt redaction by
test_guardrails_trigger_excerpts.py. This sweep parametrizes the wider
adversary corpus (sk-live / Bearer / api_key JSON / Fernet / google oauth
/ private keys) across BOTH scrubbers, plus validate/discover log-line
shapes and the crypto envelope. Fakes only -- never real vendors.
"""

import asyncio
import json
import logging
import uuid

import pytest

from tollms.core.crypto import decrypt, encrypt
from tollms.services.guardrails.deterministic import redact_text
from tollms.services.provider_health import check_provider, sanitize_validation_message

# Test-only fixtures: realistic shapes, never real credentials.
SK_LIVE = "sk-live-9f8e7d6c5b4a3948271615342314059face01"
BEARER_JWT = (
    "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6InN3eXNoYXJrIn0"
    ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJVadQssw5c"
)
API_KEY_VALUE = "ak-prod-7f3a9c2e5b1d48f6a0c3e5d7b9a1f4e6"
API_KEY_JSON = '{"api_key": "ak-prod-7f3a9c2e5b1d48f6a0c3e5d7b9a1f4e6"}'
FERNET_TOKEN = (
    "gAAAAABnX2yZ9qRt5V8w0aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789"
    "abcdEFGHijklMNOPqrstUVWXyz0123456789ABCD"
)
GOOGLE_OAUTH_ACCESS = (
    "ya29.a0AfH6SMBxC7dE9fG2hJ4kL6mN8pQ0rS2tU4vW6xY8zA1bC3dE5fG7hJ9kL0mN2pQ4rS6tU8v"
)
GOOGLE_OAUTH_REFRESH = (
    "1//0gAbCdEfGhIjKlMnOpQrStUvWxYzAbCdEfGhIjKlMnOpQrStUvWxYzAbCdEfGhIjKlMn"
)
PRIVATE_MARKER = "-----BEGIN RSA PRIVATE KEY-----"
PRIVATE_BODY = "MIIEpAIBAAKCAQEA7bX2yZ9qRt5V8w0aBcDeFgHiJkLmNoPqRsTuVwXyZ01"
PRIVATE_BLOCK = (
    "-----BEGIN RSA PRIVATE KEY-----\n"
    "MIIEpAIBAAKCAQEA7bX2yZ9qRt5V8w0aBcDeFgHiJkLmNoPqRsTuVwXyZ01\n"
    "2c4dE6fG8hJ0aB2cD4eF6gH8jJ0aB2cD4eF6gH8jJ0aB2cD4eF6gH8jJ0aB\n"
    "-----END RSA PRIVATE KEY-----"
)

REDACT_CASES = [
    ("sk-live", SK_LIVE),
    ("bearer-jwt", BEARER_JWT),
    ("api-key-json", API_KEY_JSON),
    ("fernet-blob", FERNET_TOKEN),
    ("google-oauth-access", GOOGLE_OAUTH_ACCESS),
    ("google-oauth-refresh", GOOGLE_OAUTH_REFRESH),
    ("private-key-marker", PRIVATE_MARKER),
    ("private-key-body", PRIVATE_BODY),
]


@pytest.mark.parametrize(("label", "raw"), REDACT_CASES)
def test_redact_text_scrubs_adversary_corpus(label, raw) -> None:
    scrubbed = redact_text(f"upstream error: {raw} (request failed)")
    assert raw not in scrubbed, f"{label}: raw secret survives redact_text"
    assert "[redacted-secret]" in scrubbed, f"{label}: no redaction marker"


SANITIZE_CASES = [
    ("sk-live", SK_LIVE, f"bad key {SK_LIVE} invalid"),
    ("bearer", BEARER_JWT, f"401 Unauthorized: {BEARER_JWT} rejected"),
    ("api-key-json", API_KEY_VALUE, f"probe error: {API_KEY_JSON}"),
    ("fernet-envelope", FERNET_TOKEN, f"decrypt failed for {{\"kid\": \"v1\", \"ct\": \"{FERNET_TOKEN}\"}}"),
    ("google-oauth-access", GOOGLE_OAUTH_ACCESS, f"oauth exchange failed for token {GOOGLE_OAUTH_ACCESS}"),
    ("google-oauth-refresh", GOOGLE_OAUTH_REFRESH, f"refresh failed {GOOGLE_OAUTH_REFRESH}"),
    ("private-key-body", PRIVATE_BODY, f"key load failed: {PRIVATE_BLOCK}"),
]


@pytest.mark.parametrize(("label", "needle", "line"), SANITIZE_CASES)
def test_sanitize_validation_message_scrubs_corpus(label, needle, line) -> None:
    scrubbed = sanitize_validation_message(line)
    assert scrubbed is not None
    assert needle not in scrubbed, f"{label}: raw secret survives sanitize"
    assert "[redacted]" in scrubbed, f"{label}: no redaction marker"


# Production-style message constructors: provider_health.check_provider
# builds f"validation failed: {e}"; api/providers/service
# discover_provider_models builds f"discovery failed: {e}".
LOG_SHAPES = [
    ("validate-sk", SK_LIVE, f"validation failed: upstream 401 for key {SK_LIVE}"),
    ("discover-sk", SK_LIVE, f"discovery failed: 403 for key {SK_LIVE}"),
    ("validate-bearer", BEARER_JWT, f"validation failed: 401 Unauthorized: {BEARER_JWT} rejected"),
    ("discover-json", API_KEY_VALUE, f"discovery failed: probe error: {API_KEY_JSON}"),
    ("validate-fernet", FERNET_TOKEN, f"validation failed: decrypt failed for {{\"kid\": \"v1\", \"ct\": \"{FERNET_TOKEN}\"}}"),
    ("discover-google", GOOGLE_OAUTH_ACCESS, f"discovery failed: oauth exchange failed for token {GOOGLE_OAUTH_ACCESS}"),
    ("validate-private-key", PRIVATE_BODY, f"validation failed: bad key file {PRIVATE_BLOCK}"),
    ("validate-url-userinfo", "s3cret-db-pw", "validation failed: dial https://svc:s3cret-db-pw@db.internal:8443/v1 timeout"),
]


@pytest.mark.parametrize(("label", "needle", "line"), LOG_SHAPES)
def test_provider_log_line_shapes_never_echo_raw(label, needle, line, caplog) -> None:
    scrubbed = sanitize_validation_message(line)
    assert scrubbed is not None
    logging.getLogger("tollms.sweep-test").info("provider health: %s", scrubbed)
    assert needle not in scrubbed, f"{label}: raw secret survives sanitize"
    assert needle not in caplog.text, f"{label}: raw secret reached logs"


def _provider_row(db, secret):
    from tollms.models.provider import Provider, ProviderType
    from tollms.models.user import User

    user = User(email=f"n08-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.flush()
    row = Provider(
        user_id=user.id,
        name=f"n08-{uuid.uuid4().hex[:8]}",
        provider_type=ProviderType.CUSTOM,
        credentials_encrypted=encrypt(json.dumps({"api_key": secret, "base_url": "http://mock"})),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


class _EchoReturn:
    """Fake adapter: validate returns a failure echoing the presented key."""

    def __init__(self, provider=None, model=None, creds=None, transport=None, *a, **k):
        self._creds = creds or {}

    async def validate_credentials(self):
        return False, f"upstream 401: bad key {self._creds.get('api_key')}", 5.0


class _EchoRaise:
    """Fake adapter: validate crashes with the key in the exception."""

    def __init__(self, provider=None, model=None, creds=None, transport=None, *a, **k):
        self._creds = creds or {}

    async def validate_credentials(self):
        raise RuntimeError(f"dial failed with key {self._creds.get('api_key')}")


def test_check_provider_echo_return_path_scrubs_and_logs_clean(db, caplog) -> None:
    from tollms.services.cache import keys as cache_keys
    from tollms.services.cache.manager import cache_invalidate_sync

    secret = f"sk-live-n08ret{uuid.uuid4().hex[:8]}"
    row = _provider_row(db, secret)
    try:
        with caplog.at_level(logging.INFO, logger="tollms"):
            ok, message, _ = asyncio.run(check_provider(db, row, adapter_factory=_EchoReturn))
    finally:
        cache_invalidate_sync(cache_keys.provider_validation(row.id))
    assert ok is False
    assert secret not in message, "echoed key survives check_provider return path"
    assert "[redacted]" in message
    db.refresh(row)
    assert secret not in (row.validation_message or "")
    assert secret not in caplog.text, "echoed key reached logs on return path"


def test_check_provider_crash_path_logs_no_raw_secret(db, caplog) -> None:
    from tollms.services.cache import keys as cache_keys
    from tollms.services.cache.manager import cache_invalidate_sync

    secret = f"sk-live-n08crash{uuid.uuid4().hex[:8]}"
    row = _provider_row(db, secret)
    try:
        with caplog.at_level(logging.DEBUG, logger="tollms"):
            ok, message, _ = asyncio.run(check_provider(db, row, adapter_factory=_EchoRaise))
    finally:
        cache_invalidate_sync(cache_keys.provider_validation(row.id))
    assert ok is False
    assert secret not in message, "echoed key survives crash message scrub"
    assert secret not in caplog.text, "crash traceback echoes raw secret into logs"


def test_crypto_envelope_never_logs_material(caplog) -> None:
    secret = f"credential-{SK_LIVE}"
    with caplog.at_level(logging.DEBUG, logger="tollms"):
        token = encrypt(secret)
        assert decrypt(token) == secret
        assert secret not in token, "envelope carries plaintext"
    assert secret not in caplog.text, "plaintext reached logs during encrypt/decrypt"
    assert token not in caplog.text, "envelope ciphertext reached logs"
    with caplog.at_level(logging.DEBUG, logger="tollms"):
        with pytest.raises(ValueError) as excinfo:
            decrypt('{"kid": "v1", "ct": "gAAAAABbogus-not-a-real-token"}')
    assert "bogus" not in str(excinfo.value), "decrypt error echoes token material"
    assert secret not in caplog.text, "plaintext reached logs on decrypt failure"
