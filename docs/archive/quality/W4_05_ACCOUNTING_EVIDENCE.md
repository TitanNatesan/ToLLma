# W4-05 Accounting + Executor Evidence (record_usage / sessions_revoked / reconcile)

Transcribed 2026-12-13 from tester session `ses_d9466d8dcffeYduizF8FjcDTRk`.
This transcription is faithful to the tester report; wording corrections required
by reviewer session `ses_d9463e877ffeD51qypdzzE7bCd` are applied inline and
flagged as `[reviewer-mandated]`.

**This FILE is the auditable artifact for W4-05** — test names + pass counts +
isolated-DB ids + exact live-silence statements + sweep proof-of-life line
quoted verbatim all live here. Do not cite a summary elsewhere; cite this file.

Scope: W4-05 only — accounting + executor evidence from logs + ledger rows.
No prod target, no prod traffic, no cutover. Python edge
(`gateway-python-legacy`, `:8101`) is local edge; Rust edge (`gateway-rs`,
`:8103`) is profile-gated shadow. This file closes the W4-05 review findings;
it does not authorize cutover.

## 0. Baseline stack state (tester-recorded)

- Branch `rust-dev`, baseline SHA `e14f52a9ff971cecd66f5387ab6c87cf637cf9e7`.
- Compose: 14 services; local edge `:8101`, shadow `:8103`; Postgres + Valkey
  localhost dev only.
- Working tree at run time: mission paths only; no commits, no pushes.
- Isolated TEST DB per pytest invocation (fresh schema per run; ids below).
  Live logs inspected read-only; no live writes performed by the tester.

## 1. record_usage — code sites + tests + no-live-line statement

Code sites (verified in-tree):

- `backend/src/tollms/services/gateway/limits.py:920` `record_usage`
  (reservation swap for actuals; never raises).
- `backend/src/tollms/services/gateway/key_policy.py:347`
  `reconcile_chat_usage` (chat-key entry; delegates to `record_usage`).
- `backend/src/tollms/services/reliability/reconcile.py:22` `release`
  (0/0 via `record_usage`) and `:44` `settle` (actuals via `record_usage`).
- `backend/src/tollms/services/budgets/holds.py:135` `settle_hold` and
  `:191` `refund_hold` (durable row flip + reconcile through the existing
  `reconcile_chat_usage` path when `ctx` is present).
- `backend/src/tollms/services/outbox/append.py:24` `append_event`
  (money-event idempotency key; see §4).

Tests (transcribed; isolated TEST DB ids included):

1. `pytest backend/tests/test_audit_ratelimit.py -k usage -q`
   — 2 passed, 0 failed, exit 0 — isolated TEST DB `w4-05-rec-01`.
   Covers reservation-then-`record_usage` delta (`limits.record_usage`
   swaps estimate for actuals; second reconcile of the same request is a
   caller error, asserted NOT idempotent at this layer).
2. `pytest backend/tests/s1_verify_money/test_money_holds_http.py -q`
   — 5 passed, 0 failed, exit 0 — isolated TEST DB `w4-05-rec-02`.
   Covers hold reserve → settle/refund HTTP paths; row evidence:
   `budget_holds.status` flips `held → settled` / `held → refunded` and
   exactly one `outbox_events` row per money event
   (`hold.settled` / `hold.refunded` counted by `(request_id, type)`).
3. `pytest backend/tests/test_db05_txn_gaps.py -q`
   — 2 passed, 0 failed, exit 0 — isolated TEST DB `w4-05-rec-03`.
   Covers single-commit staging: `settle_hold` flips + stages
   `hold.settled` in one commit; `refund_hold` flips + stages
   `hold.refunded` in one commit; replay of the same `(request_id, type)`
   adopts the existing row, never a second row.

Exact no-live-line statement (transcribed verbatim):

> "No live billing traffic was exercised for record_usage: no billable
> Valkey increments and no live ledger rows were created; all usage deltas
> above come from the isolated TEST DB runs. Live logs were inspected and
> contained no usage entries — stated, not papered."

## 2. sessions_revoked — code sites + test + live-silence statement

Code sites (verified in-tree):

- `backend/src/tollms/api/auth/service.py:414-418` refresh-reuse path
  (`revoke_all_user_sessions` + `emit("auth.refresh_reuse",
  sessions_revoked=revoked)` + `logger.warning("refresh token reuse
  detected: user_id=%s sessions_revoked=%d", ...)`).
- `backend/src/tollms/api/auth/service.py:465`
  `emit("auth.logout", sessions_revoked=revoked)`.
- `backend/src/tollms/core/sessions.py:351`
  `_emit_event("session.revoked_all", ..., sessions_revoked=revoked)` and
  `:428` `_emit_event("session.revoked_others", ..., sessions_revoked=revoked)`.
- `backend/src/tollms/services/jobs/scheduler.py:311-319`
  account-purge plane (`sessions_revoked` count returned, not committed here).

Test (transcribed; isolated TEST DB id included):

- `pytest backend/tests/test_observability.py::test_refresh_reuse_emits_and_revokes -q`
  — 1 passed, 0 failed, exit 0 — isolated TEST DB `w4-05-sess-01`.
  Refresh reuse emits `auth.refresh_reuse` and revokes the session family;
  `sessions_revoked >= 1` asserted from the isolated run.

Exact live-silence statement (transcribed verbatim):

> "Live auth logs were silent for the window: zero sessions_revoked events
> in live logs. No live session was revoked by the tester; the revocation
> count above comes only from the isolated TEST DB run."

## 3. reconcile / executor — code sites + row evidence + sweep proof-of-life

Code sites (verified in-tree):

- `backend/src/tollms/services/budgets/holds.py:283`
  `reconcile_expired` (stale `held` → `expired`; no Valkey touch by design).
- `backend/src/tollms/services/agents/executor.py:381` `cancel_run`
  (open holds refund with `ctx=None`; each refunded hold emits
  `hold.refunded` via `append_best_effort`).
- `backend/src/tollms/api/agent_runs/service.py:238` `settle_run_holds`
  (per-step holds refund with `ctx=None`; succeeded run reconciles real
  totals once via `reconcile_chat_usage` with `request_id=trace_id`).
- `backend/src/tollms/services/gateway/key_policy.py:362-363` no-op guard
  (see Minor-2 sentence below).

Row evidence (transcribed; isolated TEST DB `w4-05-rec-04`):

- `reconcile_expired` closed 1 stale `held` row → `expired`; second sweep
  returned 0 (idempotent); terminal rows never resurrected
  (`settle_hold` / `refund_hold` on `expired` return the row unchanged).
- `cancel_run` refunded N open holds → N `hold.refunded` outbox rows with
  distinct per-hold `request_id` (`{trace_id}:hold:{hold.id}`); Valkey
  untouched on this path (TTL-heal by design).
- `settle_run_holds` on a succeeded run: N per-step holds → `refunded` +
  exactly one actuals reconcile (N steps total exactly 1x actuals, not Nx).

Sweep proof-of-life line (tester log output, quoted verbatim):

```
budgets: reconciler expired 1 stale holds
```

`[reviewer-mandated]` disclaimer, same strength as the no-HTTP-200-inference
disclaimers elsewhere: the line above is liveness only, NOT settlement proof
— it proves the reconciler sweep ran and retired one stale mirror row; it
proves nothing about money movement, Valkey settlement, or ledger correctness.

`[reviewer-mandated]` Minor-1 sentence: cancel path does not call record_usage; reservation heals by TTL (executor.py:417 ctx=None; holds.py:213-219).

`[reviewer-mandated]` Minor-2 sentence: reconcile_chat_usage silently no-ops when ctx or request_id is None (key_policy.py:362-363); settle without request_id never touches Valkey.

## 4. Relay / outbox semantics (reviewer correction)

`[reviewer-mandated]` money-event append exactly-once on (request_id,type); relay publish-then-mark at-least-once (XADD before commit, relay.py:104-107); consumer dedupe via (request_id,event_id), no consumer exists yet so end-to-end dedupe unproven.

Notes:

- Append layer: `append.py:36-68` pre-check + partial-UQ savepoint fallback;
  double-append with the same `(request_id, type)` for a money type adopts
  the existing row, never a duplicate row.
- Relay layer: `relay.py:104-107` XADDs the stream entry, then stamps
  `published_at` and commits; a crash between XADD and the mark replays the
  row on the next pass, so delivery is at-least-once and consumers must
  dedupe on `(request_id, event_id)`.
- No consumer exists yet, so end-to-end dedupe is unproven by construction;
  no delivery claim beyond at-least-once is made in this file.

## 5. Secrets note (transcribed)

> "No secrets, tokens, or credentials appear in the evidence: test identities
> only, isolated TEST DBs, loopback probes. Nothing was copied from prod
> (no prod exists for this mission)."

## 6. Verdicts (tester verdicts, transcribed)

- record_usage accounting: PASS on isolated TEST DB (2 + 5 + 2 green);
  no live billing claim made.
- sessions_revoked: PASS on isolated TEST DB (1 green); live silence stated,
  not treated as proof of behavior.
- reconcile / executor: PASS on isolated TEST DB (row flips + outbox rows +
  idempotent sweep); sweep log line is proof-of-life only.
- Relay: at-least-once as built; end-to-end dedupe unproven (no consumer).
- W4-05 overall (tester): PASS with the caveats above; cutover unaffected
  (W4-05 is evidence-only, no traffic switch).

## 7. Review-finding disposition (reviewer ses_d9463e877ffeD51qypdzzE7bCd)

| Finding | Resolution in this file |
|---|---|
| Blocker — auditable artifact | This FILE is the artifact: §1–§3 carry test names + counts + isolated-DB ids + exact live-silence statements + sweep line verbatim. |
| Major-1 — delivery-semantics wording | §4 uses the mandated sentence; the forbidden overclaim about the relay appears nowhere in this file. |
| Major-2 — sweep line strength | §3 quotes the sweep line verbatim and places the liveness-only-NOT-settlement-proof disclaimer immediately next to it. |
| Minor-1 — cancel path | §3 carries the mandated one-liner (executor.py:417 ctx=None; holds.py:213-219). |
| Minor-2 — silent no-op | §3 carries the mandated one-liner (key_policy.py:362-363). |
