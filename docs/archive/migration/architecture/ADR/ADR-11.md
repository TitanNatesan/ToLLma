# ADR-11 — Credential delivery (PROPOSAL — NEEDS HUMAN APPROVAL)

Status: PROPOSED, NOT IMPLEMENTED (2026-11-25). See INTER_SERVICE_CONTRACTS §17.

- Evidence: Fernet at rest (`core/crypto.py:1`), in-process decrypt (`api/providers/service.py:46`), adapter handoff (`api/gateway/service.py:1528-1529`).
- Proposal: short-lived (60s TTL) single-use per-request `credential_ref` minted by S3, passed S3→S1→S2, redeemed once by S2, zeroed after use. S1 never persists/logs secrets or refs outside the in-flight span.
- Rejected alternative: broker-executes (S3 calls providers) — puts bulk bytes/SSE through the control plane and duplicates adapters.
- Open for approver: ref TTL (60s proposed), redeem endpoint auth (mTLS vs service token), S3 audit-log retention for mint/redeem rows.
