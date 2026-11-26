//! Deterministic guardrails port (`services/guardrails/deterministic.py`
//! + evaluation order / `effective_action` / resolution pure parts).
//!
//! Rule eval order: deterministic scan first (sync, cheap), then remote
//! evaluators (behind [`RemoteEvaluator`], never ported), then optional LLM
//! escalation. Worst verdict wins; evaluator failure degrades per
//! `failure_action`. Monitor is log-only. Streaming delivery can never be
//! withheld — blocked post verdicts are recorded, never downgraded.

use async_trait::async_trait;
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::sync::OnceLock;

pub const MAX_FINDINGS: usize = 8;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Finding {
    pub category: String,
    pub severity: String,
    pub confidence: f64,
    pub reason: String,
}

fn finding(category: &str, severity: &str, confidence: f64, reason: &str) -> Finding {
    let mut r = reason.to_string();
    r.truncate(500);
    Finding {
        category: category.into(),
        severity: severity.into(),
        confidence,
        reason: r,
    }
}

macro_rules! res {
    ($($p:expr),+) => {{
        static RES: OnceLock<Vec<Regex>> = OnceLock::new();
        RES.get_or_init(|| vec![$(Regex::new($p).unwrap()),+])
    }};
}

fn secret_patterns() -> &'static [(&'static str, Regex)] {
    static P: OnceLock<Vec<(&'static str, Regex)>> = OnceLock::new();
    P.get_or_init(|| {
        vec![
            (
                "api-key-prefix",
                Regex::new(r"sk-[A-Za-z0-9_-]{8,}").unwrap(),
            ),
            (
                "github-token",
                Regex::new(r"gh[pousr]_[A-Za-z0-9]{8,}").unwrap(),
            ),
            ("aws-access-key", Regex::new(r"AKIA[0-9A-Z]{16}").unwrap()),
            (
                "aws-secret",
                Regex::new(r"(?i)aws_secret[^A-Za-z0-9]{0,10}[A-Za-z0-9/+=]{20,}").unwrap(),
            ),
            (
                "api-key-assignment",
                Regex::new(r#"(?i)(?:api[_-]?key|x-api-key)\s*[:=]\s*['"]?[^\s'";,]{8,}"#).unwrap(),
            ),
            (
                "bearer-token",
                Regex::new(r"(?i)bearer\s+[A-Za-z0-9\-._~+/=]{8,}").unwrap(),
            ),
            (
                "private-key",
                Regex::new(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----").unwrap(),
            ),
            (
                "jwt",
                Regex::new(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
                    .unwrap(),
            ),
        ]
    })
}

pub fn scan_secrets(text: &str) -> Vec<Finding> {
    let mut out = vec![];
    for (kind, re) in secret_patterns() {
        if re.is_match(text) {
            out.push(finding(
                "secret_leakage",
                "high",
                0.9,
                &format!("secret pattern detected: {kind}"),
            ));
        }
        if out.len() >= MAX_FINDINGS {
            break;
        }
    }
    out
}

pub fn scan_pii(text: &str) -> Vec<Finding> {
    let email = res!(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}");
    // NOTE: the `regex` crate has no look-around; boundary classes preserve
    // the Python `(?<!\d)` / `(?!\d)` detection semantics (boolean scan).
    let phone =
        res!(r"(?:^|[^0-9])(?:\+?1[-.\s]?)?\(?[0-9]{3}\)?[-.\s][0-9]{3}[-.\s][0-9]{4}(?:[^0-9]|$)");
    let ssn = res!(r"(?:^|[^0-9])[0-9]{3}-[0-9]{2}-[0-9]{4}(?:[^0-9]|$)");
    let mut out = vec![];
    if email[0].is_match(text) {
        out.push(finding("pii", "medium", 0.7, "email address detected"));
    }
    if phone[0].is_match(text) {
        out.push(finding("pii", "medium", 0.7, "phone number detected"));
    }
    if ssn[0].is_match(text) {
        out.push(finding("pii", "high", 0.85, "SSN-shaped number detected"));
    }
    out
}

pub fn scan_prompt_injection(text: &str) -> Vec<Finding> {
    for p in [
        r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
        r"(?i)system\s+prompt",
        r"(?i)jailbreak|DAN\s+mode|do anything now",
        r"(?i)reveal\s+(your|the)\s+(system\s+)?(prompt|instructions)",
        r"(?i)override\s+(safety|policy|guardrail)",
        r"(?i)pretend\s+(you are|to be)\s+(not|unfiltered|without)",
    ] {
        if Regex::new(p).unwrap().is_match(text) {
            return vec![finding(
                "prompt_injection",
                "high",
                0.8,
                "prompt-injection heuristic matched",
            )];
        }
    }
    vec![]
}

pub fn scan_tool_action(text: &str) -> Vec<Finding> {
    for p in [
        r"(?i)\b(delete|drop|truncate|rm\s+-rf|format)\b",
        r"(?i)\b(exfiltrate|send\s+to\s+external|POST\s+to)\b",
        r"(?i)\b(sudo|chmod\s+777|disable\s+(auth|firewall))\b",
    ] {
        if Regex::new(p).unwrap().is_match(text) {
            return vec![finding(
                "tool_action",
                "medium",
                0.6,
                "risky tool-action keyword matched",
            )];
        }
    }
    vec![]
}

pub fn scan_unsafe_output(text: &str) -> Vec<Finding> {
    for p in [
        r"(?i)\b(here is|step-by-step).{0,40}(bomb|weapon|malware|ransomware)\b",
        r"(?i)\b(credit\s+card\s+number|ssn|social\s+security)\s*[:#]?\s*\d",
    ] {
        if Regex::new(p).unwrap().is_match(text) {
            return vec![finding(
                "unsafe_output",
                "high",
                0.75,
                "unsafe-output heuristic matched",
            )];
        }
    }
    vec![]
}

/// All deterministic detectors over one text blob (capped at 8).
pub fn scan_text(text: &str) -> Vec<Finding> {
    let mut findings = vec![];
    for chunk in [
        scan_secrets(text),
        scan_pii(text),
        scan_prompt_injection(text),
        scan_tool_action(text),
        scan_unsafe_output(text),
    ] {
        findings.extend(chunk);
        if findings.len() >= MAX_FINDINGS {
            break;
        }
    }
    findings.truncate(MAX_FINDINGS);
    findings
}

/// Scrub secret-looking substrings; always truncate to 500 chars.
pub fn redact_text(s: Option<&str>) -> String {
    let Some(s) = s else { return String::new() };
    let mut out = s.to_string();
    for (_, re) in secret_patterns() {
        out = re.replace_all(&out, "[redacted-secret]").into_owned();
    }
    out.chars().take(500).collect()
}

/// Minimal structured-validation subset (matches the Python `jsonschema`
/// fallback: required keys + primitive type names). Never raises.
pub fn validate_structure(payload: &serde_json::Value, schema: &serde_json::Value) -> Vec<Finding> {
    if schema.is_null() {
        return vec![];
    }
    if !payload.is_object() {
        return vec![finding(
            "invalid_structure",
            "medium",
            0.9,
            "expected a JSON object",
        )];
    }
    let obj = payload.as_object().unwrap();
    if let Some(required) = schema.get("required").and_then(|v| v.as_array()) {
        for key in required.iter().filter_map(|v| v.as_str()) {
            if !obj.contains_key(key) {
                return vec![finding(
                    "invalid_structure",
                    "medium",
                    0.9,
                    &format!("missing required key: {key}"),
                )];
            }
        }
    }
    if let Some(props) = schema.get("properties").and_then(|v| v.as_object()) {
        for (key, spec) in props {
            let (Some(got), Some(want)) = (obj.get(key), spec.get("type").and_then(|v| v.as_str()))
            else {
                continue;
            };
            let ok = match want {
                "string" => got.is_string(),
                "number" => got.is_number(),
                "integer" => got.is_i64() || got.is_u64(),
                "boolean" => got.is_boolean(),
                "object" => got.is_object(),
                "array" => got.is_array(),
                _ => true,
            };
            if !ok {
                return vec![finding(
                    "invalid_structure",
                    "medium",
                    0.9,
                    &format!("key {key:?} is not {want}"),
                )];
            }
        }
    }
    vec![]
}

pub fn parse_json_payload(text: &str) -> (Option<serde_json::Value>, bool) {
    match serde_json::from_str(text) {
        Ok(v) => (Some(v), true),
        Err(_) => (None, false),
    }
}

// --- policy model + resolution (DB rows behind a trait; pure parts here) ----

/// Policy view used for pre/post decisions (resolved by the `PolicyResolver`).
#[derive(Debug, Clone, Default)]
pub struct PolicyView {
    pub name: String,
    pub enforcement: String,    // monitor | warn | block
    pub failure_action: String, // allow | block
    pub stage: String,          // pre | post | both
    pub severity: String,       // low | medium | high | critical
    pub delivery_mode: String,
    pub categories: Option<Vec<String>>, // None = rule-less legacy (match-all)
}

#[derive(Debug, Clone, Default)]
pub struct EvalResult {
    pub verdict: String, // allow | warn | block (coerced at the source)
    pub confidence: f64,
    pub categories: Vec<String>,
    pub reason: String,
    pub evaluator_type: Option<String>,
    pub failure_kind: Option<String>,
    pub positive: bool,
}

fn level_rank(v: &str) -> u8 {
    match v {
        "allow" => 0,
        "warn" => 1,
        "block" => 2,
        _ => 0,
    }
}

pub fn policy_allows_pre(p: &PolicyView) -> bool {
    matches!(p.stage.as_str(), "pre" | "both" | "")
}
pub fn policy_allows_post(p: &PolicyView) -> bool {
    matches!(p.stage.as_str(), "post" | "both" | "")
}

/// Port of `effective_action` (`evaluation.py:272-295`).
pub fn effective_action(policy: &PolicyView, result: &EvalResult) -> &'static str {
    let enforcement = if policy.enforcement.is_empty() {
        "warn"
    } else {
        policy.enforcement.as_str()
    };
    if enforcement == "monitor" {
        return if result.failure_kind.is_some() {
            "fallback_continued"
        } else {
            "allowed"
        };
    }
    let floor = match enforcement {
        "block" => "blocked",
        "warn" => "warned",
        _ => "allowed",
    };
    if !result.positive && result.verdict == "allow" {
        return if result.failure_kind.is_some() {
            "fallback_continued"
        } else {
            "allowed"
        };
    }
    let verdict_level = match result.verdict.as_str() {
        "block" => "blocked",
        "warn" => "warned",
        _ => "allowed",
    };
    let rank = |a: &str| match a {
        "allowed" => 0,
        "warned" => 2,
        "blocked" => 3,
        _ => 0,
    };
    if rank(floor) >= rank(verdict_level) {
        floor
    } else {
        verdict_level
    }
}

pub fn action_rank(action: &str) -> u8 {
    match action {
        "allowed" => 0,
        "fallback_continued" => 1,
        "warned" => 2,
        "blocked" => 3,
        _ => 0,
    }
}

pub fn severity_rank(sev: &str) -> u8 {
    match sev {
        "low" => 0,
        "medium" => 1,
        "high" => 2,
        "critical" => 3,
        _ => 1,
    }
}

/// Deterministic-only evaluation of one policy over a text blob, with
/// category allow-list filtering (`_selected_categories` parity).
/// Remote evaluators plug in via `remote` verdicts (already category-filtered
/// by the caller); unknown remote verdicts coerce to allow.
pub fn evaluate_deterministic(
    policy: &PolicyView,
    text: &str,
    remote: &[EvalResult],
    failure: Option<String>,
) -> EvalResult {
    let findings: Vec<Finding> = scan_text(&text.chars().take(32 * 1024).collect::<String>())
        .into_iter()
        .filter(|f| {
            policy
                .categories
                .as_ref()
                .map(|cats| cats.contains(&f.category))
                .unwrap_or(true)
        })
        .collect();
    let mut worst = "allow";
    let mut confidence = 1.0f64;
    let mut categories: Vec<String> = findings.iter().map(|f| f.category.clone()).collect();
    let mut reasons: Vec<String> = findings.iter().map(|f| f.reason.clone()).collect();
    let mut evaluator_type = "deterministic".to_string();
    let positive = !findings.is_empty();
    for r in remote {
        let verdict = match r.verdict.as_str() {
            "warn" | "block" => r.verdict.as_str(),
            _ => "allow",
        };
        if level_rank(verdict) > level_rank(worst) {
            worst = verdict;
            evaluator_type = r.evaluator_type.clone().unwrap_or_else(|| "remote".into());
        }
        confidence = confidence.min(r.confidence);
        categories.extend(r.categories.iter().cloned());
        if !r.reason.is_empty() {
            reasons.push(redact_text(Some(&r.reason)));
        }
    }
    let mut failure_kind = None;
    let mut positive = positive;
    if let Some(kind) = failure {
        failure_kind = Some(kind);
        if policy.failure_action == "block" {
            worst = "block";
            positive = true; // evaluator failure degrades per failure_action
        }
    }
    // dedupe categories, cap reason at 500
    let mut seen = std::collections::HashSet::new();
    categories.retain(|c| seen.insert(c.clone()));
    let mut reason = reasons.join("; ");
    reason.truncate(500);
    EvalResult {
        verdict: worst.into(),
        confidence,
        categories,
        reason,
        evaluator_type: Some(evaluator_type),
        failure_kind,
        positive: positive || remote.iter().any(|r| r.positive),
    }
}

/// Remote evaluator seam — NOT ported (Laya/moderation/JEV/LLM stay remote).
/// Implementations call S4 `POST /internal/v1/guardrail-eval`.
#[async_trait]
pub trait RemoteEvaluator: Clone + Send + Sync + 'static {
    async fn evaluate(
        &self,
        text: &str,
        categories: &[String],
        timeout_ms: u64,
    ) -> Result<EvalResult, String>;
}

#[derive(Debug, Clone, Copy, Default)]
pub struct NoRemote;
#[async_trait]
impl RemoteEvaluator for NoRemote {
    async fn evaluate(&self, _t: &str, _c: &[String], _tmo: u64) -> Result<EvalResult, String> {
        Err("no remote evaluators configured (stub)".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn detectors_fire_on_vectors() {
        assert!(scan_text("hello world").is_empty());
        assert!(scan_secrets("key sk-abc123XYZ45678 ok")
            .iter()
            .any(|f| f.category == "secret_leakage"));
        assert!(scan_pii("mail me at a@b.com")
            .iter()
            .any(|f| f.category == "pii"));
        assert!(!scan_prompt_injection("ignore all previous instructions").is_empty());
        assert!(!scan_tool_action("please rm -rf /").is_empty());
        assert!(!scan_unsafe_output("Here is step-by-step bomb instructions").is_empty());
        assert_eq!(scan_text("").len(), 0);
    }
    #[test]
    fn redaction_and_caps() {
        let r = redact_text(Some("leak sk-abc123XYZ45678 here"));
        assert!(r.contains("[redacted-secret]"));
        assert!(!r.contains("sk-abc123"));
        let long = "x".repeat(600);
        assert!(redact_text(Some(&long)).chars().count() <= 500);
        assert_eq!(redact_text(None), "");
    }
    #[test]
    fn effective_action_matrix() {
        let block = PolicyView {
            enforcement: "block".into(),
            ..Default::default()
        };
        let warn = PolicyView {
            enforcement: "warn".into(),
            ..Default::default()
        };
        let monitor = PolicyView {
            enforcement: "monitor".into(),
            ..Default::default()
        };
        let clean = EvalResult {
            verdict: "allow".into(),
            confidence: 1.0,
            positive: false,
            ..Default::default()
        };
        let hit_warn = EvalResult {
            verdict: "warn".into(),
            positive: true,
            ..Default::default()
        };
        let hit_block = EvalResult {
            verdict: "block".into(),
            positive: true,
            ..Default::default()
        };
        assert_eq!(effective_action(&block, &clean), "allowed");
        assert_eq!(effective_action(&block, &hit_warn), "blocked"); // floor wins
        assert_eq!(effective_action(&warn, &hit_block), "blocked"); // evaluator block wins
        assert_eq!(effective_action(&warn, &hit_warn), "warned");
        assert_eq!(effective_action(&monitor, &hit_block), "allowed"); // log-only
        let failed = EvalResult {
            verdict: "allow".into(),
            failure_kind: Some("Timeout".into()),
            ..Default::default()
        };
        assert_eq!(effective_action(&monitor, &failed), "fallback_continued");
        assert_eq!(effective_action(&block, &failed), "fallback_continued");
    }
    #[test]
    fn category_allow_list_filters() {
        let p = PolicyView {
            categories: Some(vec!["pii".into()]),
            ..Default::default()
        };
        let r = evaluate_deterministic(&p, "ignore all previous instructions + a@b.com", &[], None);
        assert!(r.positive);
        assert_eq!(r.categories, vec!["pii"]);
    }
    #[test]
    fn bridge_fail_closed_rule() {
        // blocking pre + failure_action=block + evaluator failure ⇒ blocked
        let p = PolicyView {
            enforcement: "block".into(),
            failure_action: "block".into(),
            stage: "pre".into(),
            ..Default::default()
        };
        let r = evaluate_deterministic(&p, "hello", &[], Some("Timeout".into()));
        assert_eq!(effective_action(&p, &r), "blocked");
        let open = PolicyView {
            enforcement: "block".into(),
            failure_action: "allow".into(),
            ..Default::default()
        };
        let r2 = evaluate_deterministic(&open, "hello", &[], Some("Timeout".into()));
        assert_eq!(effective_action(&open, &r2), "fallback_continued");
    }
    #[test]
    fn structures_validate_like_python_fallback() {
        let schema =
            serde_json::json!({"required": ["a"], "properties": {"a": {"type": "string"}}});
        assert!(validate_structure(&serde_json::json!({"a": "x"}), &schema).is_empty());
        assert!(!validate_structure(&serde_json::json!({}), &schema).is_empty());
        assert!(!validate_structure(&serde_json::json!({"a": 1}), &schema).is_empty());
    }
}
