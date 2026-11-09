# Migration Report (V2 campaign)

Chain (linear, single head): `229b12f96076` → `38aa765cebc8` → `c41d7e2a9b03` → `c986cb801cce` (P1 capability flags) → `routing_rel13` (P2 routing/decisions/pools/events/holds) → `prompts_embd15` (P3 prompts/embedding_models/mappings) → `kb_phase4` (+FK tightening with orphan cleanup) → `agents_p5` (16 tables;prompt FK tightening WITHOUT deletes — fail-loud) → `memory_p6` → `memory_p6b_widen_checks` (head: CHECK widening + orphan cleanup).

Verified: fresh base→head upgrade, downgrade/re-upgrade round-trips, `alembic check` clean, single head. Dev DB upgraded to head. No destructive migrations shipped (DELETEs removed before commit; orphan cleanups only on new unpopulated FK targets).
