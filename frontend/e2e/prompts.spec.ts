// Prompts UI against mocked V2 Phase 3 contract responses (backend routes not
// live yet: every /api/v1/prompts* call is intercepted; only auth is real).
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs } from "./helpers";

const T1 = {
  id: "pr-1",
  name: "summarize-ticket",
  description: "Ticket summarizer",
  variable_schema: null,
  owner_org_id: null,
  is_archived: false,
  current_version_id: "pv-2",
  current_version_no: 2,
  version_count: 2,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};
const VERSIONS = [
  { id: "pv-2", template_id: "pr-1", version_no: 2, system_text: "You are concise.", user_template: "Summarize: {{ticket}}", params: null, slot: null, agent_version_id: null, sha256: "b".repeat(64), status: "published", published_at: "2026-01-02T00:00:00Z", created_at: "2026-01-02T00:00:00Z" },
  { id: "pv-1", template_id: "pr-1", version_no: 1, system_text: null, user_template: "Summarize: {{ticket}}", params: null, slot: null, agent_version_id: null, sha256: "a".repeat(64), status: "published", published_at: "2026-01-01T00:00:00Z", created_at: "2026-01-01T00:00:00Z" },
];

async function mockPrompts(page: Page) {
  // Glob `**/api/v1/prompts` skips `?limit=…`; register both spellings.
  for (const pattern of ["**/api/v1/prompts", "**/api/v1/prompts?*"]) {
    await page.route(pattern, async (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON() as { name: string };
      return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ...T1, id: "pr-new", name: body.name, current_version_no: null, version_count: 0 }) });
    }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([T1]) });
    });
  }
  await page.route("**/api/v1/prompts/pr-1", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(T1) }),
  );
  for (const pattern of ["**/api/v1/prompts/pr-1/versions", "**/api/v1/prompts/pr-1/versions?*"]) {
  await page.route(pattern, async (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON() as { user_template: string };
      return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ...VERSIONS[0], id: "pv-3", version_no: 3, user_template: body.user_template, sha256: "c".repeat(64), status: "draft", published_at: null }) });
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(VERSIONS) });
  });
  }
  await page.route("**/api/v1/prompts/pr-1/render", async (route) => {
    const body = route.request().postDataJSON() as { variables: Record<string, string> };
    const missing = body.variables?.ticket ? [] : ["ticket"];
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ system_text: "You are concise.", user_text: `Summarize: ${body.variables?.ticket ?? "{{ticket}}"}`, missing }) });
  });
  await page.route("**/api/v1/prompts/pr-1/test", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ output: "Mock summary.", tokens: { in: 10, out: 5 }, cost_usd: 0.0001, prompt_log_id: "pl-1", trace_id: "t-1" }) }),
  );
  await page.route("**/api/v1/prompts/pr-1/compare", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({
      a: { output: "Summary A.", tokens: { in: 10, out: 5 }, cost_usd: 0.0001, prompt_log_id: "pl-a", trace_id: "t-a" },
      b: { output: "Summary B, longer.", tokens: { in: 10, out: 8 }, cost_usd: 0.0002, prompt_log_id: "pl-b", trace_id: "t-b" },
    }) }),
  );
  await page.route("**/api/v1/prompts/pr-1/publish", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...T1, current_version_no: 1 }) }),
  );
}

test("prompts list renders, creates, and playground runs render/test/compare", async ({ page }) => {
  await apiLoginAs(page, "prompts");
  await mockPrompts(page);

  await page.goto("/prompts");
  await expect(page.getByTestId("prompts-page")).toBeVisible();
  await expect(page.getByTestId("prompt-row-pr-1")).toContainText("summarize-ticket");
  await expect(page.getByTestId("prompt-row-pr-1")).toContainText("v2");

  // Create flow (mocked 201).
  await page.getByTestId("prompt-new").click();
  await page.getByTestId("prompt-name").fill("new-mocked");
  await page.getByTestId("prompt-create-submit").click();
  await expect(page.getByTestId("prompt-create-dialog")).toHaveCount(0);

  // Detail: versions + playground.
  await page.getByTestId("prompt-row-pr-1").click();
  await expect(page).toHaveURL(/\/prompts\/pr-1/);
  await expect(page.getByTestId("prompt-detail-page")).toBeVisible();
  await expect(page.getByTestId("version-row-2")).toContainText("Current");
  await expect(page.getByTestId("version-publish-1")).toContainText("Rollback");

  // Playground: fill variable, render, test, compare.
  await expect(page.getByTestId("playground-var-ticket")).toBeVisible();
  await page.getByTestId("playground-var-ticket").fill("VIP outage");
  await page.getByTestId("playground-render").click();
  await expect(page.getByTestId("playground-render-result")).toContainText("Summarize: VIP outage");
  await page.getByTestId("playground-test").click();
  await expect(page.getByTestId("playground-test-result")).toContainText("Mock summary.");
  await page.getByTestId("playground-compare").click();
  await expect(page.getByTestId("playground-compare-a")).toContainText("Summary A.");
  await expect(page.getByTestId("playground-compare-b")).toContainText("Summary B, longer.");
  await expect(page.getByTestId("playground-diff")).toBeVisible();
});

test("prompts pages stay usable at mobile width", async ({ page }) => {
  await apiLoginAs(page, "prompts-m");
  await mockPrompts(page);
  await page.setViewportSize({ width: 390, height: 844 });

  await page.goto("/prompts");
  await expect(page.getByTestId("prompts-page")).toBeVisible();
  await expect(page.getByTestId("prompt-row-pr-1")).toBeVisible();

  await page.goto("/prompts/pr-1");
  await expect(page.getByTestId("prompt-detail-page")).toBeVisible();
  await expect(page.getByTestId("versions-card")).toBeVisible();
  await expect(page.getByTestId("playground")).toBeVisible();
});

test("prompts list shows honest empty state when backend has no routes", async ({ page }) => {
  await apiLoginAs(page, "prompts-404");
  for (const pattern of ["**/api/v1/prompts", "**/api/v1/prompts?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ success: false, error: { code: "NOT_FOUND", message: "nope", retryable: false, timestamp: "" } }) }),
    );
  }
  await page.goto("/prompts");
  await expect(page.getByTestId("prompts-unavailable")).toContainText("aren't available yet");
});
