# ADR-14 — Service deployment topology (3 deployables + sidecars)

Status: NEW, per audit §6 + strangler §7 (2026-11-25).

- Deployables: `gateway-py` (S1 Python extraction target, S1-02) → `gateway-rs` after S2 gate; `runtime-py` (S2 adapters verbatim, S1-03); `platform-workspace-py` (S3+S4 one image, S1-04) splitting only on the ADR-02 trigger. Data: `postgres`, `valkey`, `qdrant`. Sidecars unchanged: `embd :8002`, `ocr :8003`, `laya :8001` (F-35).
- Each deployable exposes `/health/ready`; Compose gains per-service healthchecks + resource caps. S1 scales horizontally first (stateless); S2 by provider family; S3/S4 as units.
- Tracing: `X-Request-ID` propagation now (ADR-06), OTel spans later against current `traces/spans` tables.

## Amendment 2026-11-26 (Part 4 Wave 0 — canonical service naming)

Status: ACCEPTED (supersedes the `gateway-py → gateway-rs`, `runtime-py`,
`platform-workspace-py` working names above for all future work).

- Canonical deployable identities: `gateway` (Rust edge), `gateway-python-legacy`
  (retained Python S1), `provider-runtime` (S2), `platform-workspace` (S3+S4,
  one image; S3=platform partition, S4=workspace partition — logical split,
  co-hosted). Sidecars `embd`/`ocr`/`laya` and `postgres`/`valkey`/`qdrant`/
  `frontend`/`backend` (monolith, retire-don't-rename) are unchanged.
- Env-var policy: KEEP `S2_BASE_URL`/`S3_BASE_URL`/`S4_BASE_URL` names, change
  values (`http://provider-runtime:8000`, `http://platform-workspace:8000` ×2);
  both S3+S4 vars kept with equal values (logical split preserved). Secret and
  config names (`INTERNAL_SERVICE_TOKEN`, `SERVICE_JWT_SECRET`,
  `SPEND_SNAPSHOT_URL`) are never renamed.
- Module-dir policy: KEEP `backend/apps/*_app`, `services/clients/s*`,
  `rust/s1-gateway` dir and crate name until the physical rename waves;
  identity renames never touch module paths, DB tables, Alembic revisions,
  public/internal/health route paths, or historical reports (annotate only).
- Physical renames land in waves 1→2→3 per
  `docs/quality/architecture/SERVICE_NAMING_AUDIT.md` (each atomic:
  compose+env+docs+tests, with rollback); Wave 4 (env versioning) defaults
  to SKIP; Wave 5 (frontend `BACKEND_URL` + monolith retirement) rides the
  traffic cutover, never solo. No wave lands without explicit orchestrator
  `GO WAVE <N>` after its Go criteria are evidenced.
