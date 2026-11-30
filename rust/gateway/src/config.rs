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
    pub evaluator_timeout_ms: u64,
    /// Shared internal bearer for provider-runtime/platform-workspace (`INTERNAL_SERVICE_TOKEN`).
    /// BUG-1: empty ⇒ internal calls fail closed 503 (never sent bare).
    pub internal_service_token: String,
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

impl Settings {
    pub fn from_env() -> Self {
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
        Self {
            project_name: env_or("PROJECT_NAME", "ToLLma"),
            environment: env_or("ENVIRONMENT", "local"),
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
            evaluator_timeout_ms: env_u64("EVALUATOR_TIMEOUT_MS", 5000),
            internal_service_token: env_or("INTERNAL_SERVICE_TOKEN", ""),
            log_level: env_or("LOG_LEVEL", "INFO"),
        }
    }

    /// `min(remaining_deadline, family_timeout)` — ADR-06 §3 family table lives
    /// in [`crate::breaker::provider_timeout`]; this only applies the min.
    pub fn call_timeout_secs(&self, deadline_remaining_ms: u64, family_timeout_secs: f64) -> f64 {
        (deadline_remaining_ms as f64 / 1000.0)
            .min(family_timeout_secs)
            .max(0.001)
    }
}

pub fn init_tracing(level: &str) {
    use tracing_subscriber::{fmt, EnvFilter};
    let filter = EnvFilter::try_new(level).unwrap_or_else(|_| EnvFilter::new("info"));
    let _ = fmt().with_env_filter(filter).json().try_init();
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn call_timeout_takes_minimum() {
        let s = Settings {
            default_deadline_ms: 120_000,
            ..test_settings()
        };
        assert!((s.call_timeout_secs(5_000, 120.0) - 5.0).abs() < 1e-9);
        assert!((s.call_timeout_secs(300_000, 120.0) - 120.0).abs() < 1e-9);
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
            evaluator_timeout_ms: 5000,
            internal_service_token: "test-internal".into(),
            log_level: "INFO".into(),
        }
    }
}
