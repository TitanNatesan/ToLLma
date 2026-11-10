# EMBD Security Report (model-agnostic service)

Date: 2026-11-10. Independent reviewer pass over the refactor; all HIGH
ship-blockers fixed and re-verified; residuals accepted with rationale.

## Fixed (verified)

- C1/C2/C3 contract drift (functional + security: no more 200-with-wrong-model paths; legacy alias strict).
- H1 revision/path traversal: `^[A-Za-z0-9._-]{1,64}$` both layers + abspath containment (tested with `../` attempts).
- H2 benchmark byte guard (pre-inference, matches embed path).
- H3 disk exhaustion: `EMBD_MIN_FREE_GB` (5) preflight, blocking 422.
- H5 legacy silent substitution: Qwen alias removed (404+hint); only `platform-default` aliases.
- M1 download/switch/startup lock + DOWNLOADING lifecycle.
- M2 canonical key unification (one weights = one key = one collection).
- M3 `trust_remote_code` scoped to Qwen only.
- M4 seq/prefix clamps. M5 HF_TOKEN via call kwarg only.
- OCR enum leak (`code.value`).
- Bearer-only admin on both layers; UI gate is defense-in-depth (server enforces).

## Accepted residuals

- H1 mem overcommit (host-level; switch `memory_warning` + docs; switch fails closed on OOM, never half-applied).
- M1-widened trust note for Qwen (documented; revision-pinned).
- L1–L4 minors (open `/ready` verdict-only, idempotency bounds, Qdrant `NONE` healthcheck, rate-limit posture) — unchanged, no new exposure.
- `/v1/status` Bearer-gated; no model/revision/error leak to unauthenticated callers (reviewer explicit non-issue).

## Standing controls (re-verified)

Private network (no host ports), backend-only Bearer (constant-time),
no browser/token exposure, no credential logging, truncated errors,
singleton loads, per-request latency/dims/error logs without content,
timeouts on every transport, fail-closed taxonomy end-to-end.
