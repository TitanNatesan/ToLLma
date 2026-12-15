# ADR-06 — Deadline/cancel propagation via headers (OTel later)

Status: CONFIRMED with NEW header contract (2026-11-25).

- Evidence: today there is NO end-to-end propagation — only a local 8-hex access id (`main.py:182`) and per-request `ClientMeta.request_id` uuid4 hex (`public_gateway/service.py:117`); cancel exists only in-process (`GenerationManager.cancel_event` + Valkey `cancel_requested`, `generation.py:116,253-264`).
- Decision: `X-Request-ID` + `X-Deadline-Ms` (remaining ms, decremented per hop) + service identity end-to-end from S1-02; OTel later; trace rows keep current `traces/spans` model.
- Adjustment vs audit: headers are new wire surface defined in INTER_SERVICE_CONTRACTS §3, not a rename of anything existing.
