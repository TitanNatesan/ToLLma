// Agent H audit: public intake + public subprocessor feed need no login.
import { expect, test } from "@playwright/test";
import { API } from "../helpers";

test.use({ storageState: { cookies: [], origins: [] } });

test("unauthenticated vuln intake accepted without PII echo", async ({ request }) => {
  const tag = Date.now().toString(36);
  const r = await request.post(`${API}/api/v1/incidents/reports/vulnerability`, {
    data: {
      title: `audit probe ${tag}`,
      details: "probe details with enough length for validation",
      reporter_contact: "audit@tollma.ai",
    },
  });
  expect(r.status()).toBe(201);
  expect(Object.keys(await r.json()).sort()).toEqual(["id", "received_at", "status"]);
});

test("public subprocessor list exposes only the F10 shape", async ({ request }) => {
  const r = await request.get(`${API}/api/v1/subprocessors`);
  expect(r.status()).toBe(200);
  const items = (await r.json()) as Array<Record<string, unknown>>;
  expect(Array.isArray(items)).toBeTruthy();
  for (const item of items) {
    expect(Object.keys(item).sort()).toEqual(["location", "name", "purpose", "status"]);
  }
});

test("public legal documents readable without login", async ({ request }) => {
  const r = await request.get(`${API}/api/v1/legal/documents`);
  expect(r.status()).toBe(200);
  expect(Array.isArray(await r.json())).toBeTruthy();
});

test("anonymous /trust/security renders commitments with signin-gated registry (no refresh)", async ({
  page,
}) => {
  const seen: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("provider-polic")) seen.push(r.url());
  });
  await page.goto("/trust/security");
  await expect(page.getByTestId("trust-security-page")).toBeVisible({ timeout: 20000 });
  // Public commitments render for everyone.
  await expect(page.getByTestId("trust-security-page")).toContainText("Passwords hashed");
  // Registry card stays signin-gated: no table, no retry, no redirect to login.
  await expect(page.getByTestId("trust-policies-signin")).toBeVisible({ timeout: 20000 });
  await expect(page.getByTestId("trust-policies-table")).toHaveCount(0);
  await expect(page).toHaveURL(/\/trust\/security/);
  // Anonymous visit must not fire the authenticated registry query
  // (which would 401 → refresh → reset the auth store from a public page).
  await page.waitForTimeout(1500);
  expect(seen).toEqual([]);
});

test("anonymous /docs stays login-gated", async ({ page }) => {
  await page.goto("/docs");
  await expect(page).toHaveURL(/\/login/, { timeout: 20000 });
  await expect(page.getByTestId("login-page")).toBeVisible({ timeout: 20000 });
});
