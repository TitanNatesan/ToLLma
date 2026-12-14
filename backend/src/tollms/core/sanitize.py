"""Secret scrubbing for persisted/logged provider text (stdlib only).

Core-owned so core never imports from services: the
exception taxonomy and gateway adapters scrub here; the provider-health
engine re-exports the same names for existing service importers.
"""

import re

VALIDATION_MESSAGE_MAX_LENGTH = 500

_SK_RE = re.compile(r"sk-[A-Za-z0-9_-]{8,}")
_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/=]+", re.IGNORECASE)
_API_KEY_VALUE_RE = re.compile(r"(api[_-]?key\s*[:=]\s*['\"]?)[^\s'\";,]+", re.IGNORECASE)
_URL_USERINFO_RE = re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@")
# Bare query-param secrets (?key= / &token= / ?api_key=) with non-sk values.
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:api[_-]?key|access_token|token|key)=)([^&\s'\";,]+)", re.IGNORECASE
)
# Header-style secrets (x-api-key: / token:) with non-sk values.
_HEADER_SECRET_RE = re.compile(
    r"((?:x-api-key|token)\s*:\s*)([^\s,;'\"]+)", re.IGNORECASE
)
# JSON bodies ({"api_key": "..."}) with non-sk values.
_JSON_API_KEY_RE = re.compile(
    r'((["\'])api[_-]?key\2\s*:\s*["\'])[^"\']+', re.IGNORECASE
)


# Fernet / google oauth / bare-base64 key bodies (mirror the guardrail
# redact patterns; marker here stays "[redacted]").
_FERNET_RE = re.compile(r"gAAAAA[A-Za-z0-9_\-=]{10,}")
_GOOGLE_OAUTH_ACCESS_RE = re.compile(r"ya29\.[A-Za-z0-9._\-]{16,}")
_GOOGLE_OAUTH_REFRESH_RE = re.compile(r"1//[A-Za-z0-9._\-]{16,}")
# Same single-repetition guard as the guardrail pattern (bounded window;
# long mixed runs may still flag - accepted fail-closed tradeoff).
_PRIVATE_KEY_BODY_RE = re.compile(r"(?!([A-Za-z0-9+/=])\1{47})[A-Za-z0-9+/=]{48,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")


def sanitize_validation_message(message: str | None) -> str | None:
    """Scrub secret material from a validation message before persisting.

    Probe errors can echo credentials (rejected keys, bearer tokens, URLs
    carrying userinfo), and the message is surfaced on the admin providers
    endpoint — so redact key-like tokens and URL userinfo, then truncate.
    Only the text is rewritten; the valid/invalid status is untouched.
    """
    if not message:
        return message
    scrubbed = _SK_RE.sub("[redacted]", message)
    scrubbed = _BEARER_RE.sub("Bearer [redacted]", scrubbed)
    scrubbed = _API_KEY_VALUE_RE.sub(r"\1[redacted]", scrubbed)
    scrubbed = _QUERY_SECRET_RE.sub(r"\1[redacted]", scrubbed)
    scrubbed = _HEADER_SECRET_RE.sub(r"\1[redacted]", scrubbed)
    scrubbed = _JSON_API_KEY_RE.sub(r"\1[redacted]", scrubbed)
    scrubbed = _FERNET_RE.sub("[redacted]", scrubbed)
    scrubbed = _GOOGLE_OAUTH_ACCESS_RE.sub("[redacted]", scrubbed)
    scrubbed = _GOOGLE_OAUTH_REFRESH_RE.sub("[redacted]", scrubbed)
    scrubbed = _PRIVATE_KEY_BODY_RE.sub("[redacted]", scrubbed)
    scrubbed = _JWT_RE.sub("[redacted]", scrubbed)
    scrubbed = _URL_USERINFO_RE.sub(r"\1[redacted]@", scrubbed)
    return scrubbed[:VALIDATION_MESSAGE_MAX_LENGTH]
