# ADR-08 — Deterministic guardrails compile into S1; evaluators stay remote

Status: CONFIRMED, snapshot semantics pinned (2026-11-25).

- Evidence: deterministic detectors are pure, I/O-free (`deterministic.py:1-6`); policy resolution is a sync read (`resolution` via `enforcement.check_pre`); remote evaluators already run under per-policy timeout with `failure_action` degradation (`evaluation.py:91-97,124-130`); bridge death is fail-closed only for blocking pre policies (`enforcement.py:361-412`); excerpts are redacted-only with 2000/500 caps (`enforcement.py:33-38`, `deterministic.py:190-206`).
- Decision: port `deterministic.py` + resolution into S1 as a library fed by policy snapshots; Laya/LLM/moderation/JEV stay behind S4 eval API with per-policy `failure_action`; never bypass on outage.
- Adjustment vs audit: snapshot push-vs-pull still open, but snapshot content is now defined (`GuardrailVerdict` policy fields + `policy_id/version`).
