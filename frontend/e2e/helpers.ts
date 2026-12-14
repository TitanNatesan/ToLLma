// Convention: `testId` prop on shared components, `data-testid` on DOM nodes (matches PageContainer/AuthShell passthrough).
import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const API = "http://localhost:8000";
// B2 gateway (Wave 2 moved routes: chat/keys, chat/models, gateway/chat).
export const GATEWAY = "http://localhost:8103";
// Backend runs in a container; the mock LLM runs on the host.
export const MOCK_URL = "http://host.docker.internal:4899";

/**
 * Mock the session bootstrap for fully-hermetic specs.
 *
 * The Shell gates on a presence cookie (`tollma_session`, set by real auth)
 * then loads `/auth/me` from the browser. Browser-side API calls are
 * origin-bound (backend CORS), so specs running against a dev server on a
 * non-allowlisted port mock `/auth/me` instead. Pair with `apiLoginAs`
 * (which plants the real cookies); feature APIs stay page.route-mocked.
 * In CI (same-origin :3000) the mock simply wins deterministically.
 */
export async function mockAuthUser(page: Page): Promise<void> {
  await page.route("**/auth/me", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        id: "11111111-1111-1111-1111-111111111111",
        email: "mocked@tollma.ai",
        full_name: null,
        username: null,
        email_verified: true,
        platform_role: "user",
        auth_provider: "EMAIL",
        provider: "local",
        pending_email: null,
        avatar_url: null,
        created_at: "2026-01-01T00:00:00Z",
      }),
    }),
  );
}

/** Sign up + verify a fresh user in the page's context (cookies persist for UI + page.request). */
export async function apiLoginAs(page: Page, tag: string): Promise<{ email: string }> {
  const email = `pw-${tag}-${Date.now()}@tollma.ai`;
  const signup = await page.request.post(`${API}/auth/signup`, { data: { email, password: "Password123", age_confirmed: true } });
  if (!signup.ok()) throw new Error(`e2e signup failed: ${await signup.text()}`);
  const token = (await signup.json()).debug_verification_token as string | null;
  if (token) await page.request.get(`${API}/auth/verify`, { params: { token } });
  return { email };
}

/** Sign up in a bare request context (for API-only specs). Cookies persist in the fixture. */
export async function apiSignupRequest(request: APIRequestContext, tag: string): Promise<{ email: string }> {
  const email = `pw-${tag}-${Date.now()}@tollma.ai`;
  const signup = await request.post(`${API}/auth/signup`, { data: { email, password: "Password123", age_confirmed: true } });
  if (!signup.ok()) throw new Error(`e2e signup failed: ${await signup.text()}`);
  // Verified-only endpoints (e.g. model-repository sync) 403 for unverified
  // signups; mirror apiLoginAs and consume the non-prod debug token.
  const token = (await signup.json()).debug_verification_token as string | null;
  if (token) await request.get(`${API}/auth/verify`, { params: { token } });
  return { email };
}

export async function apiCreateProvider(
  request: APIRequestContext,
  name: string,
  baseUrl: string = MOCK_URL,
): Promise<{ id: string }> {
  const res = await request.post(`${API}/api/v1/providers`, {
    data: { name, provider_type: "CUSTOM", credentials: { base_url: baseUrl } },
  });
  if (!res.ok()) throw new Error(`create provider failed: ${await res.text()}`);
  return res.json();
}

export async function apiCreateModel(
  request: APIRequestContext,
  providerId: string,
  name: string,
  inputPrice = "2",
  outputPrice = "8",
  extra: Record<string, unknown> = {},
): Promise<{ id: string }> {
  const res = await request.post(`${API}/api/v1/models`, {
    data: {
      provider_id: providerId,
      model_id: `mock-${name}`,
      name,
      endpoint_type: "chat_completions",
      input_price: inputPrice,
      output_price: outputPrice,
      ...extra,
    },
  });
  if (!res.ok()) throw new Error(`create model failed: ${await res.text()}`);
  return res.json();
}

/**
 * Selects provider then model using the new dropdown-based chat composer.
 * The new UI has testids: provider-selector (button) → provider-option-{id}
 * and model-selector (button) → model-option-{id}
 */
export async function selectProviderModel(page: Page, _providerId: string, modelId: string): Promise<void> {
  // Click unified model dropdown trigger
  await expect(page.getByTestId("model-selector")).toBeEnabled();
  await page.getByTestId("model-selector").click();
  await page.getByTestId(`model-option-${modelId}`).click();
}

/**
 * Selects a value in the shared custom popover dropdown (no native <select>).
 * The trigger keeps its data-testid; options render as `{testId}-option-{value}`.
 * Clicking an option selects it and closes the popover.
 */
export async function selectDropdown(page: Page, testId: string, value: string): Promise<void> {
  await page.getByTestId(testId).click();
  await page.getByTestId(`${testId}-option-${value}`).click();
}

/**
 * Activates a control the Next dev overlay (<nextjs-portal>) may cover.
 * The dev indicator sits bottom-left over rail controls and wins Playwright's
 * hit-target check, so pointer clicks time out even though the control is
 * visible, enabled and stable. Buttons activate identically via keyboard, and
 * focus + Enter is a real user interaction the overlay cannot block.
 * Readiness is still asserted first (visible + enabled), so the bar doesn't move.
 */
export async function clickCoveredButton(page: Page, testId: string): Promise<void> {
  const el = page.getByTestId(testId);
  await expect(el).toBeVisible({ timeout: 20000 });
  await expect(el).toBeEnabled();
  await el.focus();
  await page.keyboard.press("Enter");
}

export async function sendMessage(page: Page, text: string): Promise<void> {
  await page.getByTestId("chat-input").fill(text);
  await expect(page.getByTestId("send-button")).toBeEnabled();
  await page.getByTestId("send-button").click();
}

/**
 * Full 4-step wizard registration against the mock LLM (CUSTOM, base_url only).
 * Step 2 ("Credentials & Validation") validates inline, then a single Next
 * reaches step 3 ("Models"). Pass onlyModelIds to register a subset
 * (deselects everything else first).
 */
export async function wizardRegister(
  page: Page,
  opts: { name: string; type?: string; baseUrl?: string; onlyModelIds?: string[] },
): Promise<void> {
  await page.goto("/providers");
  // D2: settle before touching storage. Reloading mid-hydration drops the
  // session client-side and the reloaded page falls back to the login form
  // (deterministic in probes: bare goto -> immediate reload == /login, even
  // with no clear at all). Only reload once bootstrap has finished.
  await expect(page.getByTestId("add-provider")).toBeVisible({ timeout: 20000 });
  // A full clear would also wipe `tollma_access_token` (src/store/auth.ts),
  // logging the user out the same way. Preserve the token; every other key
  // is still cleared as before (wizard drafts reset, the point of this).
  await page.evaluate(() => {
    const token = localStorage.getItem("tollma_access_token");
    localStorage.clear();
    if (token !== null) localStorage.setItem("tollma_access_token", token);
  });
  await page.reload();
  // Re-bootstrap before the caller clicks: same race, same guard.
  await expect(page.getByTestId("add-provider")).toBeVisible({ timeout: 20000 });
  await page.getByTestId("add-provider").click();
  await page.getByTestId("provider-name").fill(opts.name);
  if (opts.type) await page.getByTestId(`provider-platform-${opts.type}`).click();
  await page.getByTestId("wiz-next").click();
  if (opts.baseUrl) await page.getByTestId("cred-base_url").fill(opts.baseUrl);
  await page.getByTestId("wiz-validate").click();
  await expect(page.getByTestId("wiz-validation-result")).toContainText("Validation successful", {
    timeout: 20000,
  });
  await page.getByTestId("wiz-next").click();
  await expect(page.getByTestId("wizard-step-4")).toBeVisible({ timeout: 20000 });
  if (opts.onlyModelIds) {
    await page.getByTestId("wiz-deselect-filtered").click();
    for (const id of opts.onlyModelIds) await page.getByTestId(`wiz-select-${id}`).check();
  }
  await page.getByTestId("wiz-next").click();
  await expect(page.getByTestId("wizard-step-5")).toBeVisible();
  await page.getByTestId("wiz-register").click();
  await expect(page.getByTestId("provider-detail")).toContainText(opts.name, { timeout: 15000 });
}
