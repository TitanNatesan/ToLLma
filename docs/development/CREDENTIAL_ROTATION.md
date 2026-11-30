# SEC-04 KEK Rotation Runbook

> Status: **KEY STILL FROZEN — no production rotation performed.**
> `SECRET_KEY`-derived KEK `v1` remains the sole production KEK until this
> runbook's approval gate is satisfied and signed off below.

## Baseline (what exists)

Versioned KEK envelope is implemented in `backend/src/tollms/core/crypto.py`:
new writes seal under the current KEK as `{"kid": ..., "ct": ...}`
(`encrypt`, crypto.py:105-108); legacy unenveloped blobs decrypt as `v1`
(`_split`, crypto.py:79-91); an `InvalidToken` under the envelope KEK
retries once against the previous KEK (`decrypt`, crypto.py:111-122).
`kid` columns plus additive migration `sec04_credential_kek` record the
sealing key per row. Out of runbook scope (product decisions, noted only):
reads stay browsable (SEC-03 Q1), legal reachable (Q2), admin V chain (Q3).

Registry env names (names + placeholders only, never real secrets):

| Env | Meaning | Example placeholder |
| --- | ------- | ------------------- |
| `CREDENTIAL_KEKS` | JSON `{kid: secret}` for non-v1 KEKs (crypto.py:39-52) | `{"v2": "<NEW_KEK_PLACEHOLDER>"}` |
| `CREDENTIAL_KEK_CURRENT` | kid new writes seal under, default `v1` (crypto.py:69-71) | `v2` (after promotion) |
| `CREDENTIAL_KEK_PREVIOUS` | kid accepted as decrypt fallback, default none (crypto.py:74-76) | `v1` (during rotation window) |

Graphify index stale; not consulted (limitation recorded per task brief).

## Prerequisites (all must be green before Step 1)

1. Dual-read code deployed: envelope-aware `decrypt` + previous-key
   fallback live in the target environment.
2. Both KEKs loaded: old kid and new kid resolvable (`v1` via
   `SECRET_KEY`; new kid via `CREDENTIAL_KEKS` placeholder entry).
   `unknown credential key id: <kid>` at startup = stop, fix registry.
3. Canary green: masked credential reads succeed and health checks pass
   on the dual-read deploy before any promotion.

## Rotation (5 steps)

1. **Provision alongside.** Add the new KEK to `CREDENTIAL_KEKS` under a
   new kid (e.g. `v2`). Do NOT change `CREDENTIAL_KEK_CURRENT` yet.
   New writes still seal under the old current kid.
2. **Deploy dual-read.** Deploy (or confirm) code with both KEKs loaded
   and `CREDENTIAL_KEK_PREVIOUS` unset or set to the old kid. Verify
   old-kid blobs still decrypt everywhere.
3. **Promote current.** Set `CREDENTIAL_KEK_CURRENT=<new-kid>` and
   `CREDENTIAL_KEK_PREVIOUS=<old-kid>` (e.g. `v2` / `v1`). Redeploy or
   reload. From this point new writes seal under `<new-kid>`; reads
   accept both kids.
4. **Batch re-encrypt + verify.** For each credential row where
   `needs_reencrypt(token)` is true (crypto.py:100-102: `kid_of(token)
   != current_kid()`), `decrypt` then `encrypt` (seals under current)
   and persist the new envelope + kid column. Re-run until no rows
   report `needs_reencrypt`. Then run the verification checklist below.
5. **Retire previous after sign-off.** Only with written sign-off in the
   gate table: unset `CREDENTIAL_KEK_PREVIOUS`, remove the old kid's
   secret from `CREDENTIAL_KEKS` (keep `v1` source `SECRET_KEY` handling
   unchanged), redeploy, re-verify. Rotation is done when checklist is
   green with no fallback configured.

## Verification checklist

- [ ] Decrypt-everywhere: every credential row `decrypt`s under current
  config (no `cannot decrypt credentials`, no `unknown credential key
  id`).
- [ ] `needs_reencrypt` returns false for all rows (no stale kids left).
- [ ] Masked reads: UI/API surfaces show `mask()` output only
  (`****` + last 4, crypto.py:125-129), never plaintext or key material.
- [ ] Health checks: app startup + readiness pass with the final env set
  (registry parses: valid JSON object `{kid: secret}`, crypto.py:43-52).
- [ ] Error messages carry only kid ids, never secrets (crypto.py:19-20).

## Rollback (no data loss)

Envelopes are self-describing (`kid` travels with `ct`), so rollback is
config-only: re-promote the previous kid — set
`CREDENTIAL_KEK_CURRENT=<old-kid>` and (if needed)
`CREDENTIAL_KEK_PREVIOUS=<new-kid>` — redeploy, re-run the checklist.
Already re-encrypted (`<new-kid>`) rows still decrypt via the fallback;
no re-encryption or restore is required to regain reads. Forward-fix by
repeating Steps 3–4 once the cause is addressed.

## Approval gates

**No production rotation without documented approval.** Each gate needs a
name + timestamp before proceeding:

| Gate | Approver (name) | When (UTC timestamp) |
| ---- | --------------- | -------------------- |
| Pre-rotation (prerequisites green, Step 3 promotion approved) | _pending_ | _pending_ |
| Post re-encrypt (Step 4 verified, Step 5 retirement approved) | _pending_ | _pending_ |

Signing Step 5 confirms the fallback removal was verified green above.
Until both rows are filled, the key stays frozen on `v1`.
