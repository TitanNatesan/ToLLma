# EMBD Model Lifecycle

Single authoritative implementation: `embd/src/embd/engine/manager.py`
(one asyncio lock guards download/switch/startup; no competing state).

```text
UNCONFIGURED → CONFIGURED → DOWNLOADING → LOADING → SELF_TESTING → READY
                                                        ├→ FAILED (explicit last_error)
READY ⇄ SWITCHING → (validate) → READY (commit) | READY (keep, on failure)
READY → DEGRADED (runtime fault) → FAILED or recovered READY
```

## Rules (all live-verified)

1. Config validated at startup; bad values fail closed (`InvalidConfigurationError`), never silent fallback.
2. Download only when missing (marker `repo+revision+bytes`); per-model locks; resume/retry where supported; interrupted → not READY, retried explicitly.
3. Load → SELF_TEST: real inference (finite, dims>0) REQUIRED before READY. `/ready` is a loaded flag + `last_validate_ts`, never probe inference.
4. Switch: download (if missing) → load → test inference → live dims check → commit. ANY failure preserves the active model and reports explicitly; test-inference (minilm↔bge roundtrip) and failed-switch preservation are live-proven.
5. Rollback = switch back (same validated path); previous record kept in switch response.
6. No reload per request (singleton runtime); no re-download on restart (marker + offline-reload proven); no concurrent switches (lock + DOWNLOADING lifecycle visible in `/ready` + UI busy state).
7. Revision allowlist: catalog ids + `EMBD_ALLOWED_MODELS`; revision pattern enforced; paths abspath-contained; disk preflight blocking; memory warning non-blocking.
8. Backend mirror: `plan_config` (validate-only, dims source labeled) → `switch_model` (apply → live probe → dims agreement → registry upsert; any failure leaves registry untouched).

## States observable

embd `/ready` + `/v1/status.lifecycle`; backend plan `applied:false` vs
switch result; UI busy/disabled states for DOWNLOADING/SWITCHING/LOADING;
sanitized `last_error` (no secrets, ≤300 chars).
