# Phase 3 Report — Prompts, Embedding (`embd`), OCR: COMPLETE

Date: 2026-11-09. Branch `org`. All 11 requirements implemented, reviewed, fixed, tested, integrated.

## Requirements

| ID | Result | Evidence |
|---|---|---|
| 3.1 Prompt management | COMPLETE | Templates/versions/associations; draft→published→archived, pointer moves, rollback; render/test/compare gateway-billed; UI at /prompts |
| 3.2 Independent `embd` | COMPLETE | Mountable FastAPI sub-apps (embd + ocr), stable internal API, Bearer auth, health/readiness; single-process-first, no compose change |
| 3.3 Provider adapters | COMPLETE | `EmbeddingAdapter` interface + OpenAI-compatible + custom-endpoint; capability-validated; zero hardcoding |
| 3.4 Qwen3-VL-Embedding-2B | COMPLETE (UNVERIFIED) | Registered as recommended default, `is_active=False`, dims None → refuses embeds; verification runbook documented; nothing invented (models.dev unreachable from host) |
| 3.5 Platform + user config | COMPLETE | Registry CRUD (admin-gated writes) + /default + POST .../test probe; UI remapped to REAL routes; per-provider assignment + default-pointer PATCH honestly reported missing (registry is platform-global; UI read-only where no backend) |
| 3.6 Registry | COMPLETE | `embedding_models` table + API; writes admin-gated (H1), deployment_ref redacted (H2), identity-change guard (H3), status default disabled (M9) |
| 3.7 Migration infra | COMPLETE | `kb_chunk_embeddings`, `kb_embedding_migrations`, `memory_fact_embeddings` tables + mapping helpers; dual-write protocol ready for P4/P5 |
| 3.8/3.9/3.10 OCR | COMPLETE (UNVERIFIED model) | Separate extractor interface + service; native-vs-OCR routing; normalized schema + provenance; page/batch limits, partial failures |
| 3.11 Tests | COMPLETE | 60+4 backend pass; auth/capability/probe tests; live-inference marked BLOCKED (2 skips), never fabricated |

## Review → fix cycle

H1 (admin gate), H2 (deployment_ref redaction), H3 (identity guard), M4 (port 8002), M5 (health inventory), M6 (::text[] cast), M7 (compare a==b 422), M8 (archive-pointer), M9 (default disabled) + frontend L10/L11 — all fixed, verified. Laya pin fixed (test-only, intentional 5d99a77 upgrade). Contracts doc note: Bearer-gated /health full-body shape (minor doc follow-up).

## Migration

`prompts_embd15` (head): 7 tables; fresh-upgrade verified; `alembic check` clean.

## Honest limitations

Real model inference untested (no model access; 2 BLOCKED skips). Qwen metadata UNVERIFIED. Per-provider embedding assignment + set-default endpoint have no backend (UI read-only). OCR quality evals belong to P6.
