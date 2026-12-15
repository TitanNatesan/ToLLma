# Internal Contract Schemas

Active JSON Schema (draft 2020-12) definitions and fixtures for `/internal/v1/*` contracts and shared wire shapes. These files are consumed at test time by backend runtime/contract tests and Rust differential tests.

- Canonical narrative/index: [`../../design/api/internal-api-contracts.md`](../../design/api/internal-api-contracts.md)
- Field-level design rationale (historical design record; status notes apply): [`../architecture/INTER_SERVICE_CONTRACTS.md`](../architecture/INTER_SERVICE_CONTRACTS.md)
- Fixtures are paired with schemas (`*.valid.json` / `*.edge.json`); keep additions compatible with additive-only v1 rules.
