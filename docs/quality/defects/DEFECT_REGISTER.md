# Defect Register — Part 8/9 (orchestrator-maintained)

Source: module-cell 14-item reports. Only the orchestrator adds rows and dispositions.

| ID | Module | Severity | Status | Root cause (org-vs-now) | Fix | Regression test | Evidence |
|---|---|---|---|---|---|---|---|
| MONEY-001 | money | P4 | FIXED/VERIFIED 2026-11-26 | Inherited from org: `pools.usd_to_micros` truncated (HALF_EVEN) while `limits._to_micros` ceils → sub-micro estimates reserved 1µ at gate, counted 0 in pools | `ROUND_CEILING` in `usd_to_micros` (9+/3-) | `test_usd_to_micros_ceils_like_gateway` (mutation-proven: 1F/10P pre → green post) | cell-money §6/§14 |
| MONEY-002 | money/outbox | P3 | ACCEPTED_LIMITATION 2026-11-26 | Design delta (new S1-06 code, no org equivalent): settle→event two-commit window; crash between commits = terminal hold, lost event (money safe, derived views lag) | None (single-tx restructure deferred — would flip failure polarity) | n/a (monitor: relay lag) | cell-money §11 |
| MONEY-003 | money/outbox | P3 | OPEN (future improvement) | New code: `relay_forever` retries poison rows every pass (log-spam, no loss) instead of park+alert | Park + alert (later relay enhancement) | to be added with fix | cell-money §11 |
| MONEY-004 | agents/refunds | P3 | FIXED/VERIFIED 2026-11-26 | Agent/executor refund paths emitted no outbox event (deterministic per-hold request_id, replay-safe adopt) | per-hold `hold.refunded` emit in cancel_run + settle_run_holds + docstrings | cancel/settle emit + replay-stability tests | cell-workspace §10-12 |

## Rulings log
- 2026-11-26: `VALKEY_DB=14` accepted (server max 16 DBs; mission text `21` was unachievable). Isolated-DB protocol otherwise held.
- 2026-11-26: foreign `stash@{0}` (S1-01 era) left intact; `generation.py` verified byte-identical to HEAD after accidental pop/restore by cell-money. No action.
- 2026-11-26: `backend/src/tollms/apps/` + `api/models/internal.py` identified as self-contained stale duplicates (referenced only by each other, mounted nowhere) — scheduled for removal at wave-1 closeout.
| GUARD-001 | guardrails | low (P4) | FIXED/VERIFIED 2026-11-26 | Shared-path KeyError on unrecognized verdict (coercion below ranking); garbage → block under failure_action=block | `_LEVEL_RANK.get(verdict,0)` both loops | `test_pure_eval_unknown_verdict_never_crashes_rank` | cell-guard §9 |
| AUTHZ-001 | auth/rate-limit | P2 | FIXED/VERIFIED 2026-11-26 | Pre-existing in org: `rate_limit.client_ip` honored XFF unconditionally → bucket rotation bypass | delegate to `sessions.gateway_client_ip` (trusted-peer gate) | XFF rotation tests (fail-without/pass-with) | cell-authz §5/§9 |
| AUTHZ-002 | credential broker | P3 | FIXED/VERIFIED 2026-11-26 | get-then-delete TOCTOU, reproduced 21/24 double-redeem on live Valkey | atomic `CacheManager.getdel` (native→Lua→fail-closed None) | `test_concurrent_consume_exactly_one_winner` (revert-proven) + 5 more | cell-platform §7/§10 |
| AUTHZ-003 | edge trust | P4 advisory | OPEN (document) | `_peer_trusted` trusts RFC1918/loopback by default; host-network peers count as trusted | document TRUSTED_PROXIES narrowing for non-edge deploys | — | cell-authz §7 |
| PRV-DEF-001 | providers | P2 | FIXED/VERIFIED 2026-11-26 | Pre-existing in org: draft/register paths skipped `sanitize_validation_message` (raw adapter errors + caller messages persisted/returned) | sanitize 3 sites | `test_draft_register_scrub` (echo-adapter redaction) | cell-providers §6 |
| GATEWAY-CUTOVER-001 | gateway/S2 HTTP | P4 | OPEN (Stage-2 cutover) | Design note (no org delta): in-app `run_chat`/generation `_run` call s2_client without `unified=`, so `_http_ready` cannot fire there post-S2-deploy (public plane threads it correctly) | thread UnifiedRequest through in-app layer at cutover | fallback-pinned tests exist; cutover test at Stage-2 | cell-gateway §8 |
| WS-MEM-001 | memory sweeper | P4 | FIXED/VERIFIED 2026-11-26 | Inherited from org: orphan Qdrant points never retried (sweep only processed ACTIVE facts) | `drop_orphan_fact_points` pass (DELETED only) | sweeper-retry regression | cell-workspace §4-5 |
| WS-CATALOG-001 | test env | P4 | FIXED/VERIFIED 2026-11-26 | Test shelled bare `python` (absent) | `sys.executable` (assertions identical) | same suite green in-tree | cell-workspace §6 |
| PLAT2-001 | provider policies | P3 | FIXED/VERIFIED 2026-11-27 | Pre-existing in org: seed ensured on every read, resurrecting soft-deleted seed keys (admin delete silently undone) | tombstone check — curated delete wins | `test_deleted_seed_policy_stays_deleted` (pre-fix 6 rows, post-fix 5) | cell-platform-gaps §6 |
| E2E-D1 | test harness/egress | P2 | FIXED/VERIFIED 2026-11-27 | Pre-existing guard (org-identical) blocked e2e mock host `host.docker.internal:4899` via suffix reject + container DNS, failing 46 mock-e2e tests | exact-host exemption, non-prod only, prod byte-identical | 64-test allowlist matrix + existing egress suites green | cell-backend §D1 |
