# §9 Implementation Roadmap (Stage B)

Status: **PLAN ONLY — Not-started.** Cutover NOT authorized
(`docs/quality/CUTOVER_CHECKLIST.md:1-4,31-33`). Phase order follows
`docs/architecture/TOLLMA_ARCHITECTURE_ROADMAP.md` P0–P7, mapped onto the
`09_ARCHITECTURE_TRANSFORMATION_REQUIREMENTS.md` requirement IDs and the
`02` audit decisions C-01..C-26 / R-1..R-7. No phase introduces a new service.

## Dependency graph

```mermaid
flowchart TB
    P0["P0 contract freeze [S]<br/>REQ-P0-07 · C-15"]
    P1["P1 transport hygiene [S]<br/>REQ-P2-03 pooling · REQ-P2-04 headers"]
    P2["P2 broker cutover [M]<br/>REQ-P0-01 · REQ-P0-02 N-01<br/>C-03/C-04/C-05 · R-2"]
    P3["P3 ledger-first [M]<br/>REQ-P0-05 · REQ-P1-03/04/05<br/>C-08/C-15 · MONEY-002"]
    P4["P4 outbox contract [S]<br/>REQ-P2-06 · C-25"]
    P5["P5 parity gates [L]<br/>REQ-P1-01/02/05 · REQ-P2-05 Vertex spike<br/>C-01/C-06/C-23"]
    P6["P6 cutover + rehearsal [M]<br/>REQ-P0-06 gates · REQ-P0-03 KEK runbook<br/>REQ-P0-04 tombstones · R-4/R-5"]
    P7["P7 mount removal + schema prep [L]<br/>REQ-P3-01 R-1..R-7 · REQ-P3-02/03/04<br/>C-26 · additive-only DDL"]
    P0 --> P1 --> P2 --> P3 --> P4 --> P5 --> P6 --> P7
    P6 -.->|"fail → gateway-py standby<br/>Valkey drain ≤60s TTL"| GPY["gateway-py standby"]
    P7 -.->|"rollback-of-rollback<br/>monolith profile untouched"| MONO["monolith profile"]
```

## Phase order + exit criteria

| Phase | Requirements | Predecessors | Exit criteria (all must be green) | Effort |
|---|---|---|---|---|
| P0 contract freeze | REQ-P0-07 | None | Fixtures 10/10; contracts diff intentionally empty; 2 unschematized endpoints waived or schematized; money-as-string wire recorded | S |
| P1 transport hygiene | REQ-P2-03, REQ-P2-04 | P0 | No per-call client construction (BE-12 verify-green-else-Not-started per REQ-P2-03); header audit green; SSE caps + drain confirmed both gateways | S |
| P2 broker cutover | REQ-P0-01, REQ-P0-02 | P0–P1 | Runtime zero PG connections under cutover env; N-01 per-seam tests green; `LocalCredentialProvider` test-only; R-2 precondition met | M |
| P3 ledger-first | REQ-P0-05, REQ-P1-03, REQ-P1-04, REQ-P1-05 | P2 | S1 zero direct PG to owner tables; ledger totals reconcile; settle/refund roundtrips green; claim-before-reserve green both edges | M |
| P4 outbox contract | REQ-P2-06, REQ-P2-01, REQ-P2-02 | P3 | Contract doc published + (first consumer \| explicit no-broker decision); worker pinning verified; schedulers single-owner | S |
| P5 parity gates | REQ-P1-01, REQ-P1-02, REQ-P2-05 | P2–P4 | Parity matrix green or ADR-waived (10 gates); adapters via factory; Vertex spike verdicted on evidence | L |
| P6 cutover + rehearsal **[OWNER-APPROVAL]** | REQ-P0-06, REQ-P0-03, REQ-P0-04 | P5 | 6 cutover gates signed; KEK runbook drilled (no prod rotation); tombstone-race tests green; rollback rehearsed + timed; gateway-py hot standby | M |
| P7 removal + schema prep **[OWNER-APPROVAL]** | REQ-P3-01..04 | P6 stable | Platform boots without gateway mounts; per-row R-1..R-7 preconditions evidenced; single Alembic head green; additive schemas only; Wave 5 renames with cutover | L |

Worker pinning (REQ-P2-01) and contract freeze hold across all phases: no
worker moves, no new service, no destructive DDL in any phase. NEVER-REMOVE
list (`02` §4.4) enforced at every phase gate. No parallel TI without strict
expiry + removal requirement (see `09` header rule).

## Validation performed

1. `python3 -c` fence sanity (balanced fences) + Mermaid keyword check
   (`flowchart`, `-->` present, node IDs unique).
2. `git diff --check` on the two target files only (no staging, no commits).
