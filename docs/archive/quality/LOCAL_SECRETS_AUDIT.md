# LOCAL Secrets Audit (EX-02) — names + mechanisms only

Status: **audit only — no rotation performed, no prod keys exist in scope.**

Scope: LOCAL environment only. Evidence is static reads (no code executed,
no rotation run, no secret values reproduced). Naming rule: env var names,
mechanism names, file paths, and placeholder shapes only — never key
material. Every factual claim cites `path:line`.

## 1. Encryption / decryption (Fernet, key versioning)

- Envelope mechanism: `backend/src/tollms/core/crypto.py:1-20` — Fernet
  with versioned KEKs; new writes seal under the current KEK as
  `{"kid", "ct"}`; legacy unenveloped blobs decrypt as `v1`; error
  messages carry only kid ids, never material.
- KEK derivation: `crypto.py:55-66` — `v1` secret is
  `get_settings().secret_key`; non-`v1` kids resolve via
  `CREDENTIAL_KEKS` JSON registry (`crypto.py:39-52`); unknown kids
  raise `unknown credential key id` (`crypto.py:59-61`).
- Envelope helpers: `_split` / `kid_of` / `needs_reencrypt`
  (`crypto.py:79-102`); `encrypt` stamps the active kid
  (`crypto.py:105-108`); `decrypt` selects KEK by envelope kid
  (`crypto.py:111-122`).
- Algorithm + default: `ALGORITHM = "fernet"` (`crypto.py:32`);
  `DEFAULT_KID = "v1"` (`crypto.py:36`); `current_kid()` defaults to
  `v1` (`crypto.py:69-71`); `previous_kid()` defaults to none
  (`crypto.py:74-76`).
- At-rest stores:
  - Provider credentials: `credentials_encrypted` + `credentials_kek_id`
    (`backend/src/tollms/api/providers/service.py:172-181,215-216,552-553`;
    model anchor `TOLLMA_V2_DATABASE_ERD.md:23`).
  - Vault: `secrets` reference + immutable `secret_versions`
    (`backend/src/tollms/models/secrets.py:1-8,34-87,89-122`; ERD
    §§22b–22c `TOLLMA_V2_DATABASE_ERD.md:503-541`); each version row
    stores `encrypted_blob` (Fernet JSON `{"material", ...}`) +
    `kek_id` (`secrets.py:111-117`); rotation = insert + pointer bump
    (`backend/src/tollms/services/secrets/resolution.py:120-149`).
  - PromptLog bodies: `input_cipher` / `output_cipher`
    (`backend/src/tollms/models/prompt_logging.py:203-205`);
    encrypted at build time only when capture flags allow
    (`backend/src/tollms/services/prompt_logging/capture.py:111-112`);
    bounded pre-encryption (`MAX_BODY_CHARS`,
    `prompt_logging.py:30`, `capture.py:28-33`); memory facts use the
    same Fernet pattern (`content_cipher`,
    `TOLLMA_V2_DATABASE_ERD.md:586`).
- Key-versioning tests (read, not run): `KEY STILL FROZEN` assertion —
  default kid `v1`, no previous KEK, non-`v1` encrypt fails
  (`backend/tests/test_kek_versioning.py:15-18,119-130`); envelope
  round-trip + `needs_reencrypt` transitions (`:133-151`); legacy blob
  as `v1` (`:154-166`); previous-key fallback and closed-without-it
  (`:169-178`); unknown/weak kids + tamper fail closed (`:181-196`).

## 2. Redaction in logs and responses

- `mask()`: last-4 only (`****` + last 4, `crypto.py:125-129`).
- Provider reads: `masked_credentials` decrypts then masks every key
  except `base_url` / `*url*`
  (`backend/src/tollms/api/providers/service.py:44-50`); routers expose
  `credentials_masked` only (`api/providers/router.py:38`,
  `api/orgs/providers/router.py:33`); schemas carry
  `credentials_masked: dict` (`api/providers/schemas.py:36`,
  `api/guardrails/schemas.py:96`); invalid blobs log the provider id,
  never material (`providers/service.py:47-49,596-604`).
- Secrets reads: metadata + fixed `'****'` sentinel, never derived from
  live material (`backend/src/tollms/api/agents/service.py:8-9,682-689`;
  `services/secrets/resolution.py:45-48` — `masked_hint` helper exists
  for non-API diagnostics only; API responses use the fixed sentinel).
  Create/rotate are write-only: responses echo `{id, name, kind,
  current_version_no, ...}` plus `masked_hint`, never the material
  (`resolution.py:120-149`; asserted in
  `backend/tests/s1_verify_platform2/test_plat2_secrets_rotation.py:45-50,65-67,100-111`).
- Access audit carries purpose only: `secret_access_events.purpose`
  (`models/secrets.py:125-151`; ERD §22d); executor resolution audits
  every read (`resolution.py:38-43,89-117`); tests assert material never
  appears in events or payloads (`test_plat2_secrets_rotation.py:75-97,126-143`).
- Tool audit stores hashes, not args: `tool_invocations` keeps
  `args_hash` only (ERD §23 `TOLLMA_V2_DATABASE_ERD.md:557-572`);
  secret resolution purpose carries no material and no args
  (`resolution.py:1-8,38-43`).
- Secret-shape scrubbing: `redact_text` replaces secret patterns with
  `[redacted-secret]`, always truncates to 500 chars
  (`backend/src/tollms/services/guardrails/deterministic.py:190-205`);
  used for status messages (`capture.py:162-171`), enforcement reasons
  (`services/guardrails/enforcement.py:35-38,195`), evaluation reasons
  (`services/guardrails/evaluation.py:93,128`), tool error paths
  (`services/tools/security.py:53`).
- PromptLog hygiene: capture never logs content; resolution/encryption
  failure paths log operational warnings only
  (`capture.py:143-146,174-199,236-302`); excerpts are redacted-only
  (`api/evals/internal.py:15-21`); key material / session tokens are
  masked in audit logs (`core/sessions.py:198`; masked-IP precedent).
- Negative / no-leak tests (read, not run):
  `test_no_secret_logging_on_decrypt_paths`
  (`test_kek_versioning.py:296-325`); credential-exposure masked-only
  (`backend/tests/test_live_sec_reliability_org.py:243-283`); secret
  write-only + masked (`backend/tests/test_agents_phase5.py:251-280`);
  provider secrets masked + Fernet (`backend/tests/test_audit_trustabuse.py:124-141`);
  redaction-gated reads (`backend/tests/s1_verify_authz/test_authz_redaction.py:42`).

## 3. Rotation mechanism + failure handling

- Registry (names only): `CREDENTIAL_KEKS` (`crypto.py:39-52`),
  `CREDENTIAL_KEK_CURRENT` (`crypto.py:69-71`),
  `CREDENTIAL_KEK_PREVIOUS` (`crypto.py:74-76`); envelope + fallback
  semantics in the module docstring (`crypto.py:1-20`).
- Runbook: `docs/development/CREDENTIAL_ROTATION.md:1-6` — status
  **KEY STILL FROZEN**; baseline `:7-16`; registry table `:18-24`;
  prerequisites `:28-36`; 5-step rotation `:38-59`; verification
  checklist `:61-71`; config-only rollback `:73-81`; approval gates
  (both `_pending_`) `:83-94`. Graphify explicitly not consulted
  (`:26`).
- Lazy (opt-in, audited) re-encryption, never implicit on reads:
  - Providers: `reencrypt_provider_credentials`
    (`providers/service.py:53-69`) — no-op when current, else
    reseal + bump `credentials_kek_id` + invalidate cache.
  - Secrets: `_reencrypt_version` + `reencrypt_stale=False` default
    (`resolution.py:66-86,89-117`) — stale-KEK reseal is a
    rotation-shaped insert + pointer bump, audited as
    `action=reencrypt`.
  - Test coverage (read): provider lazy reseal
    (`test_kek_versioning.py:199-222`); secret stale-append + audit
    (`test_kek_versioning.py:248-293`).
- Failure handling (fail closed):
  - `CREDENTIAL_KEKS` non-JSON / non-object → `ValueError`
    (`crypto.py:43-52`).
  - Unknown kid → `unknown credential key id`
    (`crypto.py:59-61`; test `:181-188`).
  - Bad token / tampered `ct` → `cannot decrypt credentials`, never
    echoing material (`crypto.py:111-122`; tests `:181-196,:296-325`).
  - Fallback: `InvalidToken` under the envelope KEK retries once
    against `CREDENTIAL_KEK_PREVIOUS`; without it, closed
    (`crypto.py:111-122`; test `:169-178`).
  - Secret resolve: missing/deleted secret or tampered pointer
    (`current_version_no` past newest) → `NotFoundError`, never a leak
    (`resolution.py:102-109`; tests
    `test_plat2_secrets_rotation.py:100-124,146-165`).
  - Provider masked-read on undecryptable blob → `{}` + logged id
    (`providers/service.py:44-50`).
- Gaps / limitations (no code change):
  1. No production rotation has occurred; approval gates are unsigned
     (runbook `:83-94`). Lazy helpers exist but no mandated
     rotation sweeper ran in LOCAL scope.
  2. `expires_at` / `rotated_at` are tracked (`secrets.py:71-76`;
     ERD §22b) with a notify-not-delete sweeper discipline (ERD §22b
     "sweeper notifies, never auto-deletes") — expiry does not
     auto-rotate.
  3. Old `secret_versions` rows are retained for audit after rotation
     (history preserved by design — `test_plat2_secrets_rotation.py:59-72`);
     no purge/retirement step is defined in LOCAL scope.
  4. PromptLog `input_cipher` / `output_cipher` and memory-fact
     `content_cipher` share the same KEK lineage with no separate
     rotation schedule stated.
  5. `secret_access_events` purpose taxonomy has no eval-execution
     action (see BE-04 doc); eval-time secret resolution audit shape is
     undecided.

## 4. Prod-boot placeholder rejection (validators)

- Markers: `_PROD_SECRET_PLACEHOLDER_MARKERS`
  (`backend/src/tollms/core/config.py:385-395`) — substring match on
  the lowercased value for `changeme`, `change-me`, `change-in-prod`,
  `placeholder`; docstring ties them to this repo's dev defaults
  (`SECRET_KEY` dev placeholder per `.env.example:105`,
  `INTERNAL_EMBED_TOKEN` / `INTERNAL_OCR_TOKEN` dev placeholders per
  `.env.example:269,331` — values not reproduced here).
- Predicate: `_is_placeholder_secret`
  (`config.py:398-404`) — blank or marker-containing.
- Gate: `ensure_prod_secrets` (`config.py:407-434`) — non-`prod*`
  `ENVIRONMENT` boots unchanged; `prod*` with blank/placeholder
  `jwt_secret` or `secret_key` raises `ConfigurationError` naming the
  variable (fail-closed; never echoes the value).
- Sibling gate (same fail-closed pattern): `ensure_internal_service_token`
  (`config.py:344-382`) — split-service wiring without a 32-byte hex
  token refuses boot.
- Dev defaults (LOCAL fixtures, placeholders only):
  `.env.example:105` (`SECRET_KEY` dev placeholder),
  `.env.example:107-116` (KEK registry commented placeholders),
  `.env.example:182` (`JWT_SECRET` empty),
  `.env.example:269,331` (embed/OCR `change-me-...` placeholders),
  `.env.example:15` (`ENVIRONMENT=local`).
- Gate tests (read, not run): `backend/tests/test_prod_secret_gate.py:1-18`
  (contract statement), blank-JWT refuses (`:50-55`), placeholder
  SECRET_KEY refuses across `prod*` variants without echoing
  (`:58-65`), placeholder JWT refuses (`:68-72`), strong values boot
  (`:75-79`), non-prod empty/placeholder boots (`:82-95`), settings
  cache behavior (`:98-113`). Test-only strong values contain none of
  the markers (`:29-33`).

## 5. LOCAL-fixture test inventory (read-only; nothing executed)

- `backend/tests/test_kek_versioning.py:1-18` — declares tester-owned
  scope; all non-`v1` KEKs are test-only via `CREDENTIAL_KEKS`
  monkeypatch; "no real secret is ever used" (`:17`); frozen-key,
  envelope, legacy, fallback, unknown/tamper, lazy-reencrypt, and
  no-logging tests (`:119-325`, with `V2_SECRET` test-only constant
  `:44`).
- `backend/tests/test_prod_secret_gate.py` — settings-level gate tests
  with constructed objects only (`:15-18`); placeholder constant mirrors
  `.env.example` spelling (`:32-33`).
- `backend/tests/s1_verify_platform2/test_plat2_secrets_rotation.py:1-15`
  — rotation + audit-trail contract; fixtures use test-only material
  strings (see `:59-143` — values not reproduced here); every assertion checks `masked_hint ==
  "****"` and absence of material from text/purpose (`:45-50,67,71-72,95-97,110-111,141-143`).
- Supporting masked-read coverage (read): provider masked credentials
  (`test_audit_trustabuse.py:124-141`,
  `test_live_sec_reliability_org.py:243-283`,
  `test_catalog_template.py:156-206`); agent secret write-only
  (`test_agents_phase5.py:251-280`); authz redaction
  (`s1_verify_authz/test_authz_redaction.py:42`); key masking
  (`keys/test_api_keys.py:49`, `test_org_phase_b.py:109`).
- What was NOT done: no test was executed, no rotation runbook step
  was performed, no `CREDENTIAL_KEK_*` env was set, no database was
  touched, no prod config was read.

## 6. Explicit statements

- **No rotation was performed.** The KEK stays frozen on `v1`
  (`test_kek_versioning.py:15-18,119-130`;
  `CREDENTIAL_ROTATION.md:1-6,83-94` with both approval gates
  `_pending_`). Only test-only in-memory/monkeypatched kids were ever
  referenced by the tests read above; no persistent re-encryption was
  executed by this audit.
- **No prod keys exist in the scope of this audit.** Evidence is LOCAL
  only: `ENVIRONMENT=local` (`.env.example:15`), empty `JWT_SECRET`
  (`.env.example:182`), dev-placeholder `SECRET_KEY`
  (`.env.example:105`), commented-out KEK registry placeholders
  (`.env.example:107-116`), and test-only fixture strings named above.
  No production secret material was read, reproduced, or logged here —
  this doc carries names + mechanisms only.
