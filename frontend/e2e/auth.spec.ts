// Auth: signup -> verify -> login -> me -> logout, isolation, proxy gating.
import { expect, test } from "@playwright/test";
import { API, apiCreateModel, apiCreateProvider, apiLoginAs } from "./helpers";

// These tests manage their own sessions; start cookie-free.
test.use({ storageState: { cookies: [], origins: [] } });

test("proxy gates unauthenticated users to login", async ({ page }) => {
  await page.goto("/providers");
  await expect(page).toHaveURL(/\/login/);
  await expect(page.getByTestId("login-page")).toBeVisible();
});

test("signup, verify, login, me, logout", async ({ page }) => {
  const email = `pw-auth-${Date.now()}@tollma.ai`;
  await page.goto("/signup");
  await page.getByTestId("signup-email").fill(email);
  await page.getByTestId("signup-password").fill("Password123");
  await page.getByTestId("signup-age-confirm").check();
  await page.getByTestId("signup-submit").click();
  // Backend branches on SMTP delivery: SMTP-down reports
  // verification_sent=false and the app auto-logs-in to "/"; SMTP-up
  // reports verification_sent=true and the app shows the verification-sent
  // UI and lands on "/login" (AuthCard gate). Accept either; the dedicated
  // SMTP-up test below pins the mocked branch contract.
  await expect(page).toHaveURL(/\/(\?.*)?$|\/login(\?.*)?$/, { timeout: 15000 });
  if (new URL(page.url()).pathname === "/login") {
    await expect(page.getByTestId("login-page")).toBeVisible();
    await expect(page.getByText("Verification email sent")).toBeVisible();
    // Signup still planted the session cookies, so the app is authenticated
    // behind the gate; continue the session assertions from "/".
    await page.goto("/");
  }

  // Session bootstrapped: avatar shows the account.
  await expect(page.getByTestId("user-avatar")).toBeVisible({ timeout: 15000 });

  // Verify via API (debug token, non-prod) then confirm through the UI page.
  const signup = await page.request.post(`${API}/auth/signup`, {
    data: { email: `pw-verify-${Date.now()}@tollma.ai`, password: "Password123", age_confirmed: true },
  });
  const token = (await signup.json()).debug_verification_token as string;
  await page.goto(`/verify?token=${encodeURIComponent(token)}`);
  await expect(page.getByTestId("verify-ok")).toBeVisible({ timeout: 15000 });

  // Logout returns to login and kills the session (log out is a nav row now).
  await page.goto("/");
  const logoutBtn = page.getByTestId("logout-btn");
  await expect(logoutBtn).toBeVisible();
  await expect(logoutBtn).toContainText("Log out");
  await expect(page.getByTestId("sidebar-footer").getByTestId("logout-btn")).toHaveCount(0);
  await logoutBtn.click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto("/providers");
  await expect(page).toHaveURL(/\/login/);
});

test("signup with SMTP up shows verification-sent UI and lands on login", async ({ page }) => {
  // D3: the live-backend test above covers the SMTP-down path
  // (verification_sent=false → auto-login to "/"). SMTP availability is
  // environment-dependent and cannot be toggled per-test against the real
  // backend, so this test mocks a verification_sent=true signup response to
  // deterministically cover the SMTP-up branch (AuthCard gate:
  // verification_sent !== false → toast + router.push("/login")).
  // Two explicit tests beat one env-conditional test: each path asserts its
  // own contract and neither can silently mask the other.
  await page.route("**/auth/signup", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        user: {
          id: "22222222-2222-2222-2222-222222222222",
          email: "pw-smtp-up@tollma.ai",
          email_verified: false,
        },
        access_token: "mock-smtp-up-token",
        verification_sent: true,
        debug_verification_token: null,
      }),
    }),
  );
  await page.goto("/signup");
  await page.getByTestId("signup-email").fill("pw-smtp-up@tollma.ai");
  await page.getByTestId("signup-password").fill("Password123");
  await page.getByTestId("signup-age-confirm").check();
  await page.getByTestId("signup-submit").click();
  // SMTP-up contract: verification-sent UI, NOT an auto-login to "/".
  await expect(page).toHaveURL(/\/login/, { timeout: 15000 });
  await expect(page.getByTestId("login-page")).toBeVisible({ timeout: 15000 });
  await expect(page.getByText("Verification email sent")).toBeVisible({ timeout: 15000 });
});

test("login rejects bad credentials", async ({ page }) => {
  await page.goto("/login");
  // Restyle: labels are htmlFor-linked to their inputs.
  await expect(page.locator('label[for="login-email"]')).toBeVisible();
  await expect(page.locator('label[for="login-password"]')).toBeVisible();
  await expect(page.getByTestId("login-email")).toHaveAttribute("id", "login-email");
  await expect(page.getByTestId("login-password")).toHaveAttribute("id", "login-password");
  // Restyle: show/hide toggle exposes an accessible name.
  await expect(page.locator("#login-password ~ button")).toHaveAttribute(
    "aria-label",
    /show password|hide password/i,
  );
  // Restyle: trust row under the form.
  await expect(page.getByTestId("login-page")).toContainText("Encrypted credentials");
  await expect(page.getByTestId("login-page")).toContainText("SSO via Google");
  await page.getByTestId("login-email").fill("nobody@tollma.ai");
  await page.getByTestId("login-password").fill("wrongpass1");
  await page.getByTestId("login-submit").click();
  await expect(page.getByTestId("login-error")).toBeVisible();
  // Restyle: errors surface via role=alert.
  await expect(page.getByTestId("login-error")).toHaveAttribute("role", "alert");
  await expect(page.getByTestId("login-page").getByRole("alert")).toBeVisible();
});

test("signup restyle: labels, toggle, strength meter, trust row", async ({ page }) => {
  await page.goto("/signup");
  await expect(page.getByTestId("signup-page")).toBeVisible();
  // Labels are htmlFor-linked to their inputs.
  await expect(page.locator('label[for="signup-name"]')).toBeVisible();
  await expect(page.locator('label[for="signup-email"]')).toBeVisible();
  await expect(page.locator('label[for="signup-password"]')).toBeVisible();
  await expect(page.getByTestId("signup-password")).toHaveAttribute("id", "signup-password");
  await expect(page.getByTestId("signup-password")).toHaveAttribute(
    "aria-describedby",
    "signup-strength",
  );
  // Show/hide toggle exposes an accessible name.
  await expect(page.locator("#signup-password ~ button")).toHaveAttribute(
    "aria-label",
    /show password|hide password/i,
  );
  // Strength meter is hidden until typing, then appears with a rating label.
  await expect(page.locator("#signup-strength")).toHaveCount(0);
  await page.getByTestId("signup-password").fill("Password123");
  await expect(page.locator("#signup-strength")).toBeVisible();
  await expect(page.locator("#signup-strength")).toContainText(/weak|okay|strong|very strong/i);
  // Trust row under the form.
  await expect(page.getByTestId("signup-page")).toContainText("Encrypted credentials");
  await expect(page.getByTestId("signup-page")).toContainText("SSO via Google");
  // NOTE: the caps-lock warning ("Caps lock is on") is driven by
  // getModifierState("CapsLock") on keyup — OS-level state that is flaky
  // under headless Chromium, so it is intentionally not asserted here.
  // NOTE: the post-signup toast now reads "Verification email sent — check
  // your inbox to continue." but it only fires when SMTP delivers
  // (verification_sent=true); the suite's SMTP-down path auto-logs-in
  // instead, so the toast is not asserted.
});

test("users only see their own providers", async ({ page }) => {
  await apiLoginAs(page, "isoA");
  const name = `pw-iso-${Date.now()}`;
  const { id } = await apiCreateProvider(page.request, name);
  await apiCreateModel(page.request, id, "m1");
  await page.goto("/providers");
  await expect(page.locator("section[aria-label='Provider list']").getByText(name)).toBeVisible({
    timeout: 15000,
  });

  // Second user in a fresh context sees nothing.
  const ctx2 = await page.context().browser()?.newContext();
  if (!ctx2) throw new Error("no browser");
  const p2 = await ctx2.newPage();
  const email2 = `pw-iso-b-${Date.now()}@tollma.ai`;
  await p2.request.post(`${API}/auth/signup`, { data: { email: email2, password: "Password123", age_confirmed: true } });
  await p2.goto("/providers");
  await expect(p2.locator("section[aria-label='Provider list']").getByText(name)).toHaveCount(0);
  await ctx2.close();
});
