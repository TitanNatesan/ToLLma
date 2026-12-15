# Development Documentation

| Document | Scope |
|---|---|
| [coding-standards.md](coding-standards.md) | Language/layering conventions, rules summary, repo invariants, quality gates |
| [testing-strategy.md](testing-strategy.md) | Test layers, isolation rules, commands, reporting requirements, known skip/environment patterns |
| [contribution-guide.md](contribution-guide.md) | Setup, branch/commit/PR workflow, review expectations, documentation contribution |
| [CREDENTIAL_ROTATION.md](CREDENTIAL_ROTATION.md) | SEC-04 KEK rotation runbook (approval gates pending; key frozen v1) |
| [RUST_CUTOVER.md](RUST_CUTOVER.md) | Rust gateway service identity/cutover notes |

Active agent/workflow instructions live outside product docs and are preserved unchanged: [`../../AGENTS.md`](../../AGENTS.md), [`.opencode/rules/`](../../.opencode/rules/), [`.opencode/agents/`](../../.opencode/agents/), [`.opencode/commands/`](../../.opencode/commands/), [`frontend/AGENTS.md`](../../frontend/AGENTS.md), and `docs/quality/agents/` (active orchestration docs referenced by AGENTS). The canonical contributor summary is [contribution-guide.md](contribution-guide.md); [`../CONTRIBUTING.md`](../CONTRIBUTING.md) is a pointer to it.
