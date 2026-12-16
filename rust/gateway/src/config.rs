//! Env-based settings mirroring the documented Python `Settings`
//! (`backend/src/tollms/core/config.py`). Only gateway-relevant knobs.

use std::env;

#[derive(Debug, Clone)]
pub struct Settings {
    pub project_name: String,
    pub environment: String,
    pub bind_addr: String,
    pub service_identity: String,
    /// Valkey URL, e.g. `redis://localhost:6379/0`.
    pub valkey_url: String,
    pub cache_enabled: bool,
    pub invoke_base_url: String,
    pub broker_base_url: String,
    pub catalog_base_url: String,
    /// Default edge deadline budget (ms) when the client sends none.
    pub default_deadline_ms: u64,
    /// Default unary internal-call timeout (ms): Python transport 50s
    /// (`services/clients/transport.py::_INTERNAL_TIMEOUT_S`). Clamped by the
    /// request deadline when one is known.
    pub internal_timeout_ms: u64,
    pub evaluator_timeout_ms: u64,
    /// Shared internal bearer for provider-runtime/platform-workspace (`INTERNAL_SERVICE_TOKEN`).
    /// BUG-1: empty ⇒ internal calls fail closed 503 (never sent bare).
    pub internal_service_token: String,
    /// Browser-facing CORS allowlist, same policy source as Python
    /// (`effective_allowed_origins`: `BACKEND_CORS_ORIGINS` + local extras).
    pub cors_allowed_origins: Vec<String>,
    pub log_level: String,
}

fn env_or(key: &str, default: &str) -> String {
    env::var(key).unwrap_or_else(|_| default.to_string())
}

fn env_u64(key: &str, default: u64) -> u64 {
    env::var(key)
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(default)
}

/// Default unary internal-call timeout (ms), matching the Python transport
/// (`services/clients/transport.py::_INTERNAL_TIMEOUT_S = 50.0`).
pub const DEFAULT_INTERNAL_TIMEOUT_MS: u64 = 50_000;

/// Gateway CORS preflight `max-age` (`apps/gateway_app/main.py:118`).
pub const CORS_MAX_AGE_SECS: u64 = 86_400;

/// Gateway `Permissions-Policy` variant (`api/middleware.py:32`): omits the
/// trailing `geolocation=()` the monolith/platform keeps.
pub const GATEWAY_PERMISSIONS_POLICY: &str = "camera=(), microphone=(), geolocation()";
/// Gateway HSTS value (`api/middleware.py:34`): spells `includeSubdomains`
/// (lowercase `d`); prod-only like Python.
pub const GATEWAY_HSTS_VALUE: &str = "max-age=31536000; includeSubdomains";
/// CSP for API surfaces (`api/middleware.py:76`).
pub const GATEWAY_CSP_VALUE: &str = "default-src 'none'; frame-ancestors 'none'";

/// Single origin normalizer (`core/config.py:306-312`): strip whitespace and
/// trailing slashes so `http://app:3000/` and `http://app:3000` compare equal.
pub fn normalize_origin(origin: &str) -> String {
    origin.trim().trim_end_matches('/').to_string()
}

/// Browser-facing origin allowlist (`core/config.py:315-331`): the CORS
/// setting plus local-dev extras, order-preserving and de-duplicated. The
/// `local` match is exact, like Python.
pub fn effective_allowed_origins(raw: &str, environment: &str) -> Vec<String> {
    let mut seen: Vec<String> = vec![];
    for part in raw.split(',') {
        let origin = normalize_origin(part);
        if !origin.is_empty() && !seen.contains(&origin) {
            seen.push(origin);
        }
    }
    if environment == "local" {
        for extra in ["http://127.0.0.1:3000", "http://172.17.0.1:3000"] {
            if !seen.iter().any(|o| o == extra) {
                seen.push(extra.to_string());
            }
        }
    }
    seen
}

/// Clamp the internal-call timeout: the configured default, shortened by the
/// request deadline when one is known (`min`, never below 1ms).
pub fn clamp_internal_timeout(
    default_ms: u64,
    request_deadline_ms: Option<u64>,
) -> std::time::Duration {
    std::time::Duration::from_millis(
        default_ms
            .min(request_deadline_ms.unwrap_or(u64::MAX))
            .max(1),
    )
}

/// Clamp the remote guardrail-evaluator call timeout to the tightest of
/// `EVALUATOR_TIMEOUT_MS`, the internal-call default, and the request deadline
/// (`min`, never below 1ms).
pub fn clamp_evaluator_timeout(
    evaluator_timeout_ms: u64,
    internal_timeout_ms: u64,
    request_deadline_ms: Option<u64>,
) -> std::time::Duration {
    let call_ms = clamp_internal_timeout(internal_timeout_ms, request_deadline_ms)
        .as_millis()
        .min(u128::from(u64::MAX)) as u64;
    std::time::Duration::from_millis(evaluator_timeout_ms.min(call_ms).max(1))
}

/// Known `ENVIRONMENT` values (SEC-05): a prod deploy left at the wrong
/// environment widens trust (local CORS extras), so unknown values refuse
/// boot with an actionable message. `prod*` (any case) is prod, like Python
/// (`core/config.py::ensure_prod_secrets` / `ensure_internal_service_token`).
pub const KNOWN_ENVIRONMENTS: &[&str] = &["local", "dev", "test", "staging", "prod", "production"];

/// Secrets that must be real (non-placeholder) in production. Enumerated in
/// every prod boot error so the operator knows the full required set.
pub const REQUIRED_PROD_VARS: &[&str] = &["SERVICE_JWT_SECRET", "INTERNAL_SERVICE_TOKEN"];

/// Placeholder markers: the same tight substring set as Python
/// (`core/config.py::_PROD_SECRET_PLACEHOLDER_MARKERS`), so a real secret
/// never collides.
const PLACEHOLDER_MARKERS: &[&str] = &["changeme", "change-me", "change-in-prod", "placeholder"];

/// `true` when `ENVIRONMENT` selects production (trimmed, case-insensitive
/// `prod*` prefix — covers `prod`, `production`, `PROD`, `prod-eu`).
pub fn is_prod_environment(environment: &str) -> bool {
    environment.trim().to_lowercase().starts_with("prod")
}

/// Blank or an obvious dev/placeholder secret (never a real secret).
/// Mirrors Python `_is_placeholder_secret`: blank counts as placeholder.
pub fn is_placeholder_secret(value: &str) -> bool {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return true;
    }
    let lowered = trimmed.to_lowercase();
    PLACEHOLDER_MARKERS
        .iter()
        .any(|marker| lowered.contains(marker))
}

/// Reject unknown `ENVIRONMENT` values with an actionable message naming the
/// received value and the accepted set. `prod*` (any case) is accepted as prod.
pub fn validate_environment(environment: &str) -> Result<(), String> {
    let normalized = environment.trim().to_lowercase();
    if normalized.starts_with("prod") || KNOWN_ENVIRONMENTS.contains(&normalized.as_str()) {
        return Ok(());
    }
    Err(format!(
        "ENVIRONMENT={environment:?} is unknown: set ENVIRONMENT to one of {} \
         (or a prod* variant such as prod-eu). Refusing to boot (fail-closed).",
        KNOWN_ENVIRONMENTS.join(", ")
    ))
}

/// Fail closed at boot when prod runs on placeholder/default secrets.
/// Non-prod boots unchanged (returns `Ok`) so local dev stays frictionless.
/// Never warns-and-continues in prod: every prod placeholder is an `Err`.
/// Secret values are never echoed in the message.
pub fn validate_prod_secrets(
    environment: &str,
    service_jwt_secret: &str,
    internal_service_token: &str,
) -> Result<(), String> {
    if !is_prod_environment(environment) {
        return Ok(());
    }
    if is_placeholder_secret(service_jwt_secret) {
        return Err(format!(
            "SERVICE_JWT_SECRET is required in production but is empty or a placeholder \
             (environment={environment:?}). Set SERVICE_JWT_SECRET to a unique, randomly \
             generated secret. Required production variables: {}. \
             Refusing to boot (fail-closed).",
            REQUIRED_PROD_VARS.join(", ")
        ));
    }
    if is_placeholder_secret(internal_service_token) {
        return Err(format!(
            "INTERNAL_SERVICE_TOKEN is required in production but is empty or a placeholder \
             (environment={environment:?}). Set INTERNAL_SERVICE_TOKEN to a unique, randomly \
             generated secret. Required production variables: {}. \
             Refusing to boot (fail-closed).",
            REQUIRED_PROD_VARS.join(", ")
        ));
    }
    Ok(())
}

/// `SPEND_SNAPSHOT_URL` shape: a trimmed `http(s)://` endpoint serving
/// `GET /internal/v1/spend-snapshot`. Unset/empty stays legal (pre-cutover
/// Valkey fallback); a set-but-malformed value warns at startup and fails the
/// spend gate closed with 503 at first use (never panic, never silent
/// fallback). The URL carries no secret material, but the value is still
/// never echoed.
pub fn is_valid_spend_snapshot_url(url: &str) -> bool {
    // m1: scheme match is case-insensitive (`HTTP://` accepted).
    let text = url.trim().to_lowercase();
    let rest = text
        .strip_prefix("http://")
        .or_else(|| text.strip_prefix("https://"));
    match rest {
        Some(after) => !after.is_empty() && !after.chars().any(char::is_whitespace),
        None => false,
    }
}

/// Fail-closed gate for `SPEND_SNAPSHOT_URL` (existing `validate_*` style:
/// `Result<(), String>`, actionable message, never echoes the value, never
/// panics). `None`/blank ⇒ `Ok` (Valkey fallback stays legal pre-cutover);
/// malformed ⇒ `Err` (warn-at-startup + fail-closed-503-at-first-use via
/// `SpendSource::Misconfigured`; NOT wired into `Settings::validate`).
/// This function is a pure gate: it is not wired into `Settings::validate`,
/// so a malformed value does not refuse boot. `HttpPorts::new` maps it to
/// `SpendSource::Misconfigured` instead (warn at startup, fail-closed 503
/// at first spend use). Refusing to bind would need a Settings field.
pub fn validate_spend_snapshot_url(raw: Option<&str>) -> Result<(), String> {
    match raw.map(str::trim).filter(|s| !s.is_empty()) {
        None => Ok(()),
        Some(url) if is_valid_spend_snapshot_url(url) => Ok(()),
        Some(_) => Err(
            "SPEND_SNAPSHOT_URL is invalid: expected an http(s) URL for the \
             platform-workspace spend-snapshot endpoint (e.g. \
             http://platform-workspace:8000/internal/v1/spend-snapshot). Unset it \
             for the pre-cutover Valkey fallback, or set a valid URL. The \
             gateway logs a warning at startup and the spend gate fails closed \
             503 until it is unset or fixed."
                .to_string(),
        ),
    }
}

/// Expected `INTERNAL_SERVICE_TOKEN` shape, mirroring Python
/// (`core/config.py::_INTERNAL_SERVICE_TOKEN_FORMAT_HINT`): 32-byte hex.
pub const SERVICE_TOKEN_FORMAT_HINT: &str = "32-byte hex (64 hex characters)";

/// `true` when the token has the required 32-byte-hex shape (64 hex chars,
/// trimmed) — the same predicate as Python `re.fullmatch(r"[0-9a-fA-F]{64}")`.
pub fn is_valid_service_token_format(token: &str) -> bool {
    let text = token.trim();
    text.len() == 64 && text.bytes().all(|b| b.is_ascii_hexdigit())
}

/// Refuse boot on a set-but-malformed token in every mode, like Python
/// `ensure_internal_service_token` (`config.py:376-385`): the format check
/// runs before any environment branching, so a malformed token refuses even
/// in local dev. Blank stays legal off-prod (BUG-1 per-request 503); blank in
/// prod is refused by `validate_prod_secrets`. Never echoes the value.
pub fn validate_service_token_format(internal_service_token: &str) -> Result<(), String> {
    if internal_service_token.trim().is_empty()
        || is_valid_service_token_format(internal_service_token)
    {
        return Ok(());
    }
    Err(format!(
        "INTERNAL_SERVICE_TOKEN is invalid: expected {SERVICE_TOKEN_FORMAT_HINT}. \
         Set INTERNAL_SERVICE_TOKEN in the environment or .env file. \
         Refusing to boot (fail-closed)."
    ))
}

/// Deliberate omission — Python's wired-split gate (`config.py:387-391,394-395,403-407`:
/// non-prod + any split-service base URL set without a token refuses boot) is
/// NOT ported, for two gateway-specific reasons:
/// (1) the gateway defaults all three upstream URLs to live addresses
/// (`Settings::from_env`), so field-nonempty "wired" detection is always true
/// and cannot tell operator-wired from default;
/// (2) env-presence detection would misfire on the shipped compose wiring,
/// which hardcodes all three URLs into the `gateway` service environment
/// while leaving the token blank by default — porting it would refuse dev
/// boot and break the documented BUG-1 contract (empty token legal
/// off-prod, per-request 503).
/// The safety property still holds without the boot gate: the edge never sends
/// internal calls bare — an empty token fails each call closed with 503.
pub const WIRED_SPLIT_GATE_OMITTED: &str = "see validate_prod_secrets omission note";

/// Enumerated required production variables (for operators and boot errors).
pub fn required_prod_vars() -> &'static [&'static str] {
    REQUIRED_PROD_VARS
}

impl Settings {
    pub fn from_env() -> Self {
        // Bound once: the CORS allowlist extras key on this exact value.
        let valkey_url = env::var("VALKEY_URL").unwrap_or_else(|_| {
            let host = env_or("VALKEY_HOST", "localhost");
            let port = env_or("VALKEY_PORT", "6379");
            let db = env_or("VALKEY_DB", "0");
            let pw = env::var("VALKEY_PASSWORD").unwrap_or_default();
            if pw.is_empty() {
                format!("redis://{host}:{port}/{db}")
            } else {
                format!("redis://:{pw}@{host}:{port}/{db}")
            }
        });
        let version = env!("CARGO_PKG_VERSION");
        let environment = env_or("ENVIRONMENT", "local");
        let cors_allowed_origins = {
            let raw = env_or("BACKEND_CORS_ORIGINS", "http://localhost:3000");
            effective_allowed_origins(&raw, &environment)
        };
        Self {
            project_name: env_or("PROJECT_NAME", "ToLLma"),
            environment,
            bind_addr: env_or("BIND_ADDR", "0.0.0.0:8000"),
            service_identity: env_or("SERVICE_IDENTITY", &format!("gateway/{version}")),
            valkey_url,
            cache_enabled: env::var("CACHE_ENABLED")
                .map(|v| v != "0" && v.to_lowercase() != "false")
                .unwrap_or(true),
            invoke_base_url: env_or("PROVIDER_RUNTIME_BASE_URL", "http://provider-runtime:8000"),
            broker_base_url: env_or("PLATFORM_BASE_URL", "http://platform-workspace:8000"),
            catalog_base_url: env_or("WORKSPACE_BASE_URL", "http://platform-workspace:8000"),
            default_deadline_ms: env_u64("DEFAULT_DEADLINE_MS", 120_000),
            internal_timeout_ms: env_u64("INTERNAL_TIMEOUT_MS", DEFAULT_INTERNAL_TIMEOUT_MS),
            evaluator_timeout_ms: env_u64("EVALUATOR_TIMEOUT_MS", 5000),
            internal_service_token: env_or("INTERNAL_SERVICE_TOKEN", ""),
            cors_allowed_origins,
            log_level: env_or("LOG_LEVEL", "INFO"),
        }
    }

    /// Boot validation: unknown `ENVIRONMENT` rejected in every mode;
    /// set-but-malformed service token refused in every mode (Python
    /// `ensure_internal_service_token` order: format before environment);
    /// placeholder/default secrets refused in prod (never warn-and-continue).
    /// Non-prod boots unchanged — blank token and placeholder secrets stay
    /// legal there (wired-split gate deliberately omitted, see
    /// `WIRED_SPLIT_GATE_OMITTED`).
    pub fn validate(&self, service_jwt_secret: &str) -> Result<(), String> {
        validate_environment(&self.environment)?;
        validate_service_token_format(&self.internal_service_token)?;
        validate_prod_secrets(
            &self.environment,
            service_jwt_secret,
            &self.internal_service_token,
        )
    }

    /// `min(remaining_deadline, family_timeout)` — ADR-06 §3 family table lives
    /// in [`crate::breaker::provider_timeout`]; this only applies the min.
    pub fn call_timeout_secs(&self, deadline_remaining_ms: u64, family_timeout_secs: f64) -> f64 {
        (deadline_remaining_ms as f64 / 1000.0)
            .min(family_timeout_secs)
            .max(0.001)
    }

    /// Effective provider invoke timeout. An explicit inbound `X-Deadline-Ms`
    /// clamps the provider family timeout; with no inbound deadline the
    /// family timeout governs, so `DEFAULT_DEADLINE_MS` (120s) never
    /// truncates Gemini/Vertex (180s) or Bedrock (300s). Never below 1ms.
    pub fn provider_invoke_timeout_secs(
        &self,
        explicit_remaining_ms: Option<u64>,
        family_timeout_secs: f64,
    ) -> f64 {
        match explicit_remaining_ms {
            Some(ms) => self.call_timeout_secs(ms, family_timeout_secs),
            None => family_timeout_secs.max(0.001),
        }
    }
}

pub fn init_tracing(level: &str) {
    use tracing_subscriber::{fmt, EnvFilter};
    let filter = EnvFilter::try_new(level).unwrap_or_else(|_| EnvFilter::new("info"));
    let _ = fmt().with_env_filter(filter).json().try_init();
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    #[test]
    fn internal_timeout_defaults_to_50s_and_clamps_to_deadline() {
        use std::time::Duration;
        let default = DEFAULT_INTERNAL_TIMEOUT_MS;
        // No request deadline: the Python transport default (50 s), never 50 ms.
        assert_eq!(
            clamp_internal_timeout(default, None),
            Duration::from_millis(50_000)
        );
        // Shorter request deadline wins.
        assert_eq!(
            clamp_internal_timeout(default, Some(1_500)),
            Duration::from_millis(1_500)
        );
        // Longer request deadline never raises the default.
        assert_eq!(
            clamp_internal_timeout(default, Some(120_000)),
            Duration::from_millis(50_000)
        );
        // Degenerate deadline floors at 1 ms (never a zero timeout).
        assert_eq!(
            clamp_internal_timeout(default, Some(0)),
            Duration::from_millis(1)
        );
    }
    // Strong test-only secrets: contain none of the placeholder markers.
    const STRONG_SERVICE_SECRET: &str = "9f8e7d6c5b4a3928173645a6b7c8d9e0f1a2b3c4";
    const STRONG_INTERNAL_TOKEN: &str = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4";
    // 64-hex test-only tokens (32-byte hex, backend `test_env05_boot_gate` spelling).
    const VALID_HEX_TOKEN: &str =
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    const VALID_HEX_TOKEN_UPPER: &str =
        "ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789";

    #[test]
    fn unknown_environment_refuses_with_actionable_message() {
        // Every known value boots (prod* variants included, any case).
        for env in [
            "local",
            "dev",
            "test",
            "staging",
            "prod",
            "production",
            "PROD",
            "prod-eu",
            "PROD-STAGING",
            "  prod  ",
        ] {
            assert!(validate_environment(env).is_ok(), "env {env:?} should boot");
        }
        // Unknown values refuse, naming ENVIRONMENT and the accepted set.
        for env in ["", "   ", "banana", "development", "stage", "local2"] {
            let err = validate_environment(env).expect_err("env should refuse boot");
            assert!(err.contains("ENVIRONMENT"), "names the variable: {err}");
            assert!(err.contains("local"), "lists accepted values: {err}");
        }
    }
    #[test]
    fn prod_prefix_matches_python_oracle() {
        // `ensure_prod_secrets` / `ensure_internal_service_token` select prod by
        // `strip().lower().startswith("prod")`.
        for env in ["prod", "production", "PROD", "prod-eu", "PROD-STAGING"] {
            assert!(is_prod_environment(env), "env {env:?} is prod");
        }
        for env in ["local", "dev", "test", "staging", "", "banana"] {
            assert!(!is_prod_environment(env), "env {env:?} is not prod");
        }
    }
    #[test]
    fn placeholder_matrix_matches_python_markers() {
        for secret in [
            "",
            "   ",
            "changeme-12345",
            "CHANGEME",
            "foo-change-me-bar",
            "local-dev-secret-key-change-in-prod-32chars!!",
            "a placeholder value",
        ] {
            assert!(is_placeholder_secret(secret), "{secret:?} is a placeholder");
        }
        for secret in [
            STRONG_SERVICE_SECRET,
            STRONG_INTERNAL_TOKEN,
            "test-internal",
        ] {
            assert!(
                !is_placeholder_secret(secret),
                "{secret:?} is a real secret"
            );
        }
    }
    #[test]
    fn prod_placeholder_secrets_refuse_boot_naming_the_variable() {
        // Blank/placeholder SERVICE_JWT_SECRET refuses, naming it and
        // enumerating the required prod set — without echoing the value.
        for secret in ["", "   ", "changeme-12345"] {
            let err = validate_prod_secrets("prod", secret, STRONG_INTERNAL_TOKEN)
                .expect_err("empty/placeholder service secret must refuse");
            assert!(err.contains("SERVICE_JWT_SECRET"), "{err}");
            assert!(
                err.contains("INTERNAL_SERVICE_TOKEN"),
                "enumerates prod vars: {err}"
            );
            assert!(!err.contains("changeme"), "never echoes the value: {err}");
        }
        // Strong service secret but blank/placeholder internal token refuses.
        for token in ["", "   ", "change-me-in-prod"] {
            let err = validate_prod_secrets("prod", STRONG_SERVICE_SECRET, token)
                .expect_err("empty/placeholder internal token must refuse");
            assert!(err.contains("INTERNAL_SERVICE_TOKEN"), "{err}");
        }
        // The repo dev-default placeholder refuses in prod, like Python.
        let err = validate_prod_secrets(
            "production",
            STRONG_SERVICE_SECRET,
            "local-dev-secret-key-change-in-prod-32chars!!",
        )
        .expect_err("dev-default placeholder must refuse in prod");
        assert!(err.contains("INTERNAL_SERVICE_TOKEN"), "{err}");
        // Both strong: boots.
        assert!(
            validate_prod_secrets("prod", STRONG_SERVICE_SECRET, STRONG_INTERNAL_TOKEN).is_ok()
        );
        assert!(validate_prod_secrets(
            "PROD-STAGING",
            STRONG_SERVICE_SECRET,
            STRONG_INTERNAL_TOKEN
        )
        .is_ok());
    }
    #[test]
    fn nonprod_empty_or_placeholder_boots_unchanged() {
        // Dev stays frictionless: empty/placeholder secrets stay legal off prod.
        for env in ["local", "dev", "test", "staging"] {
            assert!(
                validate_prod_secrets(env, "", "").is_ok(),
                "env {env:?} boots"
            );
            assert!(
                validate_prod_secrets(env, "changeme-12345", "placeholder").is_ok(),
                "env {env:?} boots"
            );
        }
    }
    #[test]
    fn service_token_format_matches_python_fullmatch() {
        // Python: `re.fullmatch(r"[0-9a-fA-F]{64}")` on the stripped token.
        for token in [
            VALID_HEX_TOKEN,
            VALID_HEX_TOKEN_UPPER,
            "  0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef  ",
        ] {
            assert!(is_valid_service_token_format(token), "{token:?} is 64-hex");
        }
        let short62 = "ab".repeat(31);
        let bad_tail64 = "ab".repeat(32) + "zz";
        let z64 = "z".repeat(64);
        let malformed: Vec<&str> = vec![
            "",
            "   ",
            "short",
            "test-internal",
            "changeme-12345",
            short62.as_str(),
            bad_tail64.as_str(),
            z64.as_str(),
        ];
        for token in malformed {
            assert!(
                !is_valid_service_token_format(token),
                "{token:?} is malformed"
            );
        }
    }
    #[test]
    fn malformed_token_refuses_boot_in_every_mode() {
        // Python `ensure_internal_service_token` checks the format before any
        // environment branching, so the pure gate is env-independent: a
        // set-but-malformed token refuses even in dev. Per-mode coverage lives
        // in `settings_validate_refuses_malformed_token_off_prod` (non-prod)
        // and the prod `validate()` path below.
        let malformed62 = "ab".repeat(31);
        let malformed64 = "ab".repeat(32) + "zz";
        let z64 = "z".repeat(64);
        let malformed: Vec<&str> = vec![
            "short",
            "test-internal",
            "changeme-12345",
            malformed62.as_str(),
            malformed64.as_str(),
            z64.as_str(),
        ];
        for token in malformed {
            let err =
                validate_service_token_format(token).expect_err("malformed token must refuse");
            assert!(err.contains("INTERNAL_SERVICE_TOKEN"), "{err}");
            assert!(err.contains("64 hex"), "names the expected shape: {err}");
            assert!(!err.contains(token), "never echoes the value: {err}");
        }
        // Blank stays legal here (prod-blank is refused by the prod gate);
        // valid hex boots.
        assert!(validate_service_token_format("").is_ok());
        assert!(validate_service_token_format("   ").is_ok());
        assert!(validate_service_token_format(VALID_HEX_TOKEN).is_ok());
        assert!(validate_service_token_format(VALID_HEX_TOKEN_UPPER).is_ok());
        assert_eq!(SERVICE_TOKEN_FORMAT_HINT, "32-byte hex (64 hex characters)");
    }
    #[test]
    fn settings_validate_refuses_malformed_token_off_prod() {
        // Format gate runs before the environment branch (Python order): every
        // non-prod mode + a set-but-malformed token refuses; blank or 64-hex
        // boots.
        for env in ["local", "dev", "test", "staging"] {
            let mut s = test_settings();
            s.environment = env.into();
            s.internal_service_token = "test-internal".into();
            let err = s
                .validate(STRONG_SERVICE_SECRET)
                .expect_err("malformed token must refuse off-prod");
            assert!(err.contains("INTERNAL_SERVICE_TOKEN"), "{err}");
        }
        let mut s = test_settings();
        s.environment = "local".into();
        s.internal_service_token = VALID_HEX_TOKEN.into();
        assert!(s.validate(STRONG_SERVICE_SECRET).is_ok());
        // Prod + malformed non-blank token refuses via the format gate (same
        // refusal Python emits; never echoes the value).
        s.environment = "prod".into();
        s.internal_service_token = "test-internal".into();
        let err = s
            .validate(STRONG_SERVICE_SECRET)
            .expect_err("malformed token must refuse in prod");
        assert!(err.contains("64 hex"), "{err}");
        assert!(!err.contains("test-internal"), "{err}");
    }
    #[test]
    fn settings_validate_nonprod_wired_defaults_boot_without_token() {
        // Pins the deliberate wired-split omission (`WIRED_SPLIT_GATE_OMITTED`):
        // upstream URLs at their defaults yet no token still boots off-prod
        // (BUG-1 per-request 503), because field-nonempty cannot tell
        // operator-wired from default and compose hardcodes the URLs anyway.
        let mut s = test_settings();
        s.environment = "local".into();
        s.internal_service_token = "".into();
        assert!(!s.invoke_base_url.is_empty());
        assert!(!s.broker_base_url.is_empty());
        assert!(!s.catalog_base_url.is_empty());
        assert!(s.validate(STRONG_SERVICE_SECRET).is_ok());
    }
    #[test]
    fn required_prod_vars_enumerates_both_secrets() {
        assert_eq!(
            required_prod_vars(),
            &["SERVICE_JWT_SECRET", "INTERNAL_SERVICE_TOKEN"]
        );
    }
    #[test]
    fn settings_validate_rejects_unknown_env_first() {
        let mut s = test_settings();
        s.environment = "banana".into();
        let err = s
            .validate(STRONG_SERVICE_SECRET)
            .expect_err("unknown env must refuse");
        assert!(err.contains("ENVIRONMENT"), "{err}");
    }
    #[test]
    fn settings_validate_prod_needs_both_real_secrets() {
        let mut s = test_settings();
        s.environment = "prod".into();
        s.internal_service_token = "".into();
        let err = s
            .validate(STRONG_SERVICE_SECRET)
            .expect_err("blank internal token must refuse in prod");
        assert!(err.contains("INTERNAL_SERVICE_TOKEN"), "{err}");
        s.internal_service_token = VALID_HEX_TOKEN.into();
        assert!(s.validate(STRONG_SERVICE_SECRET).is_ok());
    }
    #[test]
    fn settings_validate_nonprod_stays_frictionless() {
        let mut s = test_settings();
        s.environment = "local".into();
        s.internal_service_token = "".into();
        assert!(s.validate("").is_ok());
    }
    #[test]
    fn evaluator_timeout_clamps_to_evaluator_internal_and_deadline() {
        use std::time::Duration;
        // Evaluator cap wins over a longer internal default with no deadline.
        assert_eq!(
            clamp_evaluator_timeout(5_000, 50_000, None),
            Duration::from_millis(5_000)
        );
        // Internal default is tighter than the evaluator cap.
        assert_eq!(
            clamp_evaluator_timeout(5_000, 2_000, None),
            Duration::from_millis(2_000)
        );
        // Request deadline is tighter than either configured value.
        assert_eq!(
            clamp_evaluator_timeout(5_000, 50_000, Some(100)),
            Duration::from_millis(100)
        );
        // A longer deadline never raises the evaluator or internal cap.
        assert_eq!(
            clamp_evaluator_timeout(5_000, 50_000, Some(120_000)),
            Duration::from_millis(5_000)
        );
        // Degenerate zero deadline floors at 1ms.
        assert_eq!(
            clamp_evaluator_timeout(5_000, 50_000, Some(0)),
            Duration::from_millis(1)
        );
    }
    #[test]
    fn call_timeout_takes_minimum() {
        let s = Settings {
            default_deadline_ms: 120_000,
            ..test_settings()
        };
        assert!((s.call_timeout_secs(5_000, 120.0) - 5.0).abs() < 1e-9);
        assert!((s.call_timeout_secs(300_000, 120.0) - 120.0).abs() < 1e-9);
        // No explicit inbound deadline: the family timeout governs, never the
        // 120s default (Gemini/Vertex 180s, Bedrock 300s).
        assert!((s.provider_invoke_timeout_secs(None, 180.0) - 180.0).abs() < 1e-9);
        assert!((s.provider_invoke_timeout_secs(None, 300.0) - 300.0).abs() < 1e-9);
        // Explicit deadline clamps the family, longer or shorter.
        assert!((s.provider_invoke_timeout_secs(Some(5_000), 180.0) - 5.0).abs() < 1e-9);
        assert!((s.provider_invoke_timeout_secs(Some(120_000), 180.0) - 120.0).abs() < 1e-9);
        assert!((s.provider_invoke_timeout_secs(Some(600_000), 300.0) - 300.0).abs() < 1e-9);
        // Zero/degenerate remaining budget floors at 1ms, never zero.
        assert!((s.provider_invoke_timeout_secs(Some(0), 180.0) - 0.001).abs() < 1e-9);
    }
    #[test]
    fn origins_policy_matches_python() {
        // `core/config.py:306-331`: normalize, dedupe, local extras.
        assert_eq!(normalize_origin("  http://app:3000/ "), "http://app:3000");
        assert_eq!(normalize_origin(""), "");
        assert_eq!(
            effective_allowed_origins("http://a:3000/, http://a:3000 , ,http://b:3000", "test"),
            vec!["http://a:3000".to_string(), "http://b:3000".to_string()]
        );
        // Non-local: no extras, empty stays empty.
        assert!(effective_allowed_origins("", "test").is_empty());
        assert!(effective_allowed_origins("", "prod").is_empty());
        // Local: the two dev extras, never duplicated.
        assert_eq!(
            effective_allowed_origins("http://localhost:3000", "local"),
            vec![
                "http://localhost:3000".to_string(),
                "http://127.0.0.1:3000".to_string(),
                "http://172.17.0.1:3000".to_string(),
            ]
        );
    }
    #[test]
    fn spend_snapshot_url_validation_matrix() {
        // Unset/blank/whitespace-only ⇒ Ok (pre-cutover Valkey fallback stays legal).
        for raw in [None, Some(""), Some("   "), Some(" \t\n ")] {
            assert!(
                validate_spend_snapshot_url(raw).is_ok(),
                "raw {raw:?} stays legal"
            );
        }
        // http/https with a host ⇒ Ok (scheme match is case-insensitive, m1).
        for raw in [
            "http://platform-workspace:8000/internal/v1/spend-snapshot",
            "https://broker.internal/spend-snapshot",
            "HTTP://broker.internal/spend-snapshot",
            "  https://broker.internal/spend  ",
        ] {
            assert!(is_valid_spend_snapshot_url(raw), "{raw:?} is valid");
            assert!(
                validate_spend_snapshot_url(Some(raw)).is_ok(),
                "{raw:?} stays legal"
            );
        }
        // Wrong scheme, bare host, empty-after-scheme, embedded whitespace ⇒ Err.
        for raw in [
            "ftp://canary-xyz-999.internal/spend",
            "platform-workspace:8000/internal/v1/spend-snapshot",
            "http://",
            "https://",
            "http://broker.internal/spend snapshot",
            "http://broker.internal/	tab",
        ] {
            assert!(!is_valid_spend_snapshot_url(raw), "{raw:?} is malformed");
            assert!(
                validate_spend_snapshot_url(Some(raw)).is_err(),
                "{raw:?} must fail closed"
            );
        }
        // The refusal never echoes the value (canary token must not appear).
        let err = validate_spend_snapshot_url(Some("ftp://canary-xyz-999.internal/spend"))
            .expect_err("malformed URL must fail");
        assert!(!err.contains("canary-xyz-999"), "echoed the value: {err}");
        assert!(
            err.contains("SPEND_SNAPSHOT_URL"),
            "names the variable: {err}"
        );
    }
    pub fn test_settings() -> Settings {
        Settings {
            project_name: "t".into(),
            environment: "test".into(),
            bind_addr: "127.0.0.1:0".into(),
            service_identity: "gateway/0.1.0".into(),
            valkey_url: "redis://localhost:6379/0".into(),
            cache_enabled: false,
            invoke_base_url: "http://invoke".into(),
            broker_base_url: "http://broker".into(),
            catalog_base_url: "http://catalog".into(),
            default_deadline_ms: 120_000,
            internal_timeout_ms: 50_000,
            evaluator_timeout_ms: 5000,
            internal_service_token: "test-internal".into(),
            cors_allowed_origins: vec!["http://localhost:3000".into()],
            log_level: "INFO".into(),
        }
    }
}
