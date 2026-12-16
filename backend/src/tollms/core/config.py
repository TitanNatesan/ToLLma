"""Application configuration. All values come from the environment / .env."""

import logging
import re
from functools import lru_cache
from typing import Any

from pydantic import AliasChoices, Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigurationError(RuntimeError):
    """Raised when required environment configuration is missing or invalid."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def __init__(self, **values: Any) -> None:
        try:
            super().__init__(**values)
        except ValidationError as exc:
            missing_fields: list[str] = []
            invalid_fields: list[str] = []
            for error in exc.errors():
                loc = error.get("loc", [""])[0]
                field_name = str(loc).upper()
                if error.get("type") == "missing":
                    missing_fields.append(field_name)
                else:
                    msg = error.get("msg", "invalid value")
                    invalid_fields.append(f"{field_name} ({msg})")

            details: list[str] = []
            if missing_fields:
                details.append(
                    "Missing required environment variable(s):\n    "
                    + "\n    ".join(f"- {f}" for f in missing_fields)
                )
            if invalid_fields:
                details.append(
                    "Invalid environment variable(s):\n    "
                    + "\n    ".join(f"- {f}" for f in invalid_fields)
                )

            details_text = "\n\n".join(details)
            raise ConfigurationError(
                f"\n{'=' * 72}\n"
                f"APPLICATION CONFIGURATION ERROR\n"
                f"{'-' * 72}\n"
                f"{details_text}\n\n"
                f"Please ensure all required variables are set in your environment or .env file.\n"
                f"Refer to .env.example for required configuration.\n"
                f"{'=' * 72}"
            ) from None

    # Application metadata
    project_name: str = "ToLLma"
    project_description: str = "Toll to your Large Language Models & Agents"
    environment: str = "local"
    debug: bool = True

    # Server configuration
    backend_port: int = 8000

    # Security (Required: must be provided via environment or .env)
    secret_key: str

    # JWT authentication (REQUIRED: no fallback — sessions and the
    # credential KEK must use independent secrets).
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    verification_token_hours: int = 24
    # Session hardening (Valkey-only state): absolute lifetime bounds the
    # refresh-rotation chain, idle timeout bounds inactivity, and the per-user
    # cap evicts the oldest session. No migration: all three live in the
    # session record + user_sessions index.
    session_absolute_lifetime_days: int = 90
    session_idle_timeout_hours: int = 8
    session_max_per_user: int = 10
    # Verification-resend per-user cooldown (Valkey fixed-window, fail-closed).
    verification_resend_cooldown_seconds: int = 60

    @property
    def jwt_signing_key(self) -> str:
        return self.jwt_secret

    # Google OAuth (optional: /auth/google/* returns 503 when unset)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""
    frontend_url: str = "http://localhost:3000"

    # Email (optional: verification links are logged when SMTP is unset)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "ToLLma <no-reply@tollma.ai>"
    smtp_use_tls: bool = True
    # Password reset: token lifetime + whether a successful reset kills every
    # live session (preferred: force re-login everywhere).
    password_reset_ttl_minutes: int = 60
    password_reset_invalidate_sessions: bool = True

    # Auth abuse protection (Valkey fixed-window, fail-closed: auth paths deny
    # with 503 when Valkey is unreachable since sessions require it anyway).
    # Generic per-endpoint flood guard (per scope + client IP).
    auth_rate_limit_attempts: int = 60
    auth_rate_limit_window_seconds: int = 60
    # Password-guessing guard (per email + IP, lockout with expiry).
    login_max_attempts: int = 5
    login_lockout_seconds: int = 900

    # Gateway IP attribution: X-Forwarded-For is honored only when the direct
    # peer is loopback/private (docker bridge) or listed here (IPs or CIDRs,
    # comma-separated). Unlisted public peers fall back to the direct peer IP.
    trusted_proxies: str = ""

    # Internal service auth (shared Bearer token for gateway->provider-runtime/platform/workspace calls).
    # Empty default keeps same-process / local dev bootable (per-request 503 when
    # unset); boot refuses when the token is required but missing (see
    # ensure_internal_service_token below).
    internal_service_token: str = ""

    # Split-service wiring (canonical base URLs). Declared as Settings fields so .env values merge
    # here — the boot gate reads these (not os.environ alone) so a .env-only
    # wired URL still trips the gate.
    provider_runtime_base_url: str = Field(
        default="",
        validation_alias=AliasChoices("PROVIDER_RUNTIME_BASE_URL"),
    )
    # Explicit offline opt-in: embedded in-process provider execution is allowed
    # only when PROVIDER_RUNTIME_BASE_URL is unset AND this flag is true (tests/
    # offline dev); otherwise platform boot refuses to start (fail-closed).
    provider_runtime_allow_embedded: bool = Field(
        default=False,
        validation_alias=AliasChoices("PROVIDER_RUNTIME_ALLOW_EMBEDDED"),
    )
    platform_base_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "PLATFORM_BASE_URL", "PLATFORM_WORKSPACE_BASE_URL"),
    )
    workspace_base_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "WORKSPACE_BASE_URL", "PLATFORM_WORKSPACE_BASE_URL"),
    )

    # CORS
    backend_cors_origins: str = "http://localhost:3000"

    # PostgreSQL (Required: must be provided via environment or .env)
    postgres_db: str
    postgres_user: str
    postgres_password: str
    postgres_host: str
    postgres_port: int

    # SQLAlchemy pool (BE-13): explicit QueuePool sizing, env-honored per
    # deployable (DB_POOL_SIZE / DB_MAX_OVERFLOW / DB_POOL_TIMEOUT_S /
    # DB_POOL_RECYCLE_S). Defaults equal the prior implicit QueuePool
    # behavior (5 / 10 / 30s / no recycle), so normal load is unchanged;
    # pool_pre_ping stays the stale-connection guard.
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout_s: int = 30
    db_pool_recycle_s: int = -1

    @field_validator("db_pool_size", "db_pool_timeout_s")
    @classmethod
    def _db_pool_positive(cls, v: int, info) -> int:
        if v <= 0:
            raise ValueError(f"{info.field_name} must be > 0 (got {v})")
        return v

    @field_validator("db_max_overflow", "db_pool_recycle_s")
    @classmethod
    def _db_pool_floor(cls, v: int, info) -> int:
        floor = -1 if info.field_name == "db_pool_recycle_s" else 0
        if v < floor:
            raise ValueError(f"{info.field_name} must be >= {floor} (got {v})")
        return v

    # Valkey cache (optional: graceful bypass when unreachable/disabled)
    valkey_host: str = "localhost"
    valkey_port: int = 6379
    valkey_password: str = ""
    valkey_db: int = 0
    cache_enabled: bool = True

    # Attachment storage (local filesystem; served only through owned endpoints)
    storage_dir: str = Field(
        default="storage/uploads",
        validation_alias=AliasChoices(
            "STORAGE_DIR", "LOCAL_STORAGE_PATH"),
    )
    max_upload_mb: int = 25

    # Laya guardrail evaluator (separately deployable FastAPI service, no creds).
    laya_url: str = "http://laya:8001"
    laya_timeout_ms: int = 5000

    @field_validator("laya_url")
    @classmethod
    def _laya_url(cls, v: str) -> str:
        text = v.strip()
        if not text:
            raise ValueError("laya_url must not be empty (e.g. http://laya:8001)")
        if not (text.startswith("http://") or text.startswith("https://")):
            raise ValueError("laya_url must be an http(s) URL (e.g. http://laya:8001)")
        return text

    @field_validator("laya_timeout_ms")
    @classmethod
    def _laya_timeout_ms(cls, v: int) -> int:
        if not 100 <= v <= 30000:
            raise ValueError(f"laya_timeout_ms must be between 100 and 30000 (got {v})")
        return v

    # Embedding registry: platform default model key, resolved by name
    # against the embedding_models table (never a seed row). The local
    # default names the bge-small text space served by the separate embd
    # service; its dimensions are verified only via live probe/status,
    # never hardcoded here. Operator override via EMBEDDING_MODEL
    # (canonical) or the legacy EMBEDDING_PLATFORM_DEFAULT — same key.
    embedding_platform_default: str = Field(
        default="baai-bge-small-en-v1.5",
        validation_alias=AliasChoices(
            "EMBEDDING_MODEL", "EMBEDDING_PLATFORM_DEFAULT"),
    )

    # RAG wiring (internal services; fail closed when unreachable, never a
    # silent switch to a third-party adapter — those stay explicit configs).
    # Only the internal embd/ocr services are supported: any other value is a
    # boot-time validation error. External BYOK embeddings are per-registry
    # ``embedding_models`` rows (provider_id/credential_secret_id) routed
    # through the canonical provider-runtime; these global fields are not an
    # external routing switch and are ignored for BYOK rows.
    embedding_provider: str = "internal"
    embedding_base_url: str = Field(
        default="http://embd:8002",
        validation_alias=AliasChoices("EMBEDDING_BASE_URL", "EMBD_URL"),
    )
    ocr_provider: str = "internal"
    ocr_base_url: str = Field(
        default="http://ocr:8003",
        validation_alias=AliasChoices("OCR_BASE_URL", "OCR_URL"),
    )

    @field_validator("embedding_provider", "ocr_provider")
    @classmethod
    def _internal_provider_only(cls, v: str, info) -> str:
        text = v.strip() if isinstance(v, str) else ""
        if text != "internal":
            raise ValueError(
                f"{info.field_name} must be 'internal' (got {v!r}); only the "
                "internal embd/ocr services are supported"
            )
        return text

    @field_validator("embedding_base_url", "ocr_base_url", mode="before")
    @classmethod
    def _empty_url_uses_default(cls, v: object, info) -> object:
        # The shared .env keeps legacy third-party URL slots that may be
        # present-but-empty (e.g. OCR_BASE_URL=); empty never overrides the
        # internal default — empty still means "local default".
        if isinstance(v, str) and not v.strip():
            return cls.model_fields[info.field_name].default
        return v

    # KB ingestion / PDF raster tunables (ENV-13: boot-validated; invalid
    # values raise ConfigurationError at boot instead of silently
    # defaulting at import/request time).
    kb_max_doc_chars: int = Field(
        default=500000,
        validation_alias="KB_MAX_DOC_CHARS",
    )
    kb_max_doc_bytes: int = Field(
        default=104857600,
        validation_alias="KB_MAX_DOC_BYTES",
    )
    kb_max_chunk_chars: int = Field(
        default=8000,
        validation_alias="KB_MAX_CHUNK_CHARS",
    )
    pdf_raster_dpi: int = Field(
        default=150,
        validation_alias="PDF_RASTER_DPI",
    )
    pdf_raster_max_pages: int = Field(
        default=50,
        validation_alias="PDF_RASTER_MAX_PAGES",
    )
    pdf_raster_timeout_s: float = Field(
        default=30.0,
        validation_alias="PDF_RASTER_TIMEOUT_S",
    )

    @field_validator(
        "kb_max_doc_chars", "kb_max_doc_bytes", "kb_max_chunk_chars")
    @classmethod
    def _kb_positive(cls, v: int, info) -> int:
        if v <= 0:
            raise ValueError(f"{info.field_name} must be > 0 (got {v})")
        return v

    @field_validator("pdf_raster_dpi")
    @classmethod
    def _pdf_raster_dpi(cls, v: int) -> int:
        if not 72 <= v <= 300:
            raise ValueError(
                f"pdf_raster_dpi must be between 72 and 300 (got {v})")
        return v

    @field_validator("pdf_raster_max_pages")
    @classmethod
    def _pdf_raster_max_pages(cls, v: int) -> int:
        if v < 1:
            raise ValueError(f"pdf_raster_max_pages must be >= 1 (got {v})")
        return v

    @field_validator("pdf_raster_timeout_s")
    @classmethod
    def _pdf_raster_timeout_s(cls, v: float) -> float:
        if v <= 0:
            raise ValueError(f"pdf_raster_timeout_s must be > 0 (got {v})")
        return v

    # Logging
    log_level: str = "INFO"

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.backend_cors_origins.split(",") if o.strip()]


def normalize_origin(origin: str) -> str:
    """Single origin normalizer for the CORS allowlist and the CSRF check.

    Strips whitespace and trailing slashes so ``http://app:3000/`` and
    ``http://app:3000`` compare equal on both paths.
    """
    return origin.strip().rstrip("/")


def effective_allowed_origins(settings: Settings) -> list[str]:
    """Browser-facing origin allowlist: CORS setting plus local-dev extras.

    Single source for ``CORSMiddleware`` (every app entrypoint) and the CSRF
    Origin/Referer check, so localhost dev behavior cannot drift between the
    two. Order-preserving and de-duplicated.
    """
    seen: list[str] = []
    for raw in list(settings.cors_origins):
        origin = normalize_origin(raw)
        if origin and origin not in seen:
            seen.append(origin)
    if settings.environment == "local":
        for origin in ("http://127.0.0.1:3000", "http://172.17.0.1:3000"):
            if origin not in seen:
                seen.append(origin)
    return seen


logger = logging.getLogger(__name__)

_INTERNAL_BASE_URL_FIELDS: tuple[tuple[str, str], ...] = (
    ("provider_runtime_base_url", "PROVIDER_RUNTIME_BASE_URL"),
    ("platform_base_url", "PLATFORM_BASE_URL"),
    ("workspace_base_url", "WORKSPACE_BASE_URL"),
)
_INTERNAL_SERVICE_TOKEN_FORMAT_HINT = "32-byte hex (64 hex characters)"


def ensure_internal_service_token(settings: Settings) -> None:
    """
    Fail closed at boot when split-service auth is required but unset:
    raises ConfigurationError in prod, or whenever any split-service base
    URL is wired without a token; in unwired local dev it only warns (the
    internal routes then answer 503 per request).

    :param settings: Effective application settings.
    """
    token = settings.internal_service_token.strip()
    if token:
        if not re.fullmatch(r"[0-9a-fA-F]{64}", token):
            raise ConfigurationError(
                "INTERNAL_SERVICE_TOKEN is invalid: expected "
                f"{_INTERNAL_SERVICE_TOKEN_FORMAT_HINT}. "
                "Set INTERNAL_SERVICE_TOKEN in the environment or .env file. "
                "Refusing to boot (fail-closed)."
            )
        return
    environment = settings.environment.strip().lower()
    wired = [
        env_name
        for field_name, env_name in _INTERNAL_BASE_URL_FIELDS
        if getattr(settings, field_name, "").strip()
    ]
    if environment.startswith("prod"):
        reason = f"environment={settings.environment!r} requires it"
    elif wired:
        reason = f"{' + '.join(wired)} is set without it"
    else:
        logger.warning(
            "INTERNAL_SERVICE_TOKEN is not set; internal /internal/v1 routes "
            "will return 503 until it is configured (local dev only)"
        )
        return

    raise ConfigurationError(
        "INTERNAL_SERVICE_TOKEN is required but not set "
        f"({reason}). Set INTERNAL_SERVICE_TOKEN in the environment or .env "
        "file. Refusing to boot (fail-closed)."
    )


_PROD_SECRET_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    # Matches this repo's own dev defaults (.env.example):
    #   SECRET_KEY=local-dev-secret-key-change-in-prod-32chars!!
    #   INTERNAL_EMBED_TOKEN=INTERNAL_OCR_TOKEN=change-me-in-prod-min-32-chars
    # plus the usual committed-secret smells. Substring match on the
    # lowercased value; kept tight so real secrets never collide.
    "changeme",
    "change-me",
    "change-in-prod",
    "placeholder",
)


def _is_placeholder_secret(value: str) -> bool:
    """Blank or an obvious dev/placeholder secret (never a real secret)."""
    text = value.strip()
    if not text:
        return True
    lowered = text.lower()
    return any(marker in lowered for marker in _PROD_SECRET_PLACEHOLDER_MARKERS)


def ensure_prod_secrets(settings: Settings) -> None:
    """
    Fail closed at boot when prod runs on dev/placeholder secrets (M2).

    Non-prod (``ENVIRONMENT`` anything but ``prod*``) boots unchanged — empty
    ``JWT_SECRET`` and placeholder ``SECRET_KEY`` stay legal there so local
    dev is untouched. In prod, a blank ``jwt_secret`` or a blank/placeholder
    ``secret_key``/``jwt_secret`` refuses boot with the variable named
    (ENV-05 fail-closed pattern, same as ``ensure_internal_service_token``).

    :param settings: Effective application settings.
    """
    if not settings.environment.strip().lower().startswith("prod"):
        return
    if _is_placeholder_secret(settings.jwt_secret):
        raise ConfigurationError(
            "JWT_SECRET is required in production but is empty or a placeholder "
            f"(environment={settings.environment!r}). Set JWT_SECRET to a "
            "unique, randomly generated secret in the environment or .env "
            "file. Refusing to boot (fail-closed)."
        )
    if _is_placeholder_secret(settings.secret_key):
        raise ConfigurationError(
            "SECRET_KEY is required in production but is empty or a placeholder "
            f"(environment={settings.environment!r}). Set SECRET_KEY to a "
            "unique, randomly generated secret in the environment or .env "
            "file. Refusing to boot (fail-closed)."
        )


def ensure_provider_runtime_configured(settings: Settings) -> None:
    """Fail closed at boot when provider-runtime HTTP wiring is missing.

    Production must use ``PROVIDER_RUNTIME_BASE_URL`` to reach provider-runtime;
    the embedded in-process transport exists only for tests/offline use and is
    permitted solely with the explicit ``PROVIDER_RUNTIME_ALLOW_EMBEDDED=true``
    opt-in. A missing URL without the opt-in refuses to boot instead of silently
    executing providers in-process.
    """
    if (settings.provider_runtime_base_url or "").strip():
        return
    if settings.provider_runtime_allow_embedded:
        logger.warning(
            "PROVIDER_RUNTIME_BASE_URL is unset and PROVIDER_RUNTIME_ALLOW_EMBEDDED=true; "
            "embedded offline provider transport enabled (tests/offline only)"
        )
        return
    raise ConfigurationError(
        "PROVIDER_RUNTIME_BASE_URL is required but not set. Set it to the "
        "provider-runtime service URL, or explicitly opt into embedded offline "
        "execution with PROVIDER_RUNTIME_ALLOW_EMBEDDED=true (tests/offline "
        "only). Refusing to boot (fail-closed)."
    )


def ensure_prod_debug_off(settings: Settings) -> None:
    """
    Fail closed at boot when prod runs with debug mode on (L1).

    Refuse (``ConfigurationError``) rather than silently forcing
    ``debug=False``: debug mode enables the interactive debugger/reloader
    surface, and a silent override would hide a misconfiguration the operator
    must fix explicitly — consistent with the other prod fail-closed gates
    (``ensure_prod_secrets``, ``ensure_internal_service_token``).

    Wired explicitly in every create_app (apps/platform_app,
    apps/runtime_app lifespan) next to
    ``ensure_prod_secrets`` / ``ensure_internal_service_token``;
    ``get_settings()`` below also enforces it so every entry point —
    lifespan, scheduler jobs, tests — refuses prod+debug even if the
    explicit call is missed.
    """
    if settings.environment.strip().lower().startswith("prod") and settings.debug:
        raise ConfigurationError(
            "DEBUG must be false in production "
            f"(environment={settings.environment!r}). Set DEBUG=false in the "
            "environment or .env file. Refusing to boot (fail-closed)."
        )


@lru_cache
def get_settings() -> Settings:
    """Process-wide cached Settings; also enforces the prod debug-off gate."""
    settings = Settings()
    ensure_prod_debug_off(settings)
    return settings
