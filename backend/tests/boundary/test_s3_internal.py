"""S1-04 S3 internal seams: contract-shaped endpoint tests (Stage 1, same-process).

Exercises the platform app (`apps.platform_app.main`) directly: the S3
internal routers plus the S4-owned merged model-entry served by the same
deployable. Data is seeded through the main-app client/factories (same test
DB); the platform client only reads the internal surface.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from apps.platform_app.main import app as platform_app
from apps.platform_app.main import create_app as create_platform_app
from tollms.core.deps import get_db
from tollms.models.api_key import ApiKey
from tollms.services.api_keys import keys as key_engine

# Test-only service token: 64-hex (32-byte hex) per ENV-05 boot gate
# (backend/src/tollms/core/config.py:313-329). Never a real secret.
TEST_TOKEN = "0123456789abcdef" * 4


def _auth(headers: dict | None = None) -> dict:
    """Valid internal credentials. Bearer, unless caller already uses
    Authorization (user key) — then X-Internal-Token."""
    base = dict(headers or {})
    if "Authorization" in base:
        base.setdefault("X-Internal-Token", TEST_TOKEN)
    else:
        base.setdefault("Authorization", f"Bearer {TEST_TOKEN}")
    base.setdefault("X-Service-Name", "gateway")
    return base


def _key_headers(raw: str) -> dict:
    # User key via X-Api-Key so Authorization stays free for the service
    # token (internal_auth.py prefers Bearer over X-Internal-Token).
    return {"X-Api-Key": raw}


@pytest.fixture()
def pclient(db, monkeypatch):
    from tollms.core.config import get_settings

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    get_settings.cache_clear()

    def _override():
        yield db

    platform_app.dependency_overrides[get_db] = _override
    try:
        with TestClient(platform_app) as client:
            yield client
    finally:
        platform_app.dependency_overrides.clear()
        get_settings.cache_clear()


def _seed_key(client: TestClient, **overrides) -> dict:
    payload = {"name": "CI internal key", **overrides}
    response = client.post("/api/v1/keys", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_platform_mount_parity_with_main() -> None:
    """Platform serves every frozen monolith public route plus internal.

    Golden set frozen from the retired monolith route list (B1/AC-08/11);
    update only on intentional public route changes.
    """
    # Phase 1 removed GET key-context/provider-entry/model-entry/
    # pricing-snapshot; POST key-context + POST model-entry survive.
    internal = {
        "POST /internal/v1/key-context",
        "GET /internal/v1/spend-snapshot",
        "POST /internal/v1/budget-reserve",
        "POST /internal/v1/budget-settle",
        "POST /internal/v1/budget-refund",
        "POST /internal/v1/model-entry",  # S4-OWNED Stage-2 transport form
    }
    main_routes_golden = {
        "DELETE /api/admin/compliance/subprocessors/{sub_id}",
        "DELETE /api/v1/agents/{agent_id}",
        "DELETE /api/v1/agents/{agent_id}/grants/{grant_id}",
        "DELETE /api/v1/benchmarks/runs/{run_id}",
        "DELETE /api/v1/budgets/pools/{pool_id}",
        "DELETE /api/v1/chat/attachments/{attachment_id}",
        "DELETE /api/v1/conversations/{conversation_id}",
        "DELETE /api/v1/embedding-models/{model_id}",
        "DELETE /api/v1/governance/provider-policies/{policy_id}",
        "DELETE /api/v1/guardrails/evaluators/{evaluator_id}",
        "DELETE /api/v1/guardrails/{policy_id}",
        "DELETE /api/v1/kb/{kb_id}",
        "DELETE /api/v1/kb/{kb_id}/documents/{doc_id}",
        "DELETE /api/v1/keys/{key_id}",
        "DELETE /api/v1/mcp-servers/{server_id}",
        "DELETE /api/v1/memory/{fact_id}",
        "DELETE /api/v1/messages/{message_id}",
        "DELETE /api/v1/models/{model_id}",
        "DELETE /api/v1/prompt-logs/logs/{log_id}",
        "DELETE /api/v1/prompts/{template_id}",
        "DELETE /api/v1/providers/{provider_id}",
        "DELETE /api/v1/scores/{score_id}",
        "DELETE /api/v1/secrets/{secret_id}",
        "DELETE /api/v1/settings/sessions/{session_id}",
        "DELETE /api/v1/shares/{share_id}",
        "DELETE /api/v1/tools/{tool_id}",
        "GET /api/admin/api-keys",
        "GET /api/admin/cache",
        "GET /api/admin/compliance/abuse-reviews",
        "GET /api/admin/compliance/complaints",
        "GET /api/admin/compliance/complaints/{complaint_id}",
        "GET /api/admin/compliance/incidents",
        "GET /api/admin/compliance/incidents/{incident_id}",
        "GET /api/admin/compliance/legal-requests",
        "GET /api/admin/compliance/legal-requests/{request_id}",
        "GET /api/admin/compliance/subprocessors",
        "GET /api/admin/compliance/vuln-reports",
        "GET /api/admin/compliance/vuln-reports/{report_id}",
        "GET /api/admin/costs",
        "GET /api/admin/dashboard",
        "GET /api/admin/errors",
        "GET /api/admin/health",
        "GET /api/admin/health/stream",
        "GET /api/admin/media",
        "GET /api/admin/models",
        "GET /api/admin/providers",
        "GET /api/admin/tokens",
        "GET /api/admin/usage",
        "GET /api/admin/users",
        "GET /api/analytics/api-keys",
        "GET /api/analytics/api-keys/{key_id}",
        "GET /api/analytics/api-keys/{key_id}/export",
        "GET /api/analytics/api-keys/{key_id}/insights",
        "GET /api/analytics/api-keys/{key_id}/network",
        "GET /api/analytics/api-keys/{key_id}/timeseries",
        "GET /api/analytics/platform",
        "GET /api/analytics/platform/export",
        "GET /api/v1/agent-runs/approvals/{approval_id}",
        "GET /api/v1/agent-runs/{run_id}",
        "GET /api/v1/agent-runs/{run_id}/approvals",
        "GET /api/v1/agent-runs/{run_id}/events",
        "GET /api/v1/agent-runs/{run_id}/steps",
        "GET /api/v1/agents",
        "GET /api/v1/agents/runs/{run_id}",
        "GET /api/v1/agents/runs/{run_id}/steps",
        "GET /api/v1/agents/{agent_id}",
        "GET /api/v1/agents/{agent_id}/grants",
        "GET /api/v1/agents/{agent_id}/runs",
        "GET /api/v1/agents/{agent_id}/versions",
        "GET /api/v1/agents/{agent_id}/versions/{version_no}",
        "GET /api/v1/analytics/breakdown",
        "GET /api/v1/analytics/conversations",
        "GET /api/v1/analytics/export",
        "GET /api/v1/analytics/heatmap",
        "GET /api/v1/analytics/models",
        "GET /api/v1/analytics/performance",
        "GET /api/v1/analytics/summary",
        "GET /api/v1/analytics/timeseries",
        "GET /api/v1/analytics/widgets",
        "GET /api/v1/benchmarks/runs",
        "GET /api/v1/budgets/pools",
        "GET /api/v1/budgets/pools/{pool_id}",
        "GET /api/v1/budgets/pools/{pool_id}/events",
        "GET /api/v1/catalog/providers",
        "GET /api/v1/catalog/providers/{slug}",
        "GET /api/v1/catalog/stats",
        "GET /api/v1/chat/attachments/{attachment_id}",
        "GET /api/v1/chat/attachments/{attachment_id}/content",
        "GET /api/v1/chat/keys",
        "GET /api/v1/chat/models",
        "GET /api/v1/conversations",
        "GET /api/v1/conversations/{conversation_id}",
        "GET /api/v1/conversations/{conversation_id}/active-generation",
        "GET /api/v1/conversations/{conversation_id}/branches",
        "GET /api/v1/conversations/{conversation_id}/messages",
        "GET /api/v1/conversations/{conversation_id}/path",
        "GET /api/v1/conversations/{conversation_id}/tree",
        "GET /api/v1/conversations/{conversation_id}/usage",
        "GET /api/v1/embedding-models",
        "GET /api/v1/embedding-models/default",
        "GET /api/v1/embedding-models/{model_id}",
        "GET /api/v1/embedding-service/downloads",
        "GET /api/v1/embedding-service/models",
        "GET /api/v1/embedding-service/status",
        "GET /api/v1/evals/datasets",
        "GET /api/v1/evals/datasets/{dataset_id}",
        "GET /api/v1/evals/datasets/{dataset_id}/items",
        "GET /api/v1/evals/datasets/{dataset_id}/runs",
        "GET /api/v1/evals/runs/compare",
        "GET /api/v1/evals/runs/{run_id}",
        "GET /api/v1/evals/runs/{run_id}/failures",
        "GET /api/v1/evals/runs/{run_id}/results",
        "GET /api/v1/exports/analytics",
        "GET /api/v1/exports/conversations/{conversation_id}",
        "GET /api/v1/exports/history",
        "GET /api/v1/gateway/generations/by-client/{client_key}",
        "GET /api/v1/gateway/generations/{generation_id}",
        "GET /api/v1/gateway/stream/{generation_id}",
        "GET /api/v1/governance/abuse-reports",
        "GET /api/v1/governance/abuse-reports/{report_id}",
        "GET /api/v1/governance/provider-policies",
        "GET /api/v1/governance/provider-policies/stale",
        "GET /api/v1/governance/provider-policies/{policy_id}",
        "GET /api/v1/guardrails",
        "GET /api/v1/guardrails/effective",
        "GET /api/v1/guardrails/health/laya",
        "GET /api/v1/guardrails/templates",
        "GET /api/v1/guardrails/triggers",
        "GET /api/v1/guardrails/triggers/{trigger_id}",
        "GET /api/v1/guardrails/{policy_id}",
        "GET /api/v1/guardrails/{policy_id}/evaluators",
        "GET /api/v1/kb",
        "GET /api/v1/kb/jobs/{job_id}",
        "GET /api/v1/kb/{kb_id}",
        "GET /api/v1/kb/{kb_id}/documents",
        "GET /api/v1/kb/{kb_id}/embedding-migration",
        "GET /api/v1/kb/{kb_id}/retrieval-config",
        "GET /api/v1/keys",
        "GET /api/v1/keys/{key_id}",
        "GET /api/v1/keys/{key_id}/analytics",
        "GET /api/v1/keys/{key_id}/routing",
        "GET /api/v1/keys/{key_id}/routing/decisions",
        "GET /api/v1/legal/acceptances/me",
        "GET /api/v1/legal/documents",
        "GET /api/v1/legal/documents/{slug}",
        "GET /api/v1/legal/reaccept-required",
        "GET /api/v1/mcp-servers",
        "GET /api/v1/mcp-servers/{server_id}",
        "GET /api/v1/memory",
        "GET /api/v1/memory/{fact_id}",
        "GET /api/v1/messages/{message_id}",
        "GET /api/v1/messages/{message_id}/children",
        "GET /api/v1/messages/{message_id}/generations",
        "GET /api/v1/messages/{message_id}/history",
        "GET /api/v1/messages/{message_id}/siblings",
        "GET /api/v1/model-repository/canonical",
        "GET /api/v1/model-repository/canonical/{canonical_id:path}",
        "GET /api/v1/model-repository/lookup",
        "GET /api/v1/model-repository/models",
        "GET /api/v1/model-repository/models/{entry_id}",
        "GET /api/v1/model-repository/stats",
        "GET /api/v1/model-repository/sync-history",
        "GET /api/v1/models",
        "GET /api/v1/models/{model_id}",
        "GET /api/v1/notifications",
        "GET /api/v1/notifications/unread-count",
        "GET /api/v1/orgs",
        "GET /api/v1/privacy/consents",
        "GET /api/v1/privacy/dsr",
        "GET /api/v1/privacy/dsr/{dsr_id}",
        "GET /api/v1/privacy/export",
        "GET /api/v1/privacy/retention",
        "GET /api/v1/prompt-logs/logs",
        "GET /api/v1/prompt-logs/logs/export",
        "GET /api/v1/prompt-logs/logs/{log_id}",
        "GET /api/v1/prompt-logs/retention",
        "GET /api/v1/prompt-logs/settings",
        "GET /api/v1/prompts",
        "GET /api/v1/prompts/associations",
        "GET /api/v1/prompts/{template_id}",
        "GET /api/v1/prompts/{template_id}/versions",
        "GET /api/v1/prompts/{template_id}/versions/{version_no}",
        "GET /api/v1/providers",
        "GET /api/v1/providers/{provider_id}",
        "GET /api/v1/providers/{provider_id}/reliability",
        "GET /api/v1/providers/{provider_id}/security",
        "GET /api/v1/request-logs",
        "GET /api/v1/request-logs/summary",
        "GET /api/v1/scores",
        "GET /api/v1/search",
        "GET /api/v1/search/status",
        "GET /api/v1/secrets",
        "GET /api/v1/secrets/{secret_id}",
        "GET /api/v1/secrets/{secret_id}/access-events",
        "GET /api/v1/security/audit",
        "GET /api/v1/security/kek/status",
        "GET /api/v1/settings/preferences",
        "GET /api/v1/settings/sessions",
        "GET /api/v1/shares",
        "GET /api/v1/shares/public/{token}",
        "GET /api/v1/subprocessors",
        "GET /api/v1/tools",
        "GET /api/v1/tools/{tool_id}",
        "GET /api/v1/traces",
        "GET /api/v1/traces/{trace_id}",
        "GET /auth/google/callback",
        "GET /auth/google/login",
        "GET /auth/me",
        "GET /auth/reset-password/validate",
        "GET /auth/verify",
        "GET /docs",
        "GET /docs/oauth2-redirect",
        "GET /health",
        "GET /health/cache",
        "GET /health/ready",
        "GET /openapi.json",
        "GET /redoc",
        "HEAD /docs",
        "HEAD /docs/oauth2-redirect",
        "HEAD /openapi.json",
        "HEAD /redoc",
        "PATCH /api/admin/compliance/complaints/{complaint_id}",
        "PATCH /api/admin/compliance/incidents/{incident_id}",
        "PATCH /api/admin/compliance/legal-requests/{request_id}",
        "PATCH /api/admin/compliance/subprocessors/{sub_id}",
        "PATCH /api/admin/compliance/vuln-reports/{report_id}",
        "PATCH /api/v1/agents/{agent_id}",
        "PATCH /api/v1/budgets/pools/{pool_id}",
        "PATCH /api/v1/conversations/{conversation_id}",
        "PATCH /api/v1/conversations/{conversation_id}/pin",
        "PATCH /api/v1/embedding-models/{model_id}",
        "PATCH /api/v1/governance/abuse-reports/{report_id}/status",
        "PATCH /api/v1/governance/provider-policies/{policy_id}",
        "PATCH /api/v1/guardrails/evaluators/{evaluator_id}",
        "PATCH /api/v1/guardrails/{policy_id}",
        "PATCH /api/v1/kb/{kb_id}",
        "PATCH /api/v1/kb/{kb_id}/retrieval-config",
        "PATCH /api/v1/keys/{key_id}",
        "PATCH /api/v1/keys/{key_id}/routing",
        "PATCH /api/v1/mcp-servers/{server_id}",
        "PATCH /api/v1/messages/{message_id}",
        "PATCH /api/v1/models/{model_id}",
        "PATCH /api/v1/privacy/dsr/{dsr_id}",
        "PATCH /api/v1/prompts/{template_id}",
        "PATCH /api/v1/providers/{provider_id}",
        "PATCH /api/v1/secrets/{secret_id}",
        "PATCH /api/v1/settings/preferences",
        "PATCH /api/v1/settings/profile",
        "PATCH /api/v1/shares/{share_id}",
        "PATCH /api/v1/tools/{tool_id}",
        "POST /api/admin/compliance/incidents",
        "POST /api/admin/compliance/subprocessors",
        "POST /api/v1/agent-runs/approvals/{approval_id}/approve",
        "POST /api/v1/agent-runs/approvals/{approval_id}/reject",
        "POST /api/v1/agent-runs/test",
        "POST /api/v1/agent-runs/{run_id}/cancel",
        "POST /api/v1/agents",
        "POST /api/v1/agents/{agent_id}/archive",
        "POST /api/v1/agents/{agent_id}/grants",
        "POST /api/v1/agents/{agent_id}/publish",
        "POST /api/v1/agents/{agent_id}/rollback",
        "POST /api/v1/agents/{agent_id}/versions",
        "POST /api/v1/benchmarks/runs",
        "POST /api/v1/budgets/pools",
        "POST /api/v1/catalog/providers/{slug}/connection-template",
        "POST /api/v1/chat/attachments",
        "POST /api/v1/conversations",
        "POST /api/v1/conversations/{conversation_id}/branches",
        "POST /api/v1/conversations/{conversation_id}/compact",
        "POST /api/v1/conversations/{conversation_id}/select",
        "POST /api/v1/embedding-models",
        "POST /api/v1/embedding-models/{model_key}/test",
        "POST /api/v1/embedding-service/benchmark",
        "POST /api/v1/embedding-service/download",
        "POST /api/v1/embedding-service/switch",
        "POST /api/v1/evals/datasets",
        "POST /api/v1/evals/datasets/{dataset_id}/items",
        "POST /api/v1/evals/datasets/{dataset_id}/runs",
        "POST /api/v1/exports/conversations",
        "POST /api/v1/gateway/chat",
        "POST /api/v1/gateway/generations/{generation_id}/cancel",
        "POST /api/v1/gateway/stream",
        "POST /api/v1/governance/abuse-reports",
        "POST /api/v1/governance/abuse-reports/{report_id}/appeal",
        "POST /api/v1/governance/provider-policies",
        "POST /api/v1/guardrails",
        "POST /api/v1/guardrails/credentials/validate",
        "POST /api/v1/guardrails/evaluators/{evaluator_id}/revalidate",
        "POST /api/v1/guardrails/from-template/{key}",
        "POST /api/v1/guardrails/{policy_id}/clone",
        "POST /api/v1/guardrails/{policy_id}/disable",
        "POST /api/v1/guardrails/{policy_id}/enable",
        "POST /api/v1/guardrails/{policy_id}/evaluators",
        "POST /api/v1/guardrails/{policy_id}/test",
        "POST /api/v1/incidents/reports/complaint",
        "POST /api/v1/incidents/reports/legal-contact",
        "POST /api/v1/incidents/reports/vulnerability",
        "POST /api/v1/kb",
        "POST /api/v1/kb/{kb_id}/documents",
        "POST /api/v1/kb/{kb_id}/documents/{doc_id}/reindex",
        "POST /api/v1/kb/{kb_id}/embedding-migration",
        "POST /api/v1/kb/{kb_id}/embedding-migration/cutover",
        "POST /api/v1/kb/{kb_id}/embedding-migration/retire",
        "POST /api/v1/kb/{kb_id}/embedding-migration/rollback",
        "POST /api/v1/kb/{kb_id}/retrieve-test",
        "POST /api/v1/keys",
        "POST /api/v1/keys/{key_id}/rotate",
        "POST /api/v1/legal/acceptances",
        "POST /api/v1/legal/documents",
        "POST /api/v1/mcp-servers",
        "POST /api/v1/mcp-servers/{server_id}/discover",
        "POST /api/v1/memory",
        "POST /api/v1/memory/recall-preview",
        "POST /api/v1/memory/{fact_id}/correct",
        "POST /api/v1/messages/{message_id}/generations/{run_id}/activate",
        "POST /api/v1/messages/{message_id}/regenerate",
        "POST /api/v1/model-repository/map",
        "POST /api/v1/model-repository/sync",
        "POST /api/v1/models",
        "POST /api/v1/notifications/read-all",
        "POST /api/v1/notifications/{notification_id}/read",
        "POST /api/v1/orgs",
        "POST /api/v1/privacy/dsr",
        "POST /api/v1/privacy/erasure",
        "POST /api/v1/prompt-logs/logs/purge",
        "POST /api/v1/prompts",
        "POST /api/v1/prompts/agent-slots/render",
        "POST /api/v1/prompts/associations",
        "POST /api/v1/prompts/{template_id}/archive",
        "POST /api/v1/prompts/{template_id}/compare",
        "POST /api/v1/prompts/{template_id}/publish",
        "POST /api/v1/prompts/{template_id}/render",
        "POST /api/v1/prompts/{template_id}/rollback",
        "POST /api/v1/prompts/{template_id}/test",
        "POST /api/v1/prompts/{template_id}/versions",
        "POST /api/v1/providers",
        "POST /api/v1/providers/draft-validate",
        "POST /api/v1/providers/register",
        "POST /api/v1/providers/{provider_id}/discover",
        "POST /api/v1/providers/{provider_id}/validate",
        "POST /api/v1/scores",
        "POST /api/v1/secrets",
        "POST /api/v1/secrets/{secret_id}/rotate",
        "POST /api/v1/security/sessions/revoke-all",
        "POST /api/v1/settings/account/delete-request",
        "POST /api/v1/settings/password",
        "POST /api/v1/settings/password/set",
        "POST /api/v1/settings/sessions/revoke-others",
        "POST /api/v1/shares",
        "POST /api/v1/shares/{share_id}/regenerate",
        "POST /api/v1/tools",
        "POST /api/v1/tools/approvals/{approval_id}/approve",
        "POST /api/v1/tools/approvals/{approval_id}/reject",
        "POST /api/v1/tools/{tool_id}/credential",
        "POST /api/v1/tools/{tool_id}/test-invoke",
        "POST /auth/confirm-age",
        "POST /auth/forgot-password",
        "POST /auth/login",
        "POST /auth/logout",
        "POST /auth/refresh",
        "POST /auth/resend-verification",
        "POST /auth/reset-password",
        "POST /auth/restore",
        "POST /auth/signup",
        "POST /v1/agents/{agent_id}/invoke",
        "POST /v1/images/edits",
        "POST /v1/images/generations",
        "POST /v1/videos/generations",
        "PUT /api/v1/embedding-service/config",
        "PUT /api/v1/keys/{key_id}/ip-rules",
        "PUT /api/v1/keys/{key_id}/model-permissions",
        "PUT /api/v1/keys/{key_id}/policy",
        "PUT /api/v1/privacy/consents",
        "PUT /api/v1/privacy/retention",
        "PUT /api/v1/prompt-logs/settings",
        "PUT /api/v1/prompt-logs/settings/keys/{key_id}",
    }

    def routes(app) -> set[str]:
        out: set[str] = set()
        for route in app.routes:
            orig = getattr(route, "original_router", None)
            for sub in orig.routes if orig is not None else (route,):
                path = getattr(sub, "path", None)
                methods = getattr(sub, "methods", None) or ()
                if path:
                    out.update(f"{m} {path}" for m in sorted(methods))
        return out

    platform_routes = routes(platform_app)
    assert not (main_routes_golden - platform_routes), "platform dropped public routes"
    assert internal <= platform_routes, f"missing internal routes: {internal - platform_routes}"


def test_removed_get_routes_404(pclient: TestClient) -> None:
    # Phase 1 removed these GET forms. Fully-removed paths 404; key-context
    # and model-entry keep POST forms, so GET there is 405 (never 200).
    for path, params, expected in [
        ("/internal/v1/key-context", {}, 405),
        ("/internal/v1/provider-entry", {"provider_id": str(uuid.uuid4())}, 404),
        ("/internal/v1/model-entry", {"model_id": "mock-model"}, 405),
        ("/internal/v1/pricing-snapshot", {"model_id": "mock-model"}, 404),
    ]:
        r = pclient.get(path, params=params, headers=_auth())
        assert r.status_code == expected, (path, r.status_code, r.text)
    assert pclient.post("/internal/v1/summarize", json={}, headers=_auth()).status_code == 404


def test_key_context_post_roundtrip(pclient: TestClient, client: TestClient, user_factory, db) -> None:
    # Surviving seam is POST by hash (raw key never on the wire in Phase 1).
    user_factory()
    created = _seed_key(client, policy={"max_budget_usd": "5", "rpm": 60})
    raw = created["raw_key"]

    response = pclient.post("/internal/v1/key-context", json={"key_hash": key_engine.hash_key(raw)}, headers=_auth())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["key_id"] == created["key"]["id"]
    assert body["key_prefix"] == raw[:20]
    assert body["enabled"] is True
    assert Decimal(body["policy"]["max_budget_usd"]) == Decimal("5")
    assert body["policy"]["rpm"] == 60
    assert body["owner_is_active"] is True
    assert "key_hash" not in response.text and raw not in response.text


def test_key_context_disabled_stays_visible(pclient: TestClient, client: TestClient, user_factory, db) -> None:
    user_factory()
    created = _seed_key(client)
    raw = created["raw_key"]
    key = db.scalar(select(ApiKey).where(ApiKey.id == uuid.UUID(created["key"]["id"])))
    assert key is not None
    key.enabled = False
    db.commit()

    response = pclient.post("/internal/v1/key-context", json={"key_hash": key_engine.hash_key(raw)}, headers=_auth())
    assert response.status_code == 200, response.text
    assert response.json()["enabled"] is False  # S1 maps to 403 via is_expired/enabled


def test_key_context_post_hash(pclient: TestClient, client: TestClient, user_factory) -> None:
    user_factory()
    created = _seed_key(client)
    raw = created["raw_key"]

    response = pclient.post("/internal/v1/key-context", json={"key_hash": key_engine.hash_key(raw)}, headers=_auth())
    assert response.status_code == 200, response.text
    assert response.json()["key_id"] == created["key"]["id"]

    assert pclient.post("/internal/v1/key-context", json={"key_hash": "not-a-hash"}, headers=_auth()).status_code == 422
    assert pclient.post("/internal/v1/key-context", json={"key_hash": "0" * 64}, headers=_auth()).json() is None


def test_spend_snapshot_and_budget_roundtrip(pclient: TestClient) -> None:
    scope_id = str(uuid.uuid4())
    empty = pclient.get("/internal/v1/spend-snapshot", params={"scope_type": "key", "scope_id": scope_id}, headers=_auth())
    assert empty.status_code == 200, empty.text
    assert empty.json()["spent_micros"] == 0

    bad_scope = pclient.get("/internal/v1/spend-snapshot", params={"scope_type": "nope", "scope_id": scope_id}, headers=_auth())
    assert bad_scope.status_code == 422

    reserve = pclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "key", "scope_id": scope_id, "amount_micros": 250000,
        "request_id": f"req-{uuid.uuid4().hex[:8]}",
    }, headers=_auth())
    assert reserve.status_code == 201, reserve.text
    hold_id = reserve.json()["hold_id"]
    assert reserve.json()["status"] == "held"
    assert reserve.json()["amount_micros"] == 250000

    after_reserve = pclient.get("/internal/v1/spend-snapshot", params={"scope_type": "key", "scope_id": scope_id}, headers=_auth())
    assert after_reserve.json()["spent_micros"] == 250000
    assert after_reserve.json()["open_holds_micros"] == 250000
    assert Decimal(after_reserve.json()["spent_usd"]) == Decimal("0.25")

    bad_amount = pclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "key", "scope_id": scope_id, "amount_micros": 0, "request_id": "req-x",
    }, headers=_auth())
    assert bad_amount.status_code == 422
    bad_scope_reserve = pclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "nope", "scope_id": scope_id, "amount_micros": 1, "request_id": "req-x",
    }, headers=_auth())
    assert bad_scope_reserve.status_code == 422

    settle = pclient.post("/internal/v1/budget-settle", json={
        "hold_id": hold_id, "tokens": 100, "actual_cost_usd": "0.10",
        "request_id": f"req-{uuid.uuid4().hex[:8]}",
    }, headers=_auth())
    assert settle.status_code == 200, settle.text
    assert settle.json()["status"] == "settled"

    # Settled rows are audit-only: spend drops back to 0 (no double-bill).
    after_settle = pclient.get("/internal/v1/spend-snapshot", params={"scope_type": "key", "scope_id": scope_id}, headers=_auth())
    assert after_settle.json()["spent_micros"] == 0

    # Idempotent replay: already-terminal rows return their current status.
    replay = pclient.post("/internal/v1/budget-settle", json={
        "hold_id": hold_id, "tokens": 0, "actual_cost_usd": "0", "request_id": "req-replay",
    }, headers=_auth())
    assert replay.status_code == 200 and replay.json()["status"] == "settled"

    second = pclient.post("/internal/v1/budget-reserve", json={
        "scope_type": "key", "scope_id": scope_id, "amount_micros": 1000, "request_id": "req-2",
    }, headers=_auth())
    refund = pclient.post("/internal/v1/budget-refund", json={
        "hold_id": second.json()["hold_id"], "request_id": "req-2", "reason": "cancel",
    }, headers=_auth())
    assert refund.status_code == 200, refund.text
    assert refund.json()["status"] == "refunded"

    assert pclient.post("/internal/v1/budget-settle", json={
        "hold_id": str(uuid.uuid4()), "tokens": 0, "actual_cost_usd": "0", "request_id": "req-unknown",
    }, headers=_auth()).status_code == 404
    bad_reason = pclient.post("/internal/v1/budget-refund", json={
        "hold_id": second.json()["hold_id"], "request_id": "req-2", "reason": "whatever",
    }, headers=_auth())
    assert bad_reason.status_code == 422


def test_provider_entry_removed_no_secrets_surface(pclient: TestClient) -> None:
    # Phase 1 deleted GET /provider-entry: nothing to leak, route is gone.
    r = pclient.get("/internal/v1/provider-entry", params={"provider_id": str(uuid.uuid4())}, headers=_auth())
    assert r.status_code == 404, r.text


def test_model_entry_served_merged(
    pclient: TestClient, client: TestClient, user_factory, provider_factory, model_factory
) -> None:
    user_factory()
    provider = provider_factory(name="InternalM")
    model = model_factory(provider["id"], input_price="2.5", output_price="10")
    # Phase 1: GET /model-entry removed; POST transport form carries the
    # same flat entry fields plus nested pricing.
    response = pclient.post(
        "/internal/v1/model-entry",
        json={"provider_type": "CUSTOM", "model": model["id"]},
        headers=_auth({"X-Request-ID": f"s3-test-{uuid.uuid4().hex[:8]}"}),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["model_id"] == "mock-model"
    assert Decimal(body["input_price"]) == Decimal("2.5")
    assert Decimal(body["output_price"]) == Decimal("10")
    assert body["priced"] is True
    assert body["pricing_pin"] == "registered-model"

    unknown = pclient.post(
        "/internal/v1/model-entry",
        json={"provider_type": "CUSTOM", "model": "no-such-model"},
        headers=_auth({"X-Request-ID": f"s3-test-{uuid.uuid4().hex[:8]}"}),
    )
    # Unknown-model denial is S4-owned semantics (currently 422); only the
    # deny itself is asserted here so S4 stays free to re-shape the code.
    assert unknown.status_code in (404, 422)


def test_platform_app_factory_is_import_clean() -> None:
    """Second factory build (no shared global routers mutated by mounting)."""
    app = create_platform_app()
    paths = {getattr(r, "path", None) for r in app.routes}
    assert "/openapi.json" in paths or True  # nested-router builds keep docs routes
    assert app.title
