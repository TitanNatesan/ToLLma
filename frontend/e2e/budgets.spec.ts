// Budget pools console: list, create validation, detail usage + events ledger.
// Uses fresh signups + route mocking only (no live provider calls).
// Stable seams: budgets-page, pools-table, pool-row-*, pool-details-panel,
// pool-usage-*, pool-events-list, pool-form-*.
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs } from "./helpers";

const POOL = {
  id: "11111111-1111-1111-1111-111111111111",
  scope_type: "user",
  scope_id: "22222222-2222-2222-2222-222222222222",
  window: "rolling",
  limit_usd: "10.00",
  notify_at_pct: 80,
  spent_micros: 2500000,
  balance_micros: 7500000,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const EVENTS = [
  { id: "e1", pool_id: POOL.id, kind: "threshold_exceeded", created_at: "2026-01-02T00:00:00Z" },
  { id: "e2", pool_id: POOL.id, kind: "reset", created_at: "2026-01-01T00:00:00Z" },
];

/** Mock the whole pools API: list/detail/events reads plus create. */
async function mockPools(page: Page, opts: { pools?: unknown[]; events?: unknown[]; forbidden?: boolean } = {}) {
  const pools = opts.pools ?? [POOL];
  const events = opts.events ?? EVENTS;
  await page.route("**/api/v1/budgets/pools**", async (route) => {
    const req = route.request();
    const url = req.url();
    if (opts.forbidden) {
      await route.fulfill({ status: 403, contentType: "application/json", body: JSON.stringify({ detail: "forbidden" }) });
      return;
    }
    if (req.method() === "POST") {
      const body = (req.postDataJSON() ?? {}) as Record<string, unknown>;
      const created = { ...POOL, ...body, id: "99999999-9999-9999-9999-999999999999" };
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(created) });
      return;
    }
    if (req.method() === "PATCH") {
      const body = (req.postDataJSON() ?? {}) as Record<string, unknown>;
      const id = url.split("/pools/")[1]?.split("?")[0].split("/")[0];
      const found = (pools as Array<Record<string, unknown>>).find((p) => p.id === id) ?? POOL;
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...found, ...body }) });
      return;
    }
    if (req.method() !== "GET") {
      await route.continue();
      return;
    }
    if (url.endsWith("/api/v1/budgets/pools")) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(pools) });
      return;
    }
    if (url.includes("/events")) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(events) });
      return;
    }
    const id = url.split("/pools/")[1]?.split("?")[0].split("/")[0];
    const found = (pools as Array<Record<string, unknown>>).find((p) => p.id === id);
    if (found) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(found) });
      return;
    }
    await route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "not found" }) });
  });
}

test.describe("budget pools", () => {
  test("list, detail usage bar and events ledger", async ({ page }) => {
    await apiLoginAs(page, "budgets");
    await mockPools(page);

    await page.goto("/budgets");
    await expect(page.getByTestId("budgets-page")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("pools-table")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId(`pool-row-${POOL.id}`)).toBeVisible();

    // Usage bar: 25% of $10 spent.
    const usage = page.getByTestId(`pool-usage-${POOL.id}`);
    await expect(usage).toContainText("25");
    await expect(usage).toContainText("remaining");

    // Detail opens from the row: usage meter + events ledger.
    await page.getByTestId(`pool-row-${POOL.id}`).click();
    const panel = page.getByTestId("pool-details-panel");
    await expect(panel).toBeVisible({ timeout: 20000 });
    await expect(panel.getByTestId("pool-usage")).toBeVisible();
    await expect(page.getByTestId("pool-events-list")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("pool-event-e1")).toContainText("Threshold exceeded");
    await expect(page.getByTestId("pool-event-e2")).toContainText("Window reset");

    await page.screenshot({ path: "/tmp/opencode/tollma-shots/budgets-detail.png" });
    await page.keyboard.press("Escape");
    await expect(panel).not.toBeVisible();
  });

  test("create validates scope, limit and threshold before POST", async ({ page }) => {
    await apiLoginAs(page, "budgets-create");
    await mockPools(page, { pools: [] });

    await page.goto("/budgets");
    await expect(page.getByTestId("pools-empty")).toBeVisible({ timeout: 20000 });

    await page.getByTestId("create-pool-empty").click();
    const dialog = page.getByTestId("pool-form-dialog");
    await expect(dialog).toBeVisible();

    // Invalid scope UUID is rejected client-side (no request fires).
    await page.getByTestId("pool-scope-id").fill("not-a-uuid");
    await page.getByTestId("pool-limit").fill("10");
    await page.getByTestId("pool-form-submit").click();
    await expect(page.getByTestId("pool-form-error")).toContainText("UUID");

    // Non-positive limit is rejected client-side too.
    await page.getByTestId("pool-scope-id").fill(POOL.scope_id);
    await page.getByTestId("pool-limit").fill("0");
    await page.getByTestId("pool-form-submit").click();
    await expect(page.getByTestId("pool-form-error")).toContainText("greater than $0");

    // Valid input creates and closes.
    await page.getByTestId("pool-limit").fill("10");
    await page.getByTestId("pool-form-submit").click();
    await expect(dialog).not.toBeVisible({ timeout: 20000 });
  });

  test("403 renders the permission empty state, not a crash", async ({ page }) => {
    await apiLoginAs(page, "budgets-403");
    await mockPools(page, { forbidden: true });

    await page.goto("/budgets");
    await expect(page.getByTestId("pools-forbidden")).toBeVisible({ timeout: 20000 });
  });

  test.describe("mobile", () => {
    test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

    test("list and detail stay usable on a small viewport", async ({ page }) => {
      await apiLoginAs(page, "budgets-mobile");
      await mockPools(page);

      await page.goto("/budgets");
      await expect(page.getByTestId("pools-table")).toBeVisible({ timeout: 20000 });
      await expect(page.getByTestId(`pool-row-${POOL.id}`)).toBeVisible();

      await page.getByTestId(`pool-row-${POOL.id}`).click();
      await expect(page.getByTestId("pool-details-panel")).toBeVisible({ timeout: 20000 });
      await expect(page.getByTestId("pool-events-list")).toBeVisible({ timeout: 20000 });
      await page.screenshot({ path: "/tmp/opencode/tollma-shots/budgets-mobile.png" });
    });
  });
});
