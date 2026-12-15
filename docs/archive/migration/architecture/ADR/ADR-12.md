# ADR-12 — Generation lifecycle (PROPOSAL — S1-05 input)

Status: PROPOSED, NOT IMPLEMENTED (2026-11-25). See INTER_SERVICE_CONTRACTS §18.

- Evidence: generation == message row (`generation.py:1-15`); row created before spawn (`api/gateway/service.py:1719-1725`); finalize-once paths (`generation.py:433-472`); Valkey pointers 3600s TTL (`generation.py:52,211-243`); `client_key` adoption + 409 on concurrent same-conversation start; startup sweep RUNNING→FAILED (`generation.py:909-934`); ledger dedupe via idempotency + `ix_messages_client_key`.
- Proposal: S4 creates IDs/owns rows; S1 owns SSE session + buffers; cancel via flag + stream close; reattach from S1 buffer, backfill from S4 row; exactly-once finalize by `(request_id, idempotency_key)`.
- Open for S1-05: Valkey pointer ownership handoff protocol; buffer window bounds.
