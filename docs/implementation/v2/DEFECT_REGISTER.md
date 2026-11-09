# Defect Register (production-readiness campaign)

| ID | Requirement | Severity | Status | Evidence | Fix | Regression test |
|---|---|---|---|---|---|---|
| D1 | Groq keys (both) 403 | Env | ACCEPTED (unusable) | models-list probe 403 | excluded from testing | — |
| D2 | OpenWebUI embeddings: N>1 inputs → 1 vector/500; empty string → dims-0 vector | Upstream quirk | FIXED (fail-closed) | live probes | adapter raises; single-input-per-call; KB indexer already single-chunks | `test_live_embedding_verify.py` A4/A5 |
| D3 | Gemini text-embedding-004 retired (404) | Upstream | ACCEPTED | API 404 NOT_FOUND | verified successor gemini-embedding-001 instead | — |
| D4 | Bedrock titan-embed denied (no IAM InvokeModel) | Env | BLOCKED (needs grant) | AccessDeniedException, zero spend | needs `bedrock:InvokeModel` grant, then re-run | — |
| D5 | Approval-resume re-parks on re-issue | Design | DECIDED (status quo + document) | E2E sweep W2 | Q1 answered; docstring + tracker | existing approval suites |
| D6 | Qdrant rejects `:` in collection names (live platform key) | Defect | FIXED | live 422 | sanitize `:`→`-` in `collection_name_for` | `test_live_wf_bcdef.py` |
| D7 | `MembershipState` import missing → team-grant checks degraded to () | Defect | FIXED | NameError swallowed | import fix | `test_live_wf_bcdef.py` |
| D8 | MCP transport: missing Accept header (406 vs real servers); isError audited as success | Defect | FIXED | live FastMCP | Accept header; isError→ConnectionError | `test_live_mcp_verify.py` |
| D9 | Idempotency races: same-scope double execution; KB upload 500 on content race | Defect | FIXED | 8-thread / 6-thread live tests | scoped re-read replay; widened IntegrityError guard + winner replay | sec suite (17) |
| D10 | DNS-rebinding TOCTOU | Risk | FIXED (pinned DNS per request/hop) | design review | `pinned_dns()` + per-hop pinning | `test_tool_dns_pinning.py` (5) |
| D11 | Stale frontend CAP_FILTERS (8/13 vs 14 backend flags) | Defect | FIXED | audit | 14-flag lists + badge icons + drift-guard test | `capability-flags.test.ts` |

Pre-existing failures fixed during campaign: laya version pin (test-only, intentional upgrade); host-network `laya` DNS (env-only, green in-compose).
