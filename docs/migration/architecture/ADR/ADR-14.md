# ADR-14 — Service deployment topology (3 deployables + sidecars)

Status: NEW, per audit §6 + strangler §7 (2026-11-25).

- Deployables: `gateway-py` (S1 Python extraction target, S1-02) → `gateway-rs` after S2 gate; `runtime-py` (S2 adapters verbatim, S1-03); `platform-workspace-py` (S3+S4 one image, S1-04) splitting only on the ADR-02 trigger. Data: `postgres`, `valkey`, `qdrant`. Sidecars unchanged: `embd :8002`, `ocr :8003`, `laya :8001` (F-35).
- Each deployable exposes `/health/ready`; Compose gains per-service healthchecks + resource caps. S1 scales horizontally first (stateless); S2 by provider family; S3/S4 as units.
- Tracing: `X-Request-ID` propagation now (ADR-06), OTel spans later against current `traces/spans` tables.
