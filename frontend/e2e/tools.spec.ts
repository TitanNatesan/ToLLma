// Tools UI against mocked V2 Phase 5 contract responses (Phase 5 tables are
// not migrated in dev yet: every /api/v1/tools* + /api/v1/mcp-servers* +
// /api/v1/secrets* call is intercepted; only auth is real).
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs } from "./helpers";

const T1 = {
  id: "t-1", name: "web-fetch", kind: "http", schema: { type: "object" },
  timeout_s: 30, max_concurrency: 5, risk: "low", approval_required: false,
  has_credential: false, mcp_server_id: null, owner_org_id: null,
  created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
};
const M1 = {
  id: "m-1", name: "search-mcp", base_url: "https://mcp.example.com",
  transport: "streamable-http", has_secret: false, timeout_s: 30, owner_org_id: null,
  created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
};
const S1 = {
  id: "s-1", name: "mcp-token", kind: "mcp", current_version_no: 1,
  expires_at: null, rotated_at: null, masked_hint: "****abcd", owner_org_id: null,
  created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
};

async function mockTools(page: Page) {
  for (const pattern of ["**/api/v1/tools", "**/api/v1/tools?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { name: string };
        return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ...T1, id: "t-new", name: body.name }) });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([T1]) });
    });
  }
  await page.route("**/api/v1/tools/t-1/test-invoke", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ tool_id: "t-1", status: "awaiting_approval", output: null, approval_id: "tap-1", latency_ms: 12, error_code: null }) }),
  );
  await page.route("**/api/v1/tools/t-1/credential", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...T1, has_credential: true }) }),
  );
  await page.route("**/api/v1/tools/approvals/tap-1/approve", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ id: "run-1", status: "succeeded" }) }),
  );
  for (const pattern of ["**/api/v1/mcp-servers", "**/api/v1/mcp-servers?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { name: string };
        return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ...M1, id: "m-new", name: body.name }) });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([M1]) });
    });
  }
  await page.route("**/api/v1/mcp-servers/m-1/discover", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([{ tool_id: "t-9", name: "search", kind: "mcp" }]) }),
  );
  for (const pattern of ["**/api/v1/secrets", "**/api/v1/secrets?*"]) {
    await page.route(pattern, async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as { name: string; kind: string };
        return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ...S1, id: "s-new", name: body.name, kind: body.kind }) });
      }
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([S1]) });
    });
  }
  await page.route("**/api/v1/secrets/s-1/rotate", async (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...S1, current_version_no: 2 }) }),
  );
  for (const pattern of ["**/api/v1/secrets/s-1/access-events", "**/api/v1/secrets/s-1/access-events?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([{ id: "e-1", secret_id: "s-1", actor_user_id: "u-1", purpose: { action: "tool_resolution" }, created_at: "2026-01-02T00:00:00Z" }]) }),
    );
  }
}

test("tools page renders registry, mcp discovery, and secrets without material", async ({ page }) => {
  await apiLoginAs(page, "tools");
  await mockTools(page);

  await page.goto("/tools");
  await expect(page.getByTestId("tools-page")).toBeVisible();
  await expect(page.getByTestId("tool-row-t-1")).toContainText("web-fetch");
  await expect(page.getByTestId("mcp-row-m-1")).toContainText("search-mcp");
  await expect(page.getByTestId("secret-row-s-1")).toContainText("mcp-token");
  await expect(page.getByTestId("secret-hint-s-1")).toContainText("stored");
// Hint suffixes are never rendered as key material.
  await expect(page.getByTestId("secret-hint-s-1")).not.toContainText("****");
  // Masked display only: no secret value anywhere on the page.
  await expect(page.getByTestId("tools-page")).not.toContainText("super-secret-value");

  // Registry: test-invoke parks for approval. Phase 4/5 UX: approval is
  // decided in Agent Runs (approval-required tools are rejected 422 on
  // test-invoke when invoked from an agent); this dialog has no approve
  // button — it surfaces the parked status and closes.
  await page.getByTestId("tool-invoke-t-1").click();
  await page.getByTestId("tool-invoke-submit").click();
  await expect(page.getByTestId("tool-invoke-result")).toContainText("awaiting_approval");
  await expect(page.getByTestId("tool-invoke-approve")).toHaveCount(0);
  await page.getByTestId("tool-invoke-close").click();
  await expect(page.getByTestId("tool-invoke-dialog")).toHaveCount(0);

  // MCP discover lists tools.
  await page.getByTestId("mcp-discover-m-1").click();
  await expect(page.getByTestId("mcp-discovered")).toContainText("search");

  // Secrets: rotate bumps the version; access events show purposes, never values.
  await page.getByTestId("secret-rotate-s-1").click();
  await page.getByTestId("secret-rotate-material").fill("brand-new-value");
  await page.getByTestId("secret-rotate-submit").click();
  await expect(page.getByTestId("secret-rotate-dialog")).toHaveCount(0);
  await page.getByTestId("secret-events-s-1").click();
  await expect(page.getByTestId("access-events-list")).toContainText("tool_resolution");
  await expect(page.getByTestId("access-events-list")).not.toContainText("brand-new-value");
});

test("tools page stays usable at mobile width", async ({ page }) => {
  await apiLoginAs(page, "tools-m");
  await mockTools(page);
  await page.setViewportSize({ width: 390, height: 844 });

  await page.goto("/tools");
  await expect(page.getByTestId("tools-page")).toBeVisible();
  await expect(page.getByTestId("tool-row-t-1")).toBeVisible();
  await expect(page.getByTestId("secret-row-s-1")).toBeVisible();
});

test("tools page shows honest empty states when backend has no routes", async ({ page }) => {
  await apiLoginAs(page, "tools-404");
  for (const pattern of ["**/api/v1/tools", "**/api/v1/tools?*"]) {
    await page.route(pattern, async (route) =>
      route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ success: false, error: { code: "NOT_FOUND", message: "nope", retryable: false, timestamp: "" } }) }),
    );
  }
  await page.goto("/tools");
  await expect(page.getByTestId("tools-unavailable")).toContainText("aren't available yet");
});
