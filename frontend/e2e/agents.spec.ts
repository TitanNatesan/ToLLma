// Agents UI against mocked V2 Phase 5 contract responses (Phase 5 tables are
// not migrated in dev yet: every /api/v1/agents* + /api/v1/agent-runs* call
// is intercepted; only auth is real).
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs } from "./helpers";

const A1 = {
  id: "ag-1",
  name: "support-copilot",
  description: "Ticket helper",
  visibility: "private",
  owner_org_id: null,
  active_version_id: "av-2",
  active_version_no: 2,
  version_count: 2,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};
const VERSIONS = [
  { id: "av-2", agent_id: "ag-1", version_no: 2, instructions: "Be concise.", model_config: { mode: "explicit", model_id: "m-1" }, memory_config: {}, execution_limits: { max_iterations: 5, max_tool_calls: 5, max_cost_usd: 1, max_duration_s: 60 }, status: "published", published_at: "2026-01-02T00:00:00Z", created_at: "2026-01-02T00:00:00Z", tool_ids: ["t-1"], kb_ids: [], policy_ids: [] },
  { id: "av-1", agent_id: "ag-1", version_no: 1, instructions: "Be helpful.", model_config: { mode: "explicit", model_id: "m-1" }, memory_config: {}, execution_limits: { max_iterations: 5, max_tool_calls: 5, max_cost_usd: 1, max_duration_s: 60 }, status: "published", published_at: "2026-01-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z", tool_ids: [], kb_ids: [], policy_ids: [] },
];
const RUN = {
  id: "run-1", agent_id: "ag-1", agent_version_id: "av-2", owner_org_id: null,
  initiated_by_user_id: "u-1", api_key_id: null, conversation_id: null, trace_id: "tr-1",
  status: "awaiting_approval", idempotency_key: "k-1", total_tokens: 42, total_cost_usd: 0.001,
  latency_ms: 120, started_at: "2026-01-03T00:00:00Z", finished_at: null, error_code: null,
  cancelled_by: null, replayed: false,
};
const STEPS = [
  { id: "st-1", run_id: "run-1", seq: 1, kind: "tool", status: "awaiting_approval", trace_id: "tr-1", latency_ms: 50, tokens: null, cost_usd: null, error_code: null },
];
const APPROVAL = { id: "ap-1", run_id: "run-1", step_id: "st-1", status: "pending", requested_by: "u-1", decided_by: null, expires_at: null };

async function mockAgents(page: Page) {
  let approved = false;
  for (const pattern of ["**/api/v1/agents", "**/api/v1/agents?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { name: string };
        return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ...A1, id: "ag-new", name: body.name, active_version_no: null, version_count: 0 }) });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([A1]) });
    });
  }
  await page.route("**/api/v1/agents/ag-1", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(A1) }),
  );
  for (const pattern of ["**/api/v1/agents/ag-1/versions", "**/api/v1/agents/ag-1/versions?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { instructions: string };
        return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ...VERSIONS[0], id: "av-3", version_no: 3, instructions: body.instructions, status: "draft", published_at: null }) });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(VERSIONS) });
    });
  }
  for (const suffix of ["publish", "rollback"]) {
    await page.route(`**/api/v1/agents/ag-1/${suffix}`, async (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(A1) }),
    );
  }
  await page.route("**/api/v1/agents/ag-1/archive", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(VERSIONS[1]) }),
  );
  await page.route("**/api/v1/agents/ag-1/grants", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([]) }),
  );
  for (const pattern of ["**/api/v1/agents/ag-1/runs", "**/api/v1/agents/ag-1/runs?*"]) {
    await page.route(pattern, async (route) => {
      const url = new URL(route.request().url());
      const status = url.searchParams.get("status");
      const items =
        !status || status === "all"
          ? [{ ...RUN, status: approved ? "running" : RUN.status }]
          : status === "awaiting_approval" && !approved
            ? [{ ...RUN }]
            : [];
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(items) });
    });
  }
  await page.route("**/api/v1/agent-runs/test", async (route) =>
    route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ ...RUN, id: "run-2", status: "succeeded", total_tokens: 10 }) }),
  );
  await page.route("**/api/v1/agent-runs/run-1", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(RUN) }),
  );
  await page.route("**/api/v1/agent-runs/run-2", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...RUN, id: "run-2", status: "succeeded" }) }),
  );
  await page.route("**/api/v1/agent-runs/run-1/steps", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(STEPS) }),
  );
  await page.route("**/api/v1/agent-runs/run-2/steps", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([]) }),
  );
  await page.route("**/api/v1/agent-runs/run-1/approvals", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(approved ? [] : [APPROVAL]) }),
  );
  await page.route("**/api/v1/agent-runs/run-2/approvals", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([]) }),
  );
  await page.route("**/api/v1/agent-runs/approvals/ap-1/approve", async (route) => {
    approved = true;
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...RUN, status: "running" }) });
  });
  await page.route("**/api/v1/agent-runs/run-1/events", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: 'event: step.finished\ndata: {"seq": 1, "kind": "tool", "status": "awaiting_approval"}\n\n',
    }),
  );
}

test("agents list renders, creates, and detail shows versions + bindings", async ({ page }) => {
  await apiLoginAs(page, "agents");
  await mockAgents(page);

  await page.goto("/agents");
  await expect(page.getByTestId("agents-page")).toBeVisible();
  await expect(page.getByTestId("agent-row-ag-1")).toContainText("support-copilot");
  await expect(page.getByTestId("agent-row-ag-1")).toContainText("v2");

  await page.getByTestId("agent-new").click();
  await page.getByTestId("agent-name").fill("new-mocked");
  await page.getByTestId("agent-create-submit").click();
  await expect(page.getByTestId("agent-create-dialog")).toHaveCount(0);

  await page.getByTestId("agent-row-ag-1").click();
  await expect(page).toHaveURL(/\/agents\/ag-1/);
  await expect(page.getByTestId("agent-detail-page")).toBeVisible();
  await expect(page.getByTestId("version-row-2")).toContainText("published");
  await expect(page.getByTestId("bindings-note")).toContainText("Same-scope rule");
  await expect(page.getByTestId("test-invoke")).toBeVisible();
  await expect(page.getByTestId("run-inspector")).toBeVisible();
  await expect(page.getByTestId("approvals-inbox")).toBeVisible();
  await expect(page.getByTestId("grants-card")).toBeVisible();
});

test("test invoke runs and the approvals inbox approves with a reason", async ({ page }) => {
  await apiLoginAs(page, "agents-invoke");
  await mockAgents(page);

  await page.goto("/agents/ag-1");
  await expect(page.getByTestId("agent-detail-page")).toBeVisible();

  await page.getByTestId("test-invoke-input").fill("Summarize this ticket");
  await page.getByTestId("test-invoke-submit").click();
  await expect(page.getByTestId("test-invoke-result")).toContainText("succeeded");

  await expect(page.getByTestId("run-row-run-1")).toBeVisible();
  await expect(page.getByTestId("step-row-1")).toContainText("tool");
  await expect(page.getByTestId("approval-ap-1")).toBeVisible();
  await page.getByTestId("approval-reason-ap-1").fill("looks safe");
  await page.getByTestId("approval-approve-ap-1").click();
  await expect(page.getByTestId("approval-ap-1")).toHaveCount(0);
  await expect(page.getByTestId("approval-decided-ap-1")).toContainText("looks safe");
});

test("agents pages stay usable at mobile width", async ({ page }) => {
  await apiLoginAs(page, "agents-m");
  await mockAgents(page);
  await page.setViewportSize({ width: 390, height: 844 });

  await page.goto("/agents");
  await expect(page.getByTestId("agents-page")).toBeVisible();
  await expect(page.getByTestId("agent-row-ag-1")).toBeVisible();

  await page.goto("/agents/ag-1");
  await expect(page.getByTestId("agent-detail-page")).toBeVisible();
  await expect(page.getByTestId("versions-card")).toBeVisible();
  await expect(page.getByTestId("run-inspector")).toBeVisible();
});

test("agents list shows honest empty state when backend has no routes", async ({ page }) => {
  await apiLoginAs(page, "agents-404");
  for (const pattern of ["**/api/v1/agents", "**/api/v1/agents?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ success: false, error: { code: "NOT_FOUND", message: "nope", retryable: false, timestamp: "" } }) }),
    );
  }
  await page.goto("/agents");
  await expect(page.getByTestId("agents-unavailable")).toContainText("aren't available yet");
});
