// UNMOCKED live pass: real backend, zero page.route interception.
// Admin test is env-gated (LIVE_EMB_EMAIL): skips in CI without it.
// Desired end-state: live bge-small status renders, mock banner absent.
import { expect, test } from "@playwright/test";
import { API } from "./helpers";

const ADMIN_EMAIL = process.env.LIVE_EMB_EMAIL ?? "";
const ADMIN_PASS = process.env.LIVE_EMB_PASS ?? "Password123";

test("admin sees live bge-small status, no mock fallback", async ({ page }) => {
  test.skip(!ADMIN_EMAIL, "needs LIVE_EMB_EMAIL provisioned admin");
  const login = await page.request.post(`${API}/auth/login`, {
    data: { email: ADMIN_EMAIL, password: ADMIN_PASS },
  });
  expect(login.ok(), await login.text()).toBeTruthy();
  const statusP = page.waitForResponse(
    (r) => r.url().includes("/api/v1/embedding-service/status") &&
      r.request().method() === "GET",
    { timeout: 20_000 },
  );
  await page.goto("/settings#embeddings");
  const statusRes = await statusP;
  expect(statusRes.status()).toBe(200);
  const body = await statusRes.json();
  console.log(`LIVE status keys: ${Object.keys(body).join(",")}`);
  console.log(`LIVE embd: ${JSON.stringify(body.embd ?? body.service ?? null)?.slice(0, 200)}`);
  const section = page.getByTestId("emb-section");
  await expect(section).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("emb-mock-banner")).toHaveCount(0);
  await expect(page.getByTestId("emb-active-model"))
    .toContainText("BAAI/bge-small-en-v1.5", { timeout: 10_000 });
});

test("non-admin gets no section via the real 403 path", async ({ page }) => {
  const email = `pw-live-embuser-${Date.now()}@tollma.ai`;
  const signup = await page.request.post(`${API}/auth/signup`, {
    data: { email, password: "Password123", age_confirmed: true },
  });
  expect(signup.ok()).toBeTruthy();
  const tok = (await signup.json()).debug_verification_token as string | null;
  if (tok) await page.request.get(`${API}/auth/verify`, { params: { token: tok } });
  const probeP = page
    .waitForResponse((r) => r.url().includes("/api/v1/embedding-service/status"), { timeout: 20_000 })
    .catch(() => null);
  await page.goto("/settings#embeddings");
  await expect(page.getByTestId("settings-page")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("emb-section")).toHaveCount(0);
  const probe = await probeP;
  if (probe) expect(probe.status(), "unmocked status probe").toBe(403);
});
