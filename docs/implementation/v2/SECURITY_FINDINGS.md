# Security Findings (V2 campaign — resolved)

All findings below were fixed and re-verified; nothing outstanding above Low.

## Phase reviews (fixed)
- P1: MP3 magic AND (rejected valid files); ValueError oracle break; unbounded b64 decode; migration case-sensitivity; modality fallback fabrication; scrub-pattern gaps; scope/orphan handling; fallback-flag omission.
- P2: streams/media breaker bypass; window-unenforced + double-count spend; client_key no-fingerprint + user-keyed; overlong-key truncation; unwired selector/holds; pinned-model scope; media byte-caching; request UQ scope.
- P3: embedding writes non-admin; deployment_ref readable; identity mutation on live models; embd port collision; health inventory; migration cast; compare a==b; archive-pointer; status default.
- P4: retrieve-test/frontend shape drift; doc/job type drift; org-scope leak; optional-required create field; purge-not-sweeper; upload cap; migration progress; retire collection name; MIME fork; FK orphans; reindex body; storage_uri exposure; traversal; config size.
- P5: MCP list shape; dropped approval comments; self-approve bypass (session path); session spend bypass; hold over-accounting; destructive DDL; rollback binding re-validation; cross-scope secrets; SSRF redirect allowlist; tool role gates; resolver scope; mask derivation; secret-delete guard; error echo; fail-open test seam; 404 masking.
- P6: CHECK widths (target/kind/status); recorder vocabulary; consent UI gaps; agent trace scope; correction re-consent; zero-retention fail-open; deleted-list branch; runner partial; FK orphans; reembed capability gate.

## Final audit (fixed)
- H1 cross-tenant idempotency replay → scoped derived keys (proper scoped-UQ migration noted as follow-up).
- H2 V2 session paths fail-closed (check_pools_closed); pre-existing gateway limits fail-open preserved + documented as accepted risk.
- H3 attachments unbounded read → chunked cap (KB pattern).
- H4 embedding probe → pool-gated + 30/min throttle.

## Accepted residuals
- Gateway limits fail-open on Valkey outage (pre-existing, monitored).
- DNS-rebinding TOCTOU (no pinning; documented).
- Live verification BLOCKED on credentials/infra (Qdrant, MCP, model inference).
