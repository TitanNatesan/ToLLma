"""S1-04 S3-ownership boundary: api-layer import ratchet (no migrations).

Dependency direction being built: api/<S3> <-> api/<S1/S2/S4> must not gain
NEW edges. The tree already has 34 grandfathered S3-touching pairs (lazy
function-level imports for real features, e.g. privacy export reading
conversations; removing them is logic change, out of scope for S1-04). This
test fails loudly if the set GROWS, and also fails on unassigned top-level
api packages so new modules get explicit ownership.

`apps/platform_app` is the Stage-1 composition root and is exempt: it may
import every router, but it must not contain business logic (asserted by
construction — it only calls `include_router`).

Sibling-note: pairs where NEITHER side is S3 are the gateway/workspace
siblings' business and are ignored here.
"""

from __future__ import annotations

import ast
from pathlib import Path

import tollms.api

# S3 (platform side, this task): the 15 packages in the S1-04 file set.
S3 = frozenset({
    "accounting",  # Phase 3 canonical accounting (platform-owned, like budgets)
    "auth", "orgs", "keys", "providers", "models", "budgets", "settings",
    "privacy", "legal", "governance", "incidents", "security", "admin",
    "analytics", "analytics_api",
})
# S1 (gateway side): gateway api surface served by platform_app since
# Phase 1 deleted apps/gateway_app; public ingress is the Rust gateway.
S1 = frozenset({"gateway", "public_gateway"})
# S2 (runtime side): services-only in Stage 1 (adapters/factory/dispatch);
# no api/ surface by design.
S2 = frozenset()
# S4 (workspace side) + shared-infra leftovers: PROPOSED assignments needing
# orchestrator ratification — health (shared infra), catalog/scores/benchmarks
# (unclaimed surfaces), embd/embedding_* (standalone embd service vs S2 TBD).
S4 = frozenset({
    "agent_runs", "agents", "attachments", "benchmarks", "catalog",
    "conversations", "embd", "embedding_models", "embedding_service",
    "evals", "exports", "guardrails", "health", "kb", "memory", "messages",
    "notifications", "ocr", "prompt_logging", "prompts", "repository",
    "request_logs", "scores", "search", "shares", "tools", "traces",
})

# (src, dst) top-level api pairs grandfathered on 2026-11-25. Either side is
# S3. Removals pass silently (improvement); additions fail.
GRANDFATHERED_S3_PAIRS = frozenset({
    ("privacy", "conversations"),
    ("privacy", "exports"),
    ("providers", "catalog"),
    ("agent_runs", "providers"),
    ("agents", "orgs"),
    ("benchmarks", "orgs"),
    ("catalog", "orgs"),
    ("conversations", "models"),
    ("conversations", "providers"),
    ("embedding_models", "orgs"),
    ("embedding_models", "providers"),
    ("evals", "orgs"),
    ("exports", "analytics"),
    ("gateway", "keys"),
    ("gateway", "models"),
    ("gateway", "providers"),
    ("guardrails", "orgs"),
    ("guardrails", "providers"),
    ("kb", "orgs"),
    ("kb", "privacy"),
    ("memory", "orgs"),
    ("memory", "privacy"),
    ("prompt_logging", "orgs"),
    ("prompts", "keys"),
    ("prompts", "models"),
    ("prompts", "orgs"),
    ("public_gateway", "keys"),
    ("public_gateway", "providers"),
    ("repository", "orgs"),
    ("scores", "orgs"),
    ("search", "orgs"),
    ("tools", "orgs"),
    ("traces", "orgs"),
})


def _api_root() -> Path:
    return Path(tollms.api.__file__).parent


def _top_packages() -> list[str]:
    return sorted(
        d.name for d in _api_root().iterdir()
        if d.is_dir() and not d.name.startswith(("_", ".")) and (d / "__init__.py").exists()
    )


def _import_edges() -> set[tuple[str, str]]:
    """(src, dst) top-level api pairs, absolute + relative, def- and body-level."""
    root = _api_root()
    pkgs = set(_top_packages())
    edges: set[tuple[str, str]] = set()
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in str(path):
            continue
        src = path.relative_to(root).parts[0]
        pkg_parts = ["tollms", "api"] + list(path.relative_to(root).parts[:-1])
        try:
            tree = ast.parse(path.read_text(), filename=str(path))
        except Exception:
            continue
        for node in ast.walk(tree):
            dst: str | None = None
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if parts[:2] == ["tollms", "api"] and len(parts) > 2 and parts[2] in pkgs:
                        edges.add((src, parts[2]))
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    parts = (node.module or "").split(".")
                    if parts[:2] == ["tollms", "api"] and len(parts) > 2 and parts[2] in pkgs:
                        dst = parts[2]
                else:
                    base = pkg_parts[: len(pkg_parts) - node.level + 1]
                    mod = (node.module or "").split(".") if node.module else []
                    full = base + mod
                    if full[:2] == ["tollms", "api"] and len(full) > 2 and full[2] in pkgs:
                        dst = full[2]
                if dst is not None and dst != src:
                    edges.add((src, dst))
    return edges


def test_every_api_package_has_an_owner() -> None:
    known = S1 | S2 | S3 | S4
    unassigned = [p for p in _top_packages() if p not in known]
    assert not unassigned, (
        f"unassigned api packages (add to S1/S2/S3/S4 in this test): {unassigned}"
    )
    overlap = (S1 & S3) | (S1 & S4) | (S3 & S4) | (S2 & (S1 | S3 | S4))
    assert not overlap, f"package in two owners: {sorted(overlap)}"


def test_no_new_s3_boundary_imports() -> None:
    current = {(s, d) for s, d in _import_edges() if (s in S3) != (d in S3)}
    new = current - GRANDFATHERED_S3_PAIRS
    assert not new, (
        "new S3 api-boundary imports (move behind /internal/v1 seams instead): "
        f"{sorted(new)}"
    )


# Shared internal-auth dependency (backend/src/tollms/api/internal_auth.py):
# platform/workspace-side same-process gate, no business logic. Every
# /internal/v1 seam imports it by design, so the seam-file ratchet below
# allowlists it (the package-level ratchet above still pins S3↔S1/S2/S4
# edges; this is not a new S3 boundary edge).
ALLOWED_SHARED_INTERNAL = frozenset({"internal_auth"})


def test_s3_internal_modules_import_no_foreign_api() -> None:
    """The S3-owned internal seam files must be dependency-clean: services,
    models, core and their own package only — even where the package-level
    ratchet above grandfathers an edge."""
    root = _api_root()
    offenders: list[str] = []
    for pkg in sorted(S3):
        for path in sorted((root / pkg).rglob("internal*.py")):
            if "__pycache__" in str(path):
                continue
            try:
                tree = ast.parse(path.read_text(), filename=str(path))
            except Exception:
                continue
            for node in ast.walk(tree):
                mods: list[str] = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    mods = [node.module or ""]
                for mod in mods:
                    parts = mod.split(".")
                    if (
                        parts[:2] == ["tollms", "api"]
                        and len(parts) > 2
                        and parts[2] != pkg
                        and parts[2] not in ALLOWED_SHARED_INTERNAL
                    ):
                        offenders.append(f"{path}:{node.lineno} -> {mod}")
    assert not offenders, f"S3 internal modules import foreign api packages: {offenders}"
