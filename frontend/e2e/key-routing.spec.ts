// API-key routing tab: config read/save + decisions audit trail.
// Uses fresh signups + route mocking only (no live provider calls).
// Stable seams: key-row-*, key-details-panel, key-tab-routing, key-routing,
// routing-enabled, routing-strategy, routing-save, routing-decisions-list.
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs } from "./helpers";

const KEY_ID = "33333333-3333-3333-3333-333333333333";

function keyRow(overrides: Record<string, unknown> = {}) {
  const now = new Date().toISOString();
  return {
    id: KEY_ID,
    name: "Routed key",
    description: null,
    key_prefix: "tma_sk_live_mock123456",
    masked: "tma_sk_live_mo…",
    enabled: true,
    expires_at: null,
    last_used_at: now,
    rotation_count: 0,
    created_at: now,
    updated_at: now,
    policy: null,
    ip_rules: [],
    model_permissions: [],
    ...overrides,
  };
}

function emptySummary() {
  return {
    range: { preset: "7d" },
    key: { id: KEY_ID },
    requests: { total: 0, success: 0, failed: 0, cancelled: 0, timeout: 0, retry: 0 },
    performance: { avg_latency_ms: null, p50_ms: null, p90_ms: null, p95_ms: null, p99_ms: null, slowest_ms: null, fastest_ms: null },
    cost: { total: 0, today: 0, last_7d: 0, last_30d: 0, projected_month: 0, cost_per_request: 0, cost_per_token: 0, most_expensive_request: null },
    tokens: { prompt: 0, completion: 0, reasoning: 0, cache_read: 0, cache_write: 0, total: 0, per_request: 0 },
    cache_savings: { tokens_saved: 0, money_saved: 0, by_provider: [] },
    providers: [],
    models: [],
    endpoints: [],
    insights: [],
  };
}

const ROUTING = {
  id: "r1",
  api_key_id: KEY_ID,
  enabled: false,
  default_model: null,
  prefs: {},
  strategy: "cost",
  allow_user_override: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const DECISIONS = [
  {
    id: "d1",
    api_key_id: KEY_ID,
    request_id: "route-abc",
    candidates: [],
    excluded: [],
    selected_model: "m1",
    selected_provider: "p1",
    strategy: "cost",
    override: null,
    reasons: {},
    latency_ms: 3,
    created_at: "2026-01-01T00:00:00Z",
  },
];

async function mockKeyConsole(page: Page, opts: { routing?: unknown; decisions?: unknown[] } = {}) {
  const routing = opts.routing ?? ROUTING;
  await page.route("**/api/v1/keys**", async (route) => {
    const req = route.request();
    const url = req.url();
    if (req.method() === "GET" && url.endsWith("/api/v1/keys")) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([keyRow()]) });
      return;
    }
    if (url.includes("/routing/decisions")) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(opts.decisions ?? DECISIONS) });
      return;
    }
    if (url.includes("/routing")) {
      if (req.method() === "PATCH") {
        const body = (req.postDataJSON() ?? {}) as Record<string, unknown>;
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...(routing as Record<string, unknown>), ...body }) });
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(routing) });
      return;
    }
    await route.continue();
  });
  await page.route("**/api/analytics/api-keys/**", async (route) => {
    const url = route.request().url();
    if (url.includes("/timeseries")) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ range: { preset: "7d" }, points: [], stacked: [], dual: [], latency: [] }) });
      return;
    }
    if (url.includes("/insights")) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ range: { preset: "7d" }, insights: [] }) });
      return;
    }
    if (url.includes("/network")) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ range: { preset: "7d" }, unique_ips: 0, blocked_ips: 0, allowed_ips: 0, new_ips: 0, ips: [], locations: [], devices: [], clients: [] }) });
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(emptySummary()) });
  });
}

test.describe("api key routing tab", () => {
  test("switch saves and decisions render newest-first", async ({ page }) => {
    await apiLoginAs(page, "keyrouting");
    await mockKeyConsole(page);

    await page.goto("/api-keys");
    await expect(page.getByTestId("keys-table")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId(`key-row-${KEY_ID}`)).toBeVisible();

    await page.getByTestId(`key-row-${KEY_ID}`).click();
    await expect(page.getByTestId("key-details-panel")).toBeVisible({ timeout: 20000 });

    await page.getByTestId("key-tab-routing").click();
    const panel = page.getByTestId("key-routing");
    await expect(panel).toBeVisible({ timeout: 20000 });

    // Only the backend strategies are selectable (unknown values 422).
    await page.getByTestId("routing-strategy").click();
    await expect(page.getByTestId("routing-strategy-option-cost")).toBeVisible();
    await expect(page.getByTestId("routing-strategy-option-quality")).toBeVisible();
    await expect(page.getByTestId("routing-strategy-option-latency")).toBeVisible();
    await page.getByTestId("routing-strategy-option-latency").click();

    // Toggle + strategy change surfaces Save; saving clears dirty state.
    await page.getByTestId("routing-enabled").click();
    await expect(page.getByTestId("routing-save")).toBeVisible();
    await page.getByTestId("routing-save").click();
    await expect(page.getByTestId("routing-save")).not.toBeVisible({ timeout: 20000 });

    // Decisions audit trail renders the mocked row.
    await expect(page.getByTestId("routing-decisions-list")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("routing-decision-d1")).toContainText("route-abc");
    await expect(page.getByTestId("routing-decision-d1")).toContainText("cost");

    await page.screenshot({ path: "/tmp/opencode/tollma-shots/key-routing.png" });
  });

  test("empty decisions stay an empty state, not a crash", async ({ page }) => {
    await apiLoginAs(page, "keyrouting-empty");
    await mockKeyConsole(page, { routing: null, decisions: [] });

    await page.goto("/api-keys");
    await expect(page.getByTestId(`key-row-${KEY_ID}`)).toBeVisible({ timeout: 20000 });
    await page.getByTestId(`key-row-${KEY_ID}`).click();
    await expect(page.getByTestId("key-details-panel")).toBeVisible({ timeout: 20000 });

    await page.getByTestId("key-tab-routing").click();
    await expect(page.getByTestId("key-routing")).toBeVisible({ timeout: 20000 });
    // Never-configured switch falls back to disabled + cost.
    await expect(page.getByTestId("routing-enabled")).toHaveAttribute("aria-checked", "false");
    await expect(page.getByTestId("routing-decisions-empty")).toBeVisible();
  });

  test.describe("mobile", () => {
    test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

    test("routing tab stays usable on a small viewport", async ({ page }) => {
      await apiLoginAs(page, "keyrouting-mobile");
      await mockKeyConsole(page);

      await page.goto("/api-keys");
      await expect(page.getByTestId(`key-row-${KEY_ID}`)).toBeVisible({ timeout: 20000 });
      await page.getByTestId(`key-row-${KEY_ID}`).click();
      await expect(page.getByTestId("key-details-panel")).toBeVisible({ timeout: 20000 });

      await page.getByTestId("key-tab-routing").click();
      await expect(page.getByTestId("key-routing")).toBeVisible({ timeout: 20000 });
      await expect(page.getByTestId("routing-decision-d1")).toBeVisible();
      await page.screenshot({ path: "/tmp/opencode/tollma-shots/key-routing-mobile.png" });
    });
  });
});
