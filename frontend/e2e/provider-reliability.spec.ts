// Provider reliability readout: breaker state + health with refresh.
// Uses fresh signups + route mocking only (no live provider calls).
// Stable seams: provider-detail, provider-reliability, reliability-breaker,
// reliability-failures, reliability-health, reliability-checked, reliability-refresh.
import { expect, test, type Page } from "@playwright/test";
import { apiLoginAs } from "./helpers";

const PROVIDER = {
  id: "44444444-4444-4444-4444-444444444444",
  name: "Mock Provider",
  provider_type: "CUSTOM",
  credentials_masked: { base_url: "http://mock" },
  metadata: {},
  is_active: true,
  validation_status: "valid",
  validation_message: "ok",
  last_validated_at: "2026-01-01T00:00:00Z",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const RELIABILITY = {
  provider_id: PROVIDER.id,
  breaker: { state: "closed", failures: 0, open: false, threshold: 5, open_ttl_seconds: 30 },
  validation_status: "valid",
  validation_message: "ok",
  last_validated_at: "2026-01-01T00:00:00Z",
  timeout_seconds: 120,
};

/** Mock the provider list, reliability snapshot and the (empty) model list. */
async function mockProviderConsole(page: Page, opts: { reliability?: unknown } = {}) {
  let reliabilityCalls = 0;
  await page.route("**/api/v1/providers**", async (route) => {
    const req = route.request();
    const url = req.url();
    if (url.includes("/reliability")) {
      reliabilityCalls += 1;
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(opts.reliability ?? RELIABILITY) });
      return;
    }
    if (req.method() === "GET" && url.endsWith("/api/v1/providers")) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([PROVIDER]) });
      return;
    }
    await route.continue();
  });
  await page.route("**/api/v1/models**", async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([]) });
  });
  return { reliabilityCalls: () => reliabilityCalls };
}

test.describe("provider reliability", () => {
  test("breaker state, health and refresh render in the detail", async ({ page }) => {
    await apiLoginAs(page, "provrel");
    const calls = await mockProviderConsole(page);

    await page.goto("/providers");
    const detail = page.getByTestId("provider-detail");
    await expect(detail).toBeVisible({ timeout: 20000 });
    await expect(detail).toContainText("Mock Provider");

    const card = page.getByTestId("provider-reliability");
    await expect(card).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("reliability-breaker")).toContainText("closed");
    await expect(page.getByTestId("reliability-failures")).toContainText("0/5");
    await expect(page.getByTestId("reliability-health")).toContainText("valid");
    await expect(page.getByTestId("reliability-checked")).not.toBeEmpty();

    // Refresh re-reads the snapshot (never probes the provider).
    const before = calls.reliabilityCalls();
    await page.getByTestId("reliability-refresh").click();
    await expect.poll(() => calls.reliabilityCalls(), { timeout: 20000 }).toBeGreaterThan(before);

    await page.screenshot({ path: "/tmp/opencode/tollma-shots/provider-reliability.png" });
  });

  test("open breaker renders the failure state distinctly", async ({ page }) => {
    await apiLoginAs(page, "provrel-open");
    await mockProviderConsole(page, {
      reliability: {
        ...RELIABILITY,
        breaker: { state: "open", failures: 5, open: true, threshold: 5, open_ttl_seconds: 30 },
        validation_status: "invalid",
      },
    });

    await page.goto("/providers");
    await expect(page.getByTestId("provider-reliability")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("reliability-breaker")).toContainText("open");
    await expect(page.getByTestId("reliability-failures")).toContainText("5/5");
    await expect(page.getByTestId("reliability-health")).toContainText("invalid");
  });

  test.describe("mobile", () => {
    test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

    test("reliability card stays usable on a small viewport", async ({ page }) => {
      await apiLoginAs(page, "provrel-mobile");
      await mockProviderConsole(page);

      await page.goto("/providers");
      await expect(page.getByTestId("provider-reliability")).toBeVisible({ timeout: 20000 });
      await expect(page.getByTestId("reliability-breaker")).toBeVisible();
      await page.screenshot({ path: "/tmp/opencode/tollma-shots/provider-reliability-mobile.png" });
    });
  });
});
