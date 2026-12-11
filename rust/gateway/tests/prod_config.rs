//! RW-16 prod-config boot gates through the public `gateway::config` API.
//! Pure-function matrices only: no process-env mutation, no boot, no network.

use gateway::config::{
    is_placeholder_secret, is_prod_environment, required_prod_vars, validate_environment,
    validate_prod_secrets, validate_service_token_format, SERVICE_TOKEN_FORMAT_HINT,
};

// Test-only secrets: contain none of the placeholder markers.
const STRONG_SERVICE_SECRET: &str = "9f8e7d6c5b4a3928173645a6b7c8d9e0f1a2b3c4";
const STRONG_INTERNAL_TOKEN: &str = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4";

#[test]
fn unknown_environment_refuses_with_actionable_message() {
    for env in [
        "local",
        "dev",
        "test",
        "staging",
        "prod",
        "production",
        "PROD",
        "prod-eu",
    ] {
        assert!(validate_environment(env).is_ok(), "env {env:?} should boot");
    }
    assert!(is_prod_environment("prod-eu"));
    assert!(!is_prod_environment("staging"));
    for env in ["", "banana", "development", "local2"] {
        let err = validate_environment(env).expect_err("env should refuse boot");
        assert!(err.contains("ENVIRONMENT"), "names the variable: {err}");
        assert!(err.contains("local"), "lists accepted values: {err}");
    }
}

#[test]
fn prod_placeholder_secrets_refuse_and_dev_boots() {
    // Prod refuses blank/placeholder secrets, naming the variable and
    // enumerating the required set, without echoing values.
    let err = validate_prod_secrets("prod", "changeme-12345", STRONG_INTERNAL_TOKEN)
        .expect_err("placeholder service secret must refuse");
    assert!(err.contains("SERVICE_JWT_SECRET"));
    assert!(err.contains("INTERNAL_SERVICE_TOKEN"));
    assert!(!err.contains("changeme"));
    let err = validate_prod_secrets("prod", STRONG_SERVICE_SECRET, "")
        .expect_err("blank internal token must refuse");
    assert!(err.contains("INTERNAL_SERVICE_TOKEN"));
    assert!(validate_prod_secrets("prod", STRONG_SERVICE_SECRET, STRONG_INTERNAL_TOKEN).is_ok());
    // Dev stays frictionless.
    for env in ["local", "dev", "test", "staging"] {
        assert!(validate_prod_secrets(env, "", "").is_ok());
    }
    assert!(is_placeholder_secret(
        "local-dev-secret-key-change-in-prod-32chars!!"
    ));
    assert!(!is_placeholder_secret(STRONG_INTERNAL_TOKEN));
    assert_eq!(
        required_prod_vars(),
        &["SERVICE_JWT_SECRET", "INTERNAL_SERVICE_TOKEN"]
    );
}

// 64-hex test-only token (32-byte hex, backend `test_env05_boot_gate` spelling).
const VALID_HEX_TOKEN: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

#[test]
fn malformed_service_token_refuses_in_every_mode() {
    // Python `ensure_internal_service_token` checks the shape before any
    // environment branching: set-but-malformed refuses even in dev.
    let z64 = "z".repeat(64);
    let malformed: Vec<&str> = vec!["short", "test-internal", z64.as_str()];
    for token in malformed {
        let err = validate_service_token_format(token).expect_err("malformed token must refuse");
        assert!(err.contains("INTERNAL_SERVICE_TOKEN"));
        assert!(err.contains("64 hex"));
        assert!(!err.contains(token), "never echoes the value");
    }
    assert!(validate_service_token_format("").is_ok());
    assert!(validate_service_token_format(VALID_HEX_TOKEN).is_ok());
    assert_eq!(SERVICE_TOKEN_FORMAT_HINT, "32-byte hex (64 hex characters)");
}
