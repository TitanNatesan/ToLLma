# Phase 5 Report — Agents, Tools, MCP, Approvals: COMPLETE

Date: 2026-11-09. Branch `org`. All 10 requirements implemented, reviewed twice, fixed, tested, integrated.

## Requirements

| ID | Result | Evidence |
|---|---|---|
| 5.1 Agent definitions | COMPLETE | Versions/publish/rollback/archive, pointer moves, grants, bindings, UI at /agents |
| 5.2 Agent runtime | COMPLETE | Bounded-loop executor via gateway only; caps; cancel; restart recovery; public invoke + test path |
| 5.3 Retrieval integration | COMPLETE | Per-resource pin resolution; embed-once-per-pin; never shared |
| 5.4 Run attribution | COMPLETE | Explicit columns; mid-run revocation; full inspector reads |
| 5.5 Tool abstraction | COMPLETE | Registry, JSON-schema validation, audit (hash only) |
| 5.6 MCP | COMPLETE | Behind Tool abstraction; mock-tested; live BLOCKED (no server) |
| 5.7 Secrets | COMPLETE | Write-only vault; fixed `****` mask; rotation; executor-only resolution; scope-checked |
| 5.8 Execution security | COMPLETE | SSRF allowlist (redirects threaded); pre/post guardrails; redaction; editor-gated risk changes |
| 5.9 Approvals | COMPLETE | Park/decide/expire/resume; no self-approve on BOTH paths; decision_note persisted + readable |
| 5.10 Frontend | COMPLETE | /agents + /tools (registry/MCP/secrets-masked/approvals inbox); no material rendered |

## Review → fix cycles

Round 1: MCP list shape + dropped approval comments (fixed same-day).
Round 2: 4 Critical (self-approve bypass, session spend bypass, hold over-accounting, destructive migration DELETEs) + 6 High + 6 Medium + Lows — all fixed, verified (39 + 14 green). Frontend stale-test + decision-note gaps closed.

## Migration

`agents_p5` (head): 16 tables;prompt FK tightening without data loss (DELETEs removed, fail-loud). Fresh-upgrade verified.

## Honest limitations

Live MCP server BLOCKED; live model inference BLOCKED; DNS-rebinding residual documented (no pinning); per-team grant team-id resolution stubbed.
