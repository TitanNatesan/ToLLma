// Organization budget pools: card numbers, summary details, cap validation + edit, permission empty state.
// The personal pools console was removed (frontend/src/app/budgets/** deleted):
// /budgets now renders the app not-found page, and the personal sidebar/palette
// carry no Budgets entry. Org coverage lives here and must not shrink.
// Stable seams: org-budget, org-budget-cap/allocated/unallocated,
// org-budget-summary(-panel), org-budget-edit/dialog/cap-input/cap-error/submit,
// org-budget-forbidden/empty, org-budget-sidebar, org-section-budgets.
import { expect, test, type Page } from "@playwright/test";
import { API, apiLoginAs } from "./helpers";

const BUDGET = {
  max_spend: "500",
  max_budget_usd: "500",
  cap: null,
  allocated: "125.5",
  unallocated: "374.5",
};

/** Mock the org budget read + cap update. PATCH statefully updates the card. */
async function mockOrgBudget(
  page: Page,
  orgId: string,
  opts: { budget?: Record<string, unknown>; forbidden?: boolean } = {},
) {
  let current: Record<string, unknown> = { ...BUDGET, ...(opts.budget ?? {}) };
  let patchHits = 0;
  await page.route(`**/api/v1/orgs/${orgId}/budget`, async (route) => {
    const req = route.request();
    if (opts.forbidden) {
      await route.fulfill({ status: 403, contentType: "application/json", body: JSON.stringify({ detail: "forbidden" }) });
      return;
    }
    if (req.method() === "PATCH") {
      patchHits += 1;
      const body = (req.postDataJSON() ?? {}) as Record<string, unknown>;
      current = { ...current, ...body };
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(current) });
      return;
    }
    if (req.method() !== "GET") {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(current) });
  });
  return { patchCount: () => patchHits };
}

async function createOrg(request: Page["request"], tag: string): Promise<{ id: string }> {
  const res = await request.post(`${API}/api/v1/orgs`, { data: { name: `Budget Org ${tag} ${Date.now()}` } });
  expect(res.ok(), await res.text()).toBeTruthy();
  return res.json();
}

test.describe("organization budget pools", () => {
  test("personal /budgets route is gone: not-found, no pools console", async ({ page }) => {
    await apiLoginAs(page, "budgets-gone");
    const resp = await page.goto("/budgets");
    console.log(`goto /budgets -> status=${resp?.status()} url=${page.url()}`);
    await expect(page.getByTestId("budgets-page")).toHaveCount(0);
    await expect(page.getByText("Page not found")).toBeVisible({ timeout: 20000 });
  });

  test("card numbers, sidebar summary and details panel", async ({ page }) => {
    await apiLoginAs(page, "budgets");
    const org = await createOrg(page.request, "card");
    await mockOrgBudget(page, org.id);

    await page.goto(`/organizations/${org.id}?section=budgets`);
    await expect(page.getByTestId("org-section-budgets")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("org-budget")).toBeVisible({ timeout: 20000 });

    // Card: cap / allocated / unallocated from the same pool numbers.
    await expect(page.getByTestId("org-budget-cap")).toContainText("$500");
    await expect(page.getByTestId("org-budget-allocated")).toContainText("$125.5");
    await expect(page.getByTestId("org-budget-unallocated")).toContainText("$374.5");
    // Sidebar carries the same read-only summary.
    await expect(page.getByTestId("org-budget-sidebar")).toBeVisible();
    await expect(page.getByTestId("org-budget-sidebar")).toContainText("$500");

    // Details opens the summary panel with the same numbers.
    await page.getByTestId("org-budget-summary").click();
    const panel = page.getByTestId("org-budget-summary-panel");
    await expect(panel).toBeVisible({ timeout: 20000 });
    await expect(panel).toContainText("Cap");
    await expect(panel).toContainText("$500");
    await expect(panel).toContainText("Allocated");

    await page.screenshot({ path: "/tmp/opencode/tollma-shots/budgets-detail.png" });
    await page.keyboard.press("Escape");
    await expect(panel).not.toBeVisible();
  });

  test("cap edit validates negative input before PATCH, valid input saves", async ({ page }) => {
    await apiLoginAs(page, "budgets-cap");
    const org = await createOrg(page.request, "cap");
    const mock = await mockOrgBudget(page, org.id);

    await page.goto(`/organizations/${org.id}?section=budgets`);
    await expect(page.getByTestId("org-budget")).toBeVisible({ timeout: 20000 });

    await page.getByTestId("org-budget-edit").click();
    const dialog = page.getByTestId("org-budget-dialog");
    await expect(dialog).toBeVisible();

    // Negative cap is rejected client-side (no request fires).
    await page.getByTestId("org-budget-cap-input").fill("-5");
    await expect(page.getByTestId("org-budget-cap-error")).toBeVisible();
    await page.getByTestId("org-budget-submit").click();
    // Save rejects the same way (live validator + save error share the copy).
    await expect(dialog.getByText("Enter a non-negative number").first()).toBeVisible();
    expect(mock.patchCount()).toBe(0);

    // Valid input saves and closes.
    await page.getByTestId("org-budget-cap-input").fill("750");
    await page.getByTestId("org-budget-submit").click();
    await expect(dialog).not.toBeVisible({ timeout: 20000 });
    expect(mock.patchCount()).toBe(1);
    await expect(page.getByTestId("org-budget-cap")).toContainText("$750");
  });

  test("403 renders the permission empty state, not a crash", async ({ page }) => {
    await apiLoginAs(page, "budgets-403");
    const org = await createOrg(page.request, "denied");
    await mockOrgBudget(page, org.id, { forbidden: true });

    await page.goto(`/organizations/${org.id}?section=budgets`);
    await expect(page.getByTestId("org-budget-forbidden")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("org-budget-forbidden")).toContainText("Budgets.Read");
  });

  test.describe("mobile", () => {
    test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

    test("card and cap edit stay usable on a small viewport", async ({ page }) => {
      await apiLoginAs(page, "budgets-mobile");
      const org = await createOrg(page.request, "mobile");
      const mock = await mockOrgBudget(page, org.id);

      await page.goto(`/organizations/${org.id}?section=budgets`);
      await expect(page.getByTestId("org-budget")).toBeVisible({ timeout: 20000 });
      await expect(page.getByTestId("org-budget-cap")).toContainText("$500");

      await page.getByTestId("org-budget-edit").click();
      await expect(page.getByTestId("org-budget-dialog")).toBeVisible({ timeout: 20000 });
      await page.getByTestId("org-budget-cap-input").fill("750");
      await page.getByTestId("org-budget-submit").click();
      await expect(page.getByTestId("org-budget-dialog")).not.toBeVisible({ timeout: 20000 });
      expect(mock.patchCount()).toBe(1);
      await expect(page.getByTestId("org-budget-cap")).toContainText("$750");
      await page.screenshot({ path: "/tmp/opencode/tollma-shots/budgets-mobile.png" });
    });
  });
});
