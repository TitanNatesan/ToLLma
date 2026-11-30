"""PY-01 import-boundary test (full remediation).

Guards the api/services layering while orgs.common -> services.orgs
(items 1-2) and later moves land:

(a) services/** must never import tollms.api (hard fail, zero tolerance).
(b) *router*.py files must not import tollms.services directly — pinned
    shrink-only allow-list (FIX-ME item 13).
(c) no `from tollms.api.<other> import _*` private cross-module imports
    beyond the pinned shrink-only allow-list (FIX-ME items 1-2 for
    orgs.common importers, table-F follow-up for the rest).

(b)/(c) are SUBSET checks: the actual violations must be a subset of the
pinned set. A move that removes entries keeps the test green (progress, not
weakening — shrink the pinned list in the same change). Any NEW violation
fails the test.

AST-based (module source is parsed, never executed: no router/service
import side effects), so comments/docstrings cannot trip it.

Limitation (stale-graphify note): the index was treated as stale; this file
was built from grep/AST inventory only, no graphify results.
"""

import ast
from pathlib import Path

import tollms.api
import tollms.core
import tollms.services

API_ROOT = Path(tollms.api.__file__).parent
CORE_ROOT = Path(tollms.core.__file__).parent
SVC_ROOT = Path(tollms.services.__file__).parent
SRC_ROOT = API_ROOT.parent.parent  # src/ dir (pins look like tollms/api/...)


def _rel(path: Path) -> str:
    return path.relative_to(SRC_ROOT).as_posix()


def _dotted(path: Path, root: Path, top: str) -> str:
    rel = path.relative_to(root).with_suffix("")
    parts = [top, *rel.parts]
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _resolve_from(path: Path, root: Path, top: str, node: ast.ImportFrom) -> str:
    """Resolve an ImportFrom to an absolute dotted module ("" if unresolvable)."""
    if node.level == 0:
        return node.module or ""
    pkg = _dotted(path, root, top).split(".")
    if path.name != "__init__.py":
        pkg = pkg[:-1]
    base = pkg[: len(pkg) - node.level + 1]
    if node.module:
        base = base + node.module.split(".")
    return ".".join(base)


def _walk(tree: ast.AST):
    return [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]


# ---------------------------------------------------------------------------
# (b) pinned router -> tollms.services imports (shrink-only; FIX-ME item 13).
# Each entry is (router relpath, services module, imported name).
# ---------------------------------------------------------------------------
EXPECTED_ROUTER_SERVICE_IMPORTS: set[tuple[str, str, str]] = {
    # item 11 sanctioned: api-key auth moved to services (router->services shared auth)
    ("tollms/api/agent_runs/router.py", "tollms.services.gateway.auth", "api_key_required"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "AdminWindow"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "api_keys"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "cache"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "costs"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "dashboard"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "errors"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "health"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "live_health"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "media"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "models"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "providers"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "tokens"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "usage"),
    ("tollms/api/admin/router.py", "tollms.services.admin", "users"),
    # item 12 sanctioned: analytics RangeQuery/resolve_range moved to services (router->services shared analytics ranges)
    ("tollms/api/admin/router.py", "tollms.services.analytics.ranges", "RangeQuery"),
    ("tollms/api/admin/router.py", "tollms.services.analytics.ranges", "resolve_range"),
    ("tollms/api/attachments/router.py", "tollms.services.gateway.attachments", "max_bytes"),
    ("tollms/api/attachments/router.py", "tollms.services.gateway.attachments", "storage_root"),
    ("tollms/api/auth/router.py", "tollms.services.cache", "keys"),
    ("tollms/api/auth/router.py", "tollms.services.cache.manager", "get_manager"),
    ("tollms/api/auth/router.py", "tollms.services.observability.events", "emit"),
    ("tollms/api/conversations/router.py", "tollms.services.cache", "keys"),
    ("tollms/api/gateway/router.py", "tollms.services.reliability.idempotency", "normalize_key"),
    ("tollms/api/health/router.py", "tollms.services.cache", "client"),
    ("tollms/api/health/router.py", "tollms.services.cache.metrics", "metrics"),
    ("tollms/api/public_gateway/router.py", "tollms.services.gateway", "translators"),
    ("tollms/api/public_gateway/router.py", "tollms.services.gateway.unified", "UnifiedRequest"),
    # item 8 sanctioned: session cookies moved to services (router->services shared session)
    ("tollms/api/orgs/invitations/router.py", "tollms.services.auth.sessions", "set_session_cookies"),
    ("tollms/api/repository/router.py", "tollms.services.model_repository.mapping", "map_models"),
}

# ---------------------------------------------------------------------------
# (c) pinned `from tollms.api.<other> import _*` triples (shrink-only).
# Each entry is (importer relpath, target module, private name).
# FIX-ME items 1-2: every importer of tollms.api.orgs.common.* privates
# (moves to tollms.services.orgs). Table-F follow-up: the non-common
# cross-domain private imports at the end of the list.
# ---------------------------------------------------------------------------
_G = "tollms.api.orgs.common.guards"
_A = "tollms.api.orgs.common.audit"
_GW = "tollms.api.gateway._shared"
EXPECTED_PRIVATE_API_IMPORTS: set[tuple[str, str, str]] = {
    # -- external domains -> orgs.common (FIX-ME items 1-2) --
    ("tollms/api/agents/service.py", _G, "_member_org"),
    ("tollms/api/benchmarks/service.py", _G, "_member_org"),
    ("tollms/api/benchmarks/service.py", _G, "_require_perm"),
    ("tollms/api/budgets/service.py", _G, "_member_org"),
    ("tollms/api/budgets/service.py", _G, "_require_perm"),
    ("tollms/api/catalog/service.py", _G, "_escape_like"),
    ("tollms/api/embedding_models/service.py", _G, "_member_org"),
    ("tollms/api/evals/service.py", _G, "_member_org"),
    ("tollms/api/guardrails/service.py", _G, "_member_org"),
    ("tollms/api/guardrails/service.py", _G, "_require_perm"),
    ("tollms/api/keys/organization_service.py", _A, "_audit"),
    ("tollms/api/keys/organization_service.py", _G, "_clamp_limit"),
    ("tollms/api/keys/organization_service.py", _G, "_clamp_offset"),
    ("tollms/api/keys/organization_service.py", _G, "_search_like"),
    ("tollms/api/memory/service.py", _G, "_member_org"),
    ("tollms/api/models/service.py", _A, "_audit"),
    ("tollms/api/models/service.py", _G, "_escape_like"),
    ("tollms/api/prompt_logging/records.py", _A, "_audit"),
    ("tollms/api/prompt_logging/records.py", _G, "_member_org"),
    ("tollms/api/prompt_logging/records.py", _G, "_parse_time"),
    ("tollms/api/prompt_logging/records.py", _G, "_require_perm"),
    ("tollms/api/prompt_logging/settings.py", _A, "_audit"),
    ("tollms/api/prompt_logging/settings.py", _G, "_member_org"),
    ("tollms/api/prompt_logging/settings.py", _G, "_require_perm"),
    ("tollms/api/prompts/service.py", _G, "_member_org"),
    ("tollms/api/providers/organization_service.py", _A, "_audit"),
    ("tollms/api/repository/service.py", _G, "_escape_like"),
    ("tollms/api/scores/service.py", _G, "_member_org"),
    ("tollms/api/scores/service.py", _G, "_require_perm"),
    ("tollms/api/search/groups.py", _G, "_member_org"),
    ("tollms/api/tools/service.py", _G, "_member_org"),
    ("tollms/api/traces/service.py", _G, "_member_org"),
    # -- orgs.* -> orgs.common (FIX-ME items 1-2) --
    ("tollms/api/orgs/analytics/service.py", _G, "_ORG_NOT_FOUND"),
    ("tollms/api/orgs/analytics/service.py", _G, "_live_membership"),
    ("tollms/api/orgs/analytics/service.py", _G, "_member_org"),
    ("tollms/api/orgs/analytics/service.py", _G, "_parse_time"),
    ("tollms/api/orgs/analytics/service.py", _G, "_parse_uuid"),
    ("tollms/api/orgs/audit/service.py", _G, "_clamp_limit"),
    ("tollms/api/orgs/audit/service.py", _G, "_member_org"),
    ("tollms/api/orgs/audit/service.py", _G, "_parse_time"),
    ("tollms/api/orgs/audit/service.py", _G, "_parse_uuid"),
    ("tollms/api/orgs/audit/service.py", _G, "_require_perm"),
    ("tollms/api/orgs/budgets/service.py", _A, "_audit"),
    ("tollms/api/orgs/budgets/service.py", _G, "_ORG_NOT_FOUND"),
    ("tollms/api/orgs/budgets/service.py", _G, "_member_org"),
    ("tollms/api/orgs/budgets/service.py", _G, "_require_perm"),
    ("tollms/api/orgs/invitations/service.py", _A, "_audit"),
    ("tollms/api/orgs/invitations/service.py", _A, "_notify"),
    ("tollms/api/orgs/invitations/service.py", _G, "_VALID_KINDS"),
    ("tollms/api/orgs/invitations/service.py", _G, "_any_membership"),
    ("tollms/api/orgs/invitations/service.py", _G, "_check_grantable"),
    ("tollms/api/orgs/invitations/service.py", _G, "_clamp_limit"),
    ("tollms/api/orgs/invitations/service.py", _G, "_clamp_offset"),
    ("tollms/api/orgs/invitations/service.py", _G, "_get_org"),
    ("tollms/api/orgs/invitations/service.py", _G, "_live_membership"),
    ("tollms/api/orgs/invitations/service.py", _G, "_member_org"),
    ("tollms/api/orgs/invitations/service.py", _G, "_require_perm"),
    ("tollms/api/orgs/invitations/service.py", _G, "_resolve_sets"),
    ("tollms/api/orgs/invitations/service.py", _G, "_search_like"),
    ("tollms/api/orgs/invitations/service.py", _G, "_set_codes"),
    ("tollms/api/orgs/members/service.py", _A, "_audit"),
    ("tollms/api/orgs/members/service.py", _A, "_notify"),
    ("tollms/api/orgs/members/service.py", _G, "_VALID_STATES"),
    ("tollms/api/orgs/members/service.py", _G, "_any_membership"),
    ("tollms/api/orgs/members/service.py", _G, "_clamp_limit"),
    ("tollms/api/orgs/members/service.py", _G, "_clamp_offset"),
    ("tollms/api/orgs/members/service.py", _G, "_live_membership"),
    ("tollms/api/orgs/members/service.py", _G, "_member_org"),
    ("tollms/api/orgs/members/service.py", _G, "_require_perm"),
    ("tollms/api/orgs/members/service.py", _G, "_search_like"),
    ("tollms/api/orgs/overview/router.py", _G, "_member_org"),
    ("tollms/api/orgs/overview/service.py", _A, "_audit"),
    ("tollms/api/orgs/overview/service.py", _G, "_escape_like"),
    ("tollms/api/orgs/overview/service.py", _G, "_live_membership"),
    ("tollms/api/orgs/overview/service.py", _G, "_member_org"),
    ("tollms/api/orgs/overview/service.py", _G, "_require_perm"),
    ("tollms/api/orgs/permissions/service.py", _A, "_audit"),
    ("tollms/api/orgs/permissions/service.py", _G, "_check_grantable"),
    ("tollms/api/orgs/permissions/service.py", _G, "_clamp_limit"),
    ("tollms/api/orgs/permissions/service.py", _G, "_clamp_offset"),
    ("tollms/api/orgs/permissions/service.py", _G, "_live_membership"),
    ("tollms/api/orgs/permissions/service.py", _G, "_member_org"),
    ("tollms/api/orgs/permissions/service.py", _G, "_require_perm"),
    ("tollms/api/orgs/permissions/service.py", _G, "_resolve_sets"),
    ("tollms/api/orgs/permissions/service.py", _G, "_search_like"),
    ("tollms/api/orgs/permissions/service.py", _G, "_set_codes"),
    ("tollms/api/orgs/requests/service.py", _A, "_audit"),
    ("tollms/api/orgs/requests/service.py", _A, "_notify"),
    ("tollms/api/orgs/requests/service.py", _G, "_ORG_NOT_FOUND"),
    ("tollms/api/orgs/requests/service.py", _G, "_VALID_STATUSES"),
    ("tollms/api/orgs/requests/service.py", _G, "_check_grantable"),
    ("tollms/api/orgs/requests/service.py", _G, "_clamp_limit"),
    ("tollms/api/orgs/requests/service.py", _G, "_clamp_offset"),
    ("tollms/api/orgs/requests/service.py", _G, "_get_org"),
    ("tollms/api/orgs/requests/service.py", _G, "_live_membership"),
    ("tollms/api/orgs/requests/service.py", _G, "_member_org"),
    ("tollms/api/orgs/requests/service.py", _G, "_resolve_sets"),
    ("tollms/api/orgs/requests/service.py", _G, "_search_like"),
    ("tollms/api/orgs/requests/service.py", _G, "_set_codes"),
    ("tollms/api/orgs/teams/service.py", _A, "_audit"),
    ("tollms/api/orgs/teams/service.py", _G, "_any_membership"),
    ("tollms/api/orgs/teams/service.py", _G, "_check_grantable"),
    ("tollms/api/orgs/teams/service.py", _G, "_clamp_limit"),
    ("tollms/api/orgs/teams/service.py", _G, "_clamp_offset"),
    ("tollms/api/orgs/teams/service.py", _G, "_live_membership"),
    ("tollms/api/orgs/teams/service.py", _G, "_member_org"),
    ("tollms/api/orgs/teams/service.py", _G, "_require_perm"),
    ("tollms/api/orgs/teams/service.py", _G, "_resolve_sets"),
    ("tollms/api/orgs/teams/service.py", _G, "_search_like"),
    ("tollms/api/orgs/teams/service.py", _G, "_set_codes"),
    # -- non-common cross-domain privates (table-F follow-up) --
    ("tollms/api/orgs/analytics/service.py", "tollms.api.orgs.teams.service", "_get_team"),
    ("tollms/api/orgs/budgets/service.py", "tollms.api.orgs.keys.service", "_allocated_budget"),
    ("tollms/api/orgs/invitations/service.py", "tollms.api.orgs.overview.service", "_read_org"),
    ("tollms/api/orgs/keys/service.py", "tollms.api.keys.organization_service", "_allocated_budget"),
    ("tollms/api/orgs/keys/service.py", "tollms.api.keys.organization_service", "_org_key_select"),
    ("tollms/api/orgs/keys/service.py", "tollms.api.keys.organization_service", "_read_org_key"),
    ("tollms/api/orgs/keys/service.py", "tollms.api.keys.organization_service", "_revoke_member_keys"),
    ("tollms/api/orgs/members/service.py", "tollms.api.orgs.keys.service", "_revoke_member_keys"),
    ("tollms/api/orgs/requests/service.py", "tollms.api.orgs.invitations.service", "_activate_membership"),
    ("tollms/api/orgs/requests/service.py", "tollms.api.orgs.invitations.service", "_approver_ids"),
    ("tollms/api/orgs/requests/service.py", "tollms.api.orgs.invitations.service", "_expire_due"),
    ("tollms/api/orgs/requests/service.py", "tollms.api.orgs.invitations.service", "_read_invitation"),
    ("tollms/api/prompt_logging/records.py", "tollms.api.prompt_logging.settings", "_live_setting"),
    ("tollms/api/tools/service.py", "tollms.api.agents.service", "_member_org_ids"),
    # -- SANCTIONED same-package split: gateway service/stream_service -> gateway._shared --
    # Full-remediation split: stream_service (setup/SSE/lifecycle) + service
    # (chat/tree/delegates) both import shared helpers from _shared; _shared
    # depends only on models/core/services - never back on service/stream_service -
    # so the import direction stays acyclic. Same-package ONLY; cross-domain and
    # cross-package private imports remain banned - do not extend this pattern.
    ("tollms/api/gateway/service.py", _GW, "_COUNT_RE"),
    ("tollms/api/gateway/service.py", _GW, "_MediaGenerationAdapter"),
    ("tollms/api/gateway/service.py", _GW, "_THINKING_CONFIG_TYPES"),
    ("tollms/api/gateway/service.py", _GW, "_adapter_reasoning_level"),
    ("tollms/api/gateway/service.py", _GW, "_assemble_attachments"),
    ("tollms/api/gateway/service.py", _GW, "_audit_live_route"),
    ("tollms/api/gateway/service.py", _GW, "_chat_estimate"),
    ("tollms/api/gateway/service.py", _GW, "_client_fingerprint"),
    ("tollms/api/gateway/service.py", _GW, "_cross_key_clash"),
    ("tollms/api/gateway/service.py", _GW, "_doc_block"),
    ("tollms/api/gateway/service.py", _GW, "_eligible_models"),
    ("tollms/api/gateway/service.py", _GW, "_enforce_chat_key"),
    ("tollms/api/gateway/service.py", _GW, "_enforce_key_model"),
    ("tollms/api/gateway/service.py", _GW, "_guardrail_action_text"),
    ("tollms/api/gateway/service.py", _GW, "_is_media_model"),
    ("tollms/api/gateway/service.py", _GW, "_key_expired"),
    ("tollms/api/gateway/service.py", _GW, "_media_part"),
    ("tollms/api/gateway/service.py", _GW, "_parse_image_intent"),
    ("tollms/api/gateway/service.py", _GW, "_parse_video_intent"),
    ("tollms/api/gateway/service.py", _GW, "_release_chat_reservation"),
    ("tollms/api/gateway/service.py", _GW, "_require_chat_key"),
    ("tollms/api/gateway/service.py", _GW, "_require_same_fingerprint"),
    ("tollms/api/gateway/service.py", _GW, "_resolve"),
    ("tollms/api/gateway/service.py", _GW, "_resolve_image_reference"),
    ("tollms/api/gateway/service.py", _GW, "_select_media_operation"),
    ("tollms/api/gateway/service.py", _GW, "_transcribe_or_fail"),
    ("tollms/api/gateway/service.py", _GW, "_transcriber"),
    ("tollms/api/gateway/service.py", _GW, "_video_fallback"),
    ("tollms/api/gateway/stream_service.py", _GW, "_MediaGenerationAdapter"),
    ("tollms/api/gateway/stream_service.py", _GW, "_adapter_reasoning_level"),
    ("tollms/api/gateway/stream_service.py", _GW, "_assemble_attachments"),
    ("tollms/api/gateway/stream_service.py", _GW, "_audit_live_route"),
    ("tollms/api/gateway/stream_service.py", _GW, "_chat_estimate"),
    ("tollms/api/gateway/stream_service.py", _GW, "_client_fingerprint"),
    ("tollms/api/gateway/stream_service.py", _GW, "_cross_key_clash"),
    ("tollms/api/gateway/stream_service.py", _GW, "_enforce_chat_key"),
    ("tollms/api/gateway/stream_service.py", _GW, "_enforce_key_model"),
    ("tollms/api/gateway/stream_service.py", _GW, "_guardrail_action_text"),
    ("tollms/api/gateway/stream_service.py", _GW, "_is_media_model"),
    ("tollms/api/gateway/stream_service.py", _GW, "_parse_image_intent"),
    ("tollms/api/gateway/stream_service.py", _GW, "_parse_video_intent"),
    ("tollms/api/gateway/stream_service.py", _GW, "_release_chat_reservation"),
    ("tollms/api/gateway/stream_service.py", _GW, "_require_chat_key"),
    ("tollms/api/gateway/stream_service.py", _GW, "_require_same_fingerprint"),
    ("tollms/api/gateway/stream_service.py", _GW, "_resolve"),
    ("tollms/api/gateway/stream_service.py", _GW, "_resolve_image_reference"),
    ("tollms/api/gateway/stream_service.py", _GW, "_select_media_operation"),
    ("tollms/api/gateway/stream_service.py", _GW, "_transcriber"),
    # -- SANCTIONED same-package split: gateway chat_service/tree_service -> gateway._shared (+ tree -> stream_service) --
    # PY-02 split 5: chat_service (run_chat + adoption) + tree_service (siblings +
    # regen) both import shared helpers from _shared; tree reaches the
    # single-flight row via stream_service._live_generation_row; _shared depends
    # only on models/core/services - never back on service/stream/chat/tree -
    # so the import direction stays acyclic. Same-package ONLY; cross-domain and
    # cross-package private imports remain banned - do not extend this pattern.
    ("tollms/api/gateway/chat_service.py", _GW, "_adapter_reasoning_level"),
    ("tollms/api/gateway/chat_service.py", _GW, "_assemble_attachments"),
    ("tollms/api/gateway/chat_service.py", _GW, "_audit_live_route"),
    ("tollms/api/gateway/chat_service.py", _GW, "_chat_estimate"),
    ("tollms/api/gateway/chat_service.py", _GW, "_client_fingerprint"),
    ("tollms/api/gateway/chat_service.py", _GW, "_cross_key_clash"),
    ("tollms/api/gateway/chat_service.py", _GW, "_enforce_chat_key"),
    ("tollms/api/gateway/chat_service.py", _GW, "_enforce_key_model"),
    ("tollms/api/gateway/chat_service.py", _GW, "_guardrail_action_text"),
    ("tollms/api/gateway/chat_service.py", _GW, "_is_media_model"),
    ("tollms/api/gateway/chat_service.py", _GW, "_release_chat_reservation"),
    ("tollms/api/gateway/chat_service.py", _GW, "_require_chat_key"),
    ("tollms/api/gateway/chat_service.py", _GW, "_require_same_fingerprint"),
    ("tollms/api/gateway/chat_service.py", _GW, "_resolve"),
    ("tollms/api/gateway/chat_service.py", _GW, "_transcriber"),
    ("tollms/api/gateway/tree_service.py", _GW, "_MediaGenerationAdapter"),
    ("tollms/api/gateway/tree_service.py", _GW, "_adapter_reasoning_level"),
    ("tollms/api/gateway/tree_service.py", _GW, "_chat_estimate"),
    ("tollms/api/gateway/tree_service.py", _GW, "_enforce_chat_key"),
    ("tollms/api/gateway/tree_service.py", _GW, "_enforce_key_model"),
    ("tollms/api/gateway/tree_service.py", _GW, "_guardrail_action_text"),
    ("tollms/api/gateway/tree_service.py", _GW, "_is_media_model"),
    ("tollms/api/gateway/tree_service.py", _GW, "_release_chat_reservation"),
    ("tollms/api/gateway/tree_service.py", _GW, "_require_chat_key"),
    ("tollms/api/gateway/tree_service.py", _GW, "_resolve"),
    ("tollms/api/gateway/tree_service.py", "tollms.api.gateway.stream_service", "_live_generation_row"),
    # -- SANCTIONED same-package split: gateway policy_service -> gateway._shared --
    # PY-02 split 7: policy_service (key gate + key picker) imports shared helpers
    # from _shared; _shared depends only on models/core/services - never back on
    # service/policy - so the import direction stays acyclic. Same-package ONLY;
    # cross-domain and cross-package private imports remain banned - do not extend this pattern.
    ("tollms/api/gateway/policy_service.py", _GW, "_eligible_models"),
    ("tollms/api/gateway/policy_service.py", _GW, "_enforce_key_model"),
    ("tollms/api/gateway/policy_service.py", _GW, "_key_expired"),
    ("tollms/api/gateway/policy_service.py", _GW, "_require_chat_key"),
    # -- SANCTIONED same-package split: gateway media_service/attachments -> gateway._shared + service -> media_service --
    # PY-02 split 8: media_service (intent/reference/estimates forward home) +
    # attachments (assemble/transcribe/video-fallback forward home) re-export
    # _shared-canonical objects verbatim (proven `is` identity); service imports
    # media names via media_service to keep one stable path. _shared depends
    # only on models/core/services - never back on service/media/attachments -
    # so the import direction stays acyclic. Same-package ONLY; cross-domain and
    # cross-package private imports remain banned - do not extend this pattern.
    ("tollms/api/gateway/attachments.py", _GW, "_assemble_attachments"),
    ("tollms/api/gateway/attachments.py", _GW, "_transcribe_or_fail"),
    ("tollms/api/gateway/attachments.py", _GW, "_transcriber"),
    ("tollms/api/gateway/attachments.py", _GW, "_video_fallback"),
    ("tollms/api/gateway/media_service.py", _GW, "_MediaGenerationAdapter"),
    ("tollms/api/gateway/media_service.py", _GW, "_is_media_model"),
    ("tollms/api/gateway/media_service.py", _GW, "_parse_image_intent"),
    ("tollms/api/gateway/media_service.py", _GW, "_parse_video_intent"),
    ("tollms/api/gateway/media_service.py", _GW, "_resolve_image_reference"),
    ("tollms/api/gateway/media_service.py", _GW, "_select_media_operation"),
    ("tollms/api/gateway/service.py", "tollms.api.gateway.media_service", "_parse_image_intent"),
    ("tollms/api/gateway/service.py", "tollms.api.gateway.media_service", "_parse_video_intent"),
    ("tollms/api/gateway/service.py", "tollms.api.gateway.media_service", "_resolve_image_reference"),
    ("tollms/api/gateway/service.py", "tollms.api.gateway.media_service", "_select_media_operation"),
    # -- SANCTIONED same-package split: public_gateway service/execution -> public_gateway._shared --
    # Full-remediation split: service (delegates) + execution (34-line re-export) both import
    # shared helpers from _shared; _shared depends only on models/core/services - never back
    # on service/execution - so the import direction stays acyclic. Same-package ONLY;
    # cross-domain and cross-package private imports remain banned - do not extend this pattern.
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_LimitsDenied"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_STATUS_CODES"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_absorb"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_denied_result"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_deny_event"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_error_code"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_execute_chat"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_execute_media"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_ip_allowed"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_log_request"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_media_cost"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_pick_options"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_provider_error_event"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_responses_usage_details"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_sse"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_stream_chat"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_tool_kwargs"),
    ("tollms/api/public_gateway/execution.py", "tollms.api.public_gateway._shared", "_usage_details"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_Prepared"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_REASONING_OFF_LEVELS"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_ReplayAdapter"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_absorb"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_audit_route"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_caller_org_ids"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_denied_result"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_deny_event"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_deterministic_generation_id"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_error_code"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_estimated_cost"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_execute_chat"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_execute_media"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_finalize_usage"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_guardrail_action_text"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_guardrail_invocation_parts"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_guardrail_post"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_guardrail_post_action_text"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_guardrail_pre"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_guardrail_text"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_idem_complete"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_idem_fail"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_idem_fingerprint"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_ip_allowed"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_log_request"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_media_cost"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_media_rate_card_for"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_org_cap_usd"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_pick_options"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_prepare"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_prompt_tokens"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_promptlog_capture"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_provider_error_event"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_reasoning_requested"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_rebuild_chat_outcome"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_rebuild_media_outcome"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_record_usage"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_release_reservation"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_replay_stored"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_require_capability"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_require_chat_capabilities"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_responses_usage_details"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_sse"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_stored_chat_outcome"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_stored_media_outcome"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_stream_chat"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_tool_kwargs"),
    ("tollms/api/public_gateway/service.py", "tollms.api.public_gateway._shared", "_usage_details"),
}


def test_services_never_import_tollms_api() -> None:
    """(a) hard boundary: services/ must not import tollms.api."""
    offenders = []
    for path in sorted(SVC_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in _walk(tree):
            if isinstance(node, ast.Import):
                hits = [a.name for a in node.names if a.name.split(".")[:2] == ["tollms", "api"]]
                offenders += [f"{_rel(path)}:{node.lineno} imports {h}" for h in hits]
            else:
                mod = _resolve_from(path, SVC_ROOT, "tollms.services", node)
                if mod.split(".")[:2] == ["tollms", "api"]:
                    offenders.append(f"{_rel(path)}:{node.lineno} from {mod}")
    assert not offenders, f"services/ must not import tollms.api: {offenders}"


def test_core_never_imports_tollms_services() -> None:
    """(d) hard boundary: core/ must not import tollms.services (PY-04 ports).

    Direction is services->core, never core->services. Core reaches Valkey
    only through injected ports (configure_*/reset_*); unwired core fails
    CLOSED (503), same as Valkey-down. Wire formats mirror
    services/cache/keys.py but are duplicated in core, never imported.
    """
    offenders = []
    for path in sorted(CORE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in _walk(tree):
            if isinstance(node, ast.Import):
                hits = [a.name for a in node.names if a.name.split(".")[:2] == ["tollms", "services"]]
                offenders += [f"{_rel(path)}:{node.lineno} imports {h}" for h in hits]
            else:
                mod = _resolve_from(path, CORE_ROOT, "tollms.core", node)
                if mod.split(".")[:2] == ["tollms", "services"]:
                    offenders.append(f"{_rel(path)}:{node.lineno} from {mod}")
    assert not offenders, f"core/ must not import tollms.services: {offenders}"


def _actual_router_service_imports() -> set[tuple[str, str, str]]:
    found: set[tuple[str, str, str]] = set()
    for path in sorted(API_ROOT.rglob("*router*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in _walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.split(".")[:2] == ["tollms", "services"]:
                        found.add((_rel(path), a.name, (a.asname or "").strip() or a.name.split(".")[-1]))
            else:
                mod = _resolve_from(path, API_ROOT, "tollms.api", node)
                if mod.split(".")[:2] == ["tollms", "services"]:
                    for a in node.names:
                        found.add((_rel(path), mod, a.name))
    return found


def test_routers_do_not_import_services_directly() -> None:
    """(b) shrink-only: router -> tollms.services must not grow (item 13)."""
    actual = _actual_router_service_imports()
    new = sorted(actual - EXPECTED_ROUTER_SERVICE_IMPORTS)
    assert not new, f"NEW router->services imports (FIX-ME item 13): {new}"
    # fixed = EXPECTED_ROUTER_SERVICE_IMPORTS - actual  # progress: shrink the pin


def _actual_private_api_imports() -> set[tuple[str, str, str]]:
    found: set[tuple[str, str, str]] = set()
    for path in sorted(API_ROOT.rglob("*.py")):
        importer = _dotted(path, API_ROOT, "tollms.api")
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in _walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            mod = _resolve_from(path, API_ROOT, "tollms.api", node)
            if not mod.startswith("tollms.api.") or mod == importer:
                continue
            for a in node.names:
                if a.name.startswith("_"):
                    found.add((_rel(path), mod, a.name))
    return found


def test_no_new_private_cross_module_api_imports() -> None:
    """(c) shrink-only: no NEW `from tollms.api.<other> import _*` (items 1-2)."""
    actual = _actual_private_api_imports()
    new = sorted(actual - EXPECTED_PRIVATE_API_IMPORTS)
    assert not new, f"NEW private cross-module api imports: {new}"
    # fixed = EXPECTED_PRIVATE_API_IMPORTS - actual  # progress: shrink the pin
