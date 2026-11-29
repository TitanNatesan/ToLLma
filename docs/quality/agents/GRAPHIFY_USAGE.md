# GRAPHIFY_USAGE — preferred code-navigation tool (with staleness guard)

## Server

- Name: `graphify` (`MCP Servers` row in AGENTS.md; config
  `.opencode/opencode.json:11-18`).
- Command: `python3 -m graphify.serve graphify-out/graph.json`
  (local stdio server; catalog timeout 60000, execution timeout 60000).
- Access model: inherited by ALL agents — MCP servers declared in
  `opencode.json` are provisioned to the session and every subagent.
  No per-agent grant needed; scope usage per prompt (least privilege).
  `general`/`explore` are the primary graph consumers; `backend`,
  `frontend`, `rust`, `db`, `debugger` may be tasked with graph queries
  inside their scope; `reviewer` (no shell) receives graph excerpts via
  the orchestrator, never queries directly.

## Tool surface

| Need | MCP tool | CLI equivalent (fallback / refresh) |
|---|---|---|
| Symbol def/callers/deps | `query` | `graphify query "<symbol>"` |
| Path between two symbols | `path` | `graphify path <a> <b>` |
| Explain subgraph / impact | `explain` | `graphify explain "<scope>"` |
| Rebuild stale index | — | `graphify update .` (mandated prerequisite, below) |

Prefer Graphify for structure/callers/dependency questions; prefer
`context7` for library docs, `postgres` MCP for live schema, `grep` +
language tooling (rg, `tsc`, `cargo`, `pytest --collect-only`) as the
ground-truth fallback.

## STALENESS WARNING (read before every use)

- Rule (generic): treat the index as stale until a refresh covering the
  working tree is confirmed. If the index mtime / `built_at_commit`
  predates HEAD, run `graphify update .` BEFORE citing graph results in
  any prompt, report, or review. The orchestrator states the refresh in
  the dispatch (protocol item 8); agents re-verify surprising results
  against grep/language tooling. The file watcher does not self-heal —
  never assume freshness.
- FALLBACK: when the index is stale or a symbol is missing, use
  `rg` + compiler/test collectors (`tsc --noEmit`, `pytest
  --collect-only`, `cargo metadata`) as ground truth.
- NEVER invent results: no graph edge, path, or caller claim without a
  tool response or a grep/compiler citation. A missing node means
  "not indexed", never "does not exist".

## Refresh log (dated facts, not rules)

- Pre-refresh index last covered the Nov 9 tree (missed `rust/gateway/**`
  under its old `rust/s1-gateway` crate name, `backend/apps/**`, and all
  Wave 1–3 / L-series renames).
- 2026-11-29: refreshed to `c44b79f` (= HEAD, verified via
  `built_at_commit`); 630 `rust_*` nodes; file watcher BLOCKED
  (`graphify-out/watch.log`: `ModuleNotFoundError: No module named
  'watchdog'`).
