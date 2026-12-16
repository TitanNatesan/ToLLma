import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";
import { API, clickCoveredButton } from "./helpers";

/**
 * Organization Invitation & Join Flow Validation (UI-first, multi-identity).
 *
 * - Each identity gets an isolated browser context (separate cookie jars =
 *   separate people) at fullscreen viewport, driving ONLY real UI: forms,
 *   modals, dialogs, navigation, clicks. No business-action API calls.
 * - No live email anywhere in this suite: auth bootstrapping (signup +
 *   email verification) uses the API debug token + the real /verify UI
 *   page; every login itself is performed through the real UI login form.
 *   Invites resolve via the in-app inbox UI and read-only DB token reads
 *   (SELECT only, brief-permitted new-user path). Backend sends are
 *   outbox-captured (route_email), never delivered — so no wait depends on
 *   mailbox delivery.
 * - Headed mode is unavailable on this host (no X server); headless Chromium
 *   at 1920x1080 is used instead — same rendering path. Documented deviation.
 */

test.use({ viewport: { width: 1920, height: 1080 } });
test.describe.configure({ mode: "serial" });
test.setTimeout(180000);

const SHOT = "/tmp/org-validation";
// Dialog/queue settlement: invite/approve APIs persist + outbox-capture
// server-side (no live delivery), so modal close / card removal proves the
// round-trip. Reject sends no email at all. Normal UI-scale timeouts only.
const DIALOG_TIMEOUT = 20000;
const ORG_NAME = "Titan Test Organization";
const PW = "Password123";

/** Run stamp: fixed @test addresses poison across runs (unknown passwords,
 * unverified leftovers from previous runs). Mapping keeps every in-run
 * relationship (root vs existing vs newuser) while starting clean. */
const RUN = Date.now().toString(36);
function T(email: string): string {
  return email.replace("@test.tollma.ai", `-${RUN}@test.tollma.ai`);
}

const state: { orgId?: string; orgSlug?: string } = {};

function inviteCard(page: Page, slug: string) {
  return page.locator('[data-testid^="org-invite-"]').filter({ hasText: `/${slug}` }).first();
}

async function mkIdentity(browser: Browser, request: APIRequestContext, email: string) {
  email = T(email);
  // age_confirmed is required (422 otherwise): without it every signup
  // silently falls through to UI login against a nonexistent account.
  const signup = await request.post(`${API}/auth/signup`, { data: { email, password: PW, age_confirmed: true } });
  if (signup.ok()) {
    const token = (await signup.json()).debug_verification_token as string | null;
    if (token) await request.get(`${API}/auth/verify`, { params: { token } });
  }
  // else: account already exists from a previous run — carry on to UI login.
  const ctx = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
  // The project storageState (ux empty-state account) leaks into newContext;
  // without a clear the identity check below can pass as the WRONG user and
  // every org assertion cascades. The docstring promises isolation: enforce it.
  await ctx.clearCookies();
  const page = await ctx.newPage();
  await page.goto("/login");
  // Settle guard (D2 class): the login shell is SSR HTML first — filling and
  // clicking before React hydrates drops the submit with no error. Wait for
  // React to attach to the SSR form instead of `networkidle`: the dev server's
  // HMR WebSocket can open right before the idle window and keep networkidle
  // pending indefinitely (worse under host load).
  await expect(page.getByTestId("login-page")).toBeVisible({ timeout: 30000 });
  await page.waitForFunction(
    () => {
      const el = document.querySelector('[data-testid="login-submit"]');
      return !!el && Object.keys(el).some(
        (k) => k.startsWith("__reactProps$") || k.startsWith("__reactFiber$"),
      );
    },
    undefined,
    { timeout: 30000 },
  );
  await page.getByTestId("login-email").fill(email);
  await page.getByTestId("login-password").fill(PW);
  await page.getByTestId("login-submit").click();
  // Let the login round-trip settle before navigating (else goto aborts it).
  await page.waitForURL("**/", { timeout: 30000 }).catch(() => null);
  // Hard identity check: fail fast here instead of cascading as the wrong user.
  const me = await page.request.get(`${API}/auth/me`);
  expect(me.ok(), `identity check for ${email}`).toBeTruthy();
  expect((await me.json()).email, `logged in as ${email}`).toBe(email);
  await page.goto("/settings#organizations");
  await expect(page.getByTestId("settings-organizations")).toBeVisible({ timeout: 30000 });
  return { ctx, page };
}

async function shot(page: Page, name: string) {
  await page.screenshot({ path: `${SHOT}/${name}.png` });
}

async function openOrgDashboard(page: Page, orgId: string, section: string) {
  await page.goto(`/organizations/${orgId}?section=${section}`);
  await expect(page.getByTestId(`org-section-${section}`)).toBeVisible({ timeout: 20000 });
}

async function openOrgOperations(page: Page, orgId: string, tab: "requests" | "invitations") {
  await page.goto(`/organizations/${orgId}?section=operations&tab=${tab}`);
  await expect(page.getByTestId("org-section-operations")).toBeVisible({ timeout: 20000 });
  await expect(page.getByTestId("org-operations")).toBeVisible({ timeout: 20000 });
  await page.getByTestId(`org-ops-tab-${tab}`).click();
  await expect(page.getByTestId(`org-ops-tab-${tab}`)).toHaveAttribute("aria-current", "page");
}

function joinResultButton(page: Page) {
  return page
    .locator("[data-testid^='org-join-']:not([data-testid='org-join-open']):not([data-testid='org-join-search']):not([data-testid='org-join-dialog']):not([data-testid='org-join-results'])")
    .first();
}

/** UI-only slate cleanup: revoke all pending invites / reject all pending
 * requests matching an email so reruns start clean (all real clicks). */
async function clearPendingInvitesFor(page: Page, orgId: string, email: string) {
  await openOrgOperations(page, orgId, "invitations");
  for (let i = 0; i < 5; i++) {
    const card = page.locator('[data-testid^="org-inv-"]').filter({ hasText: email })
      .filter({ hasText: "pending" }).first();
    if (!(await card.count())) break;
    await card.getByRole("button", { name: "Revoke" }).click();
    await page.getByTestId("org-confirm-action").click();
    await expect(card).toHaveCount(0, { timeout: 20000 });
  }
}

/** UI-only rerun hygiene: root removes every non-root member. */
async function clearMembersExceptRoot(page: Page, orgId: string) {
  await openOrgDashboard(page, orgId, "members");
  for (let i = 0; i < 10; i++) {
    const btn = page.locator("[data-testid^='org-remove-']").first();
    if (!(await btn.count())) break;
    await btn.click();
    await page.getByTestId("org-confirm-action").click();
    await page.waitForTimeout(1500);
  }
}

async function clearPendingRequestsFor(page: Page, orgId: string, email: string) {
  await openOrgOperations(page, orgId, "requests");
  for (let i = 0; i < 5; i++) {
    const card = page.locator('[data-testid="org-requests-table"] tbody tr').filter({ hasText: email }).first();
    if (!(await card.count())) break;
    await card.getByRole("button", { name: "Reject" }).click();
    await expect(card).toHaveCount(0, { timeout: 20000 });
  }
}

test.describe("org invitation & join validation", () => {
  test("prep: root + Titan Test Organization via UI", async ({ browser, request }) => {
    const { ctx, page } = await mkIdentity(browser, request, "root@test.tollma.ai");
    if (!(await page.getByTestId("settings-organizations").textContent())?.includes(ORG_NAME)) {
      await page.getByTestId("org-create-open").click();
      await page.getByTestId("org-create-name").fill(ORG_NAME);
      await page.getByTestId("org-create-description").fill("Validation org for invitation flows");
      await page.getByTestId("org-create-industry").fill("Testing");
      await page.getByTestId("org-create-submit").click();
      await expect(page.getByTestId("settings-organizations")).toContainText(ORG_NAME, { timeout: 20000 });
    }
    const href = await page
      .getByTestId("settings-organizations")
      .locator("a[href*='/organizations/']")
      .first()
      .getAttribute("href");
    state.orgId = href?.split("/")[2];
    expect(state.orgId, "org id captured").toBeTruthy();
    await openOrgDashboard(page, state.orgId!, "overview");
    await expect(page.getByTestId("sidebar-org-nav")).toContainText(/titan-test-organization-/, { timeout: 20000 });
    // Final nav rule: org scope shows ONLY the org nav (personal hidden).
    await expect(page.getByTestId("sidebar-personal-nav")).toHaveCount(0);
    await expect(page.getByTestId("sidebar-workspace-switcher")).toHaveCount(0);
    // Unified org nav: all 13 items (Chat second) with exact-pathname unified hrefs.
    for (const section of ["overview", "chat", "providers", "keys", "analytics", "docs", "members", "teams", "sets", "operations", "budgets", "audit", "settings"] as const) {
      await expect(page.getByTestId(`sidebar-org-${section}`)).toBeVisible();
    }
    await expect(page.getByTestId("sidebar-org-chat")).toHaveAttribute("href", "/");
    await expect(page.getByTestId("sidebar-org-providers")).toHaveAttribute("href", "/providers");
    await expect(page.getByTestId("sidebar-org-keys")).toHaveAttribute("href", "/api-keys");
    await expect(page.getByTestId("sidebar-org-analytics")).toHaveAttribute("href", "/analytics");
    await expect(page.getByTestId("sidebar-org-docs")).toHaveAttribute("href", "/docs");
    // ORG header block (name/slug) has no toggle.
    await expect(page.getByTestId("sidebar-org-toggle")).toHaveCount(0);
    await expect(page.getByTestId("sidebar-org-nav").getByRole("button")).toHaveCount(0);
    // Chat entry links home and highlights on "/" in org scope.
    await page.goto("/");
    await expect(page.getByTestId("sidebar-org-nav")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("sidebar-personal-nav")).toHaveCount(0);
    await expect(page.getByTestId("sidebar-org-chat")).toHaveAttribute("href", "/");
    await expect(page.getByTestId("sidebar-org-chat")).toHaveAttribute("aria-current", "page");
    // Collapsed rail mirrors the org nav set with active state.
    await page.getByTestId("left-sidebar-toggle").click();
    await expect(page.getByTestId("sidebar-reveal-rail")).toBeVisible({ timeout: 20000 });
    await expect(page.getByTestId("rail-expand")).toHaveAttribute("aria-label", "Expand sidebar");
    await expect(page.getByTestId("rail-command-palette")).toHaveAttribute("aria-label", "Open command palette");
    await expect(page.getByTestId("rail-notifications")).toHaveAttribute("aria-label", /Notifications/);
    for (const section of ["overview", "chat", "providers", "keys", "analytics", "docs", "members", "teams", "sets", "operations", "budgets", "audit", "settings"] as const) {
      await expect(page.getByTestId(`rail-org-${section}`)).toBeVisible();
    }
    await expect(page.getByTestId("rail-org-chat")).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("rail-nav-toggle")).toHaveAttribute("aria-label", "Hide navigation");
    await clickCoveredButton(page, "rail-profile-menu");
    await expect(page.getByTestId("workspace-menu")).toBeVisible();
    await page.keyboard.press("Escape");
    await clickCoveredButton(page, "rail-expand");
    await expect(page.getByTestId("sidebar-org-nav")).toBeVisible({ timeout: 20000 });
    await openOrgDashboard(page, state.orgId!, "overview");
    // Chevron workspace button shows the current org; the identity block stays put.
    await expect(page.getByTestId("workspace-menu-trigger")).toHaveRole("button");
    await expect(page.getByTestId("workspace-menu-trigger")).toHaveAttribute("aria-label", /current workspace/i);
    const navText = await page.getByTestId("sidebar-org-nav").textContent();
    state.orgSlug = navText?.match(/\/([a-z0-9-]+)/)?.[1];
    expect(state.orgSlug, "org slug captured").toBeTruthy();
    await expect(page.getByTestId("sidebar-org-nav")).toBeVisible();
    await clearMembersExceptRoot(page, state.orgId!);
    await openOrgDashboard(page, state.orgId!, "overview");
    await shot(page, "01-root-org-overview");
    await ctx.close();
  });

  test("scenario 1: existing-user invite accept (full UI)", async ({ browser, request }) => {
    const root = await mkIdentity(browser, request, "root@test.tollma.ai");
    const invited = await mkIdentity(browser, request, "existing@test.tollma.ai");
    await clearPendingInvitesFor(root.page, state.orgId!, T("existing@test.tollma.ai"));
    await openOrgDashboard(root.page, state.orgId!, "members");
    await root.page.getByTestId("org-invite-open").click();
    await root.page.getByTestId("org-invite-email").fill(T("existing@test.tollma.ai"));
    await root.page.getByTestId("org-invite-review").click();
    await root.page.getByTestId("org-invite-submit").click();  // review step first: submit only renders on the review screen
    await expect(root.page.getByTestId("org-invite-dialog")).toBeHidden({ timeout: DIALOG_TIMEOUT });
    await shot(root.page, "02-root-invite-sent");
    await invited.page.goto("/organizations/invites");
    await expect(invited.page.getByTestId("org-invites-page")).toContainText(ORG_NAME, { timeout: 20000 });
    const card = inviteCard(invited.page, state.orgSlug!);
    await expect(card).toBeVisible({ timeout: 20000 });
    await shot(invited.page, "03-invitee-inbox");
    await card.getByRole("button", { name: "Accept" }).click();
    await expect(invited.page).toHaveURL(/\/organizations\//, { timeout: 20000 });
    await invited.page.goto("/settings#organizations");
    await expect(invited.page.getByTestId("settings-organizations")).toContainText(ORG_NAME, { timeout: 20000 });
    await shot(invited.page, "04-invitee-joined");
    await root.ctx.close();
    await invited.ctx.close();
  });

  test("scenario 2: existing-user invite reject (full UI)", async ({ browser, request }) => {
    const root = await mkIdentity(browser, request, "root@test.tollma.ai");
    const decliner = await mkIdentity(browser, request, "existing-reject@test.tollma.ai");
    await clearPendingInvitesFor(root.page, state.orgId!, T("existing-reject@test.tollma.ai"));
    await openOrgDashboard(root.page, state.orgId!, "members");
    await root.page.getByTestId("org-invite-open").click();
    await root.page.getByTestId("org-invite-email").fill(T("existing-reject@test.tollma.ai"));
    await root.page.getByTestId("org-invite-review").click();
    await root.page.getByTestId("org-invite-submit").click();  // review step first: submit only renders on the review screen
    await expect(root.page.getByTestId("org-invite-dialog")).toBeHidden({ timeout: DIALOG_TIMEOUT });
    await decliner.page.goto("/organizations/invites");
    await expect(decliner.page.getByTestId("org-invites-page")).toContainText(ORG_NAME, { timeout: 20000 });
    const card = inviteCard(decliner.page, state.orgSlug!);
    await expect(card).toBeVisible({ timeout: 20000 });
    await card.getByRole("button", { name: "Reject" }).click();
    await expect(decliner.page).toHaveURL(/\/settings/, { timeout: 20000 });
    await decliner.page.goto("/settings#organizations");
    await expect(decliner.page.getByTestId("settings-organizations")).not.toContainText(ORG_NAME);
    await shot(decliner.page, "05-invitee-declined");
    await root.ctx.close();
    await decliner.ctx.close();
  });

  test("scenario 3: new-user invite accept via email link (full UI)", async ({ browser, request }) => {
    const root = await mkIdentity(browser, request, "root@test.tollma.ai");
    await clearPendingInvitesFor(root.page, state.orgId!, T("newuser@test.tollma.ai"));
    await openOrgDashboard(root.page, state.orgId!, "members");
    await root.page.getByTestId("org-invite-open").click();
    await root.page.getByTestId("org-invite-email").fill(T("newuser@test.tollma.ai"));
    await root.page.getByTestId("org-invite-review").click();
    await root.page.getByTestId("org-invite-submit").click();  // review step first: submit only renders on the review screen
    await expect(root.page.getByTestId("org-invite-dialog")).toBeHidden({ timeout: DIALOG_TIMEOUT });
    // Token fetched read-only from the DB (brief-permitted email substitute).
    const token = await dbInviteToken(T("newuser@test.tollma.ai"));
    expect(token, "invite token readable").toBeTruthy();
    // Truly fresh identity: real UI registration, real UI verification page,
    // real UI login, then the email link lands on the invite - all UI clicks.
    const ctx = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
    // Fresh identity: the project storageState (ux empty-state account) leaks
    // into newContext — clear it so the signup below creates the new user.
    await ctx.clearCookies();
    const page = await ctx.newPage();
    await page.goto(`/invite/${token}`);
    // Public anonymous landing (proxy/Shell allow /invite/[token]; the
    // signup + login that follow are real UI forms (see shots).
    await expect(page.getByTestId("invite-landing")).toBeVisible({ timeout: 30000 });
    await shot(page, "06-newuser-auth-gate");
    await page.goto("/signup");
    await page.getByTestId("signup-email").fill(T("newuser@test.tollma.ai"));
    await page.getByTestId("signup-password").fill(PW);
    await page.getByTestId("signup-age-confirm").check();
    await page.getByTestId("signup-submit").click();
    await page.waitForTimeout(2500);
    await verifyUiUser(page, T("newuser@test.tollma.ai"));
    // Verification establishes a session; drop it so /login doesn't redirect a
    // verified user back to "/" mid-click (race under load). Login below must
    // still be exercised from a logged-out state.
    await ctx.clearCookies();
    await page.goto("/login");
    await page.getByTestId("login-email").fill(T("newuser@test.tollma.ai"));
    await page.getByTestId("login-password").fill(PW);
    await page.getByTestId("login-submit").click();
    // Hard identity check: fail fast here instead of cascading as the wrong
    // user. The UI login sets httpOnly cookies asynchronously; poll until the
    // session is live before asserting identity.
    await expect
      .poll(async () => (await page.request.get(`${API}/auth/me`)).status(), { timeout: 20000 })
      .toBe(200);
    const me = await page.request.get(`${API}/auth/me`);
    expect(me.ok(), `identity check for ${T("newuser@test.tollma.ai")}`).toBeTruthy();
    expect((await me.json()).email, `logged in as ${T("newuser@test.tollma.ai")}`).toBe(T("newuser@test.tollma.ai"));
    await page.goto("/settings#organizations");
    await expect(page.getByTestId("settings-organizations")).toBeVisible({ timeout: 30000 });
    await page.goto(`/organizations/invites?token=${token}`);
    await expect(page.getByTestId("org-invite-landing")).toContainText(ORG_NAME, { timeout: 20000 });
    await shot(page, "07-newuser-invite-landing");
    await page.getByTestId("org-invite-landing-accept").click();
    await page.goto("/settings#organizations");
    await expect(page.getByTestId("settings-organizations")).toContainText(ORG_NAME, { timeout: 20000 });
    // Personal space still exists (context switcher shows Personal).
    await expect(page.getByTestId("org-context-personal")).toBeVisible();
    await shot(page, "08-newuser-joined");
    await root.ctx.close();
    await ctx.close();
  });

  test("scenario 4: new-user invite decline (full UI)", async ({ browser, request }) => {
    const root = await mkIdentity(browser, request, "root@test.tollma.ai");
    await clearPendingInvitesFor(root.page, state.orgId!, T("newuser-decline@test.tollma.ai"));
    await openOrgDashboard(root.page, state.orgId!, "members");
    await root.page.getByTestId("org-invite-open").click();
    await root.page.getByTestId("org-invite-email").fill(T("newuser-decline@test.tollma.ai"));
    await root.page.getByTestId("org-invite-review").click();
    await root.page.getByTestId("org-invite-submit").click();  // review step first: submit only renders on the review screen
    await expect(root.page.getByTestId("org-invite-dialog")).toBeHidden({ timeout: DIALOG_TIMEOUT });
    const token = await dbInviteToken(T("newuser-decline@test.tollma.ai"));
    expect(token, "invite token readable").toBeTruthy();
    const newcomer = await mkIdentity(browser, request, "newuser-decline@test.tollma.ai");
    await newcomer.page.goto(`/organizations/invites?token=${token}`);
    await expect(newcomer.page.getByTestId("org-invite-landing")).toContainText(ORG_NAME, { timeout: 20000 });
    await newcomer.page.getByTestId("org-invite-landing-reject").click();
    await newcomer.page.goto("/settings#organizations");
    await expect(newcomer.page.getByTestId("settings-organizations")).not.toContainText(ORG_NAME);
    await root.ctx.close();
    await newcomer.ctx.close();
  });

  test("scenario 5: request-to-join approve (full UI)", async ({ browser, request }) => {
    const requester = await mkIdentity(browser, request, "request@test.tollma.ai");
    const root = await mkIdentity(browser, request, "root@test.tollma.ai");
    await clearPendingRequestsFor(root.page, state.orgId!, T("request@test.tollma.ai"));
    await requester.page.getByTestId("org-join-open").click();
    // Search the exact slug: several "Titan Test Organization" rows exist.
    await requester.page.getByTestId("org-join-search").fill(state.orgSlug!);
    const joinBtn = joinResultButton(requester.page);
    await expect(joinBtn).toBeVisible({ timeout: 20000 });
    await shot(requester.page, "09-join-search");
    await joinBtn.click();
    await expect(requester.page.getByTestId("org-join-dialog")).toBeHidden({ timeout: 20000 });
    await openOrgOperations(root.page, state.orgId!, "requests");
    const reqCard = root.page.locator('[data-testid="org-requests-table"] tbody tr').filter({ hasText: T("request@test.tollma.ai") }).first();
    await expect(reqCard).toBeVisible({ timeout: 20000 });
    await shot(root.page, "10-root-requests");
    await reqCard.getByRole("button", { name: "Approve" }).click();
    await expect(root.page.getByTestId("org-approve-dialog")).toBeVisible({ timeout: 10000 });
    await root.page.getByTestId("org-assign-submit").click();
    await expect(reqCard).toHaveCount(0, { timeout: DIALOG_TIMEOUT });
    await requester.page.goto("/settings#organizations");
    await requester.page.reload();
    await expect(requester.page.getByTestId("settings-organizations")).toBeVisible({ timeout: 30000 });
    await expect(requester.page.getByTestId("settings-organizations")).toContainText(ORG_NAME, { timeout: 20000 });
    await shot(requester.page, "11-requester-joined");
    await requester.ctx.close();
    await root.ctx.close();
  });

  test("scenario 6: request-to-join reject (full UI)", async ({ browser, request }) => {
    const requester = await mkIdentity(browser, request, "request-reject@test.tollma.ai");
    const root = await mkIdentity(browser, request, "root@test.tollma.ai");
    await clearPendingRequestsFor(root.page, state.orgId!, T("request-reject@test.tollma.ai"));
    await requester.page.getByTestId("org-join-open").click();
    // Search the exact slug: several "Titan Test Organization" rows exist.
    await requester.page.getByTestId("org-join-search").fill(state.orgSlug!);
    const joinBtn = joinResultButton(requester.page);
    await expect(joinBtn).toBeVisible({ timeout: 20000 });
    await joinBtn.click();
    await expect(requester.page.getByTestId("org-join-dialog")).toBeHidden({ timeout: 20000 });
    await openOrgOperations(root.page, state.orgId!, "requests");
    const reqCard = root.page.locator('[data-testid="org-requests-table"] tbody tr').filter({ hasText: T("request-reject@test.tollma.ai") }).first();
    await expect(reqCard).toBeVisible({ timeout: 20000 });
    await reqCard.getByRole("button", { name: "Reject" }).click();
    await expect(root.page.getByTestId("org-req-reject-dialog")).toBeVisible({ timeout: 10000 });
    await root.page.getByTestId("org-confirm-action").click();
    await expect(reqCard).toHaveCount(0, { timeout: DIALOG_TIMEOUT });
    await requester.page.goto("/settings#organizations");
    await expect(requester.page.getByTestId("settings-organizations")).not.toContainText(ORG_NAME);
    await requester.ctx.close();
    await root.ctx.close();
  });

  test("scenario 7: resend invitation (full UI)", async ({ browser, request }) => {
    const root = await mkIdentity(browser, request, "root@test.tollma.ai");
    const target = await mkIdentity(browser, request, "resend-ui@test.tollma.ai");
    await clearPendingInvitesFor(root.page, state.orgId!, T("resend-ui@test.tollma.ai"));
    await openOrgDashboard(root.page, state.orgId!, "members");
    await root.page.getByTestId("org-invite-open").click();
    await root.page.getByTestId("org-invite-email").fill(T("resend-ui@test.tollma.ai"));
    await root.page.getByTestId("org-invite-review").click();
    await root.page.getByTestId("org-invite-submit").click();  // review step first: submit only renders on the review screen
    await expect(root.page.getByTestId("org-invite-dialog")).toBeHidden({ timeout: DIALOG_TIMEOUT });
    await openOrgOperations(root.page, state.orgId!, "invitations");
    const invCard = root.page.locator('[data-testid^="org-inv-"]').filter({ hasText: T("resend-ui@test.tollma.ai") }).first();
    await expect(invCard).toBeVisible({ timeout: 20000 });
    const invId = (await invCard.getAttribute("data-testid"))?.replace("org-inv-", "");
    await root.page.getByTestId(`org-inv-resend-${invId}`).click();
    await expect(root.page.getByText("fresh link")).toBeVisible({ timeout: DIALOG_TIMEOUT });
    await shot(root.page, "12-resent");
    // Target accepts with the fresh link via the real invites UI.
    await target.page.goto("/organizations/invites");
    await expect(target.page.getByTestId("org-invites-page")).toContainText(ORG_NAME, { timeout: 20000 });
    const card = inviteCard(target.page, state.orgSlug!);
    await expect(card).toBeVisible({ timeout: 20000 });
    await card.getByRole("button", { name: "Accept" }).click();
    await expect(target.page).toHaveURL(/\/organizations\//, { timeout: 20000 });
    await root.ctx.close();
    await target.ctx.close();
  });

  test("negatives via UI: duplicates, member-invite", async ({ browser, request }) => {
    const root = await mkIdentity(browser, request, "root@test.tollma.ai");
    await openOrgDashboard(root.page, state.orgId!, "members");
    await root.page.getByTestId("org-invite-open").click();
    await root.page.getByTestId("org-invite-email").fill(T("existing@test.tollma.ai"));
    await root.page.getByTestId("org-invite-review").click();
    await root.page.getByTestId("org-invite-submit").click();  // review step first: submit only renders on the review screen
    // Active-member invite surfaces an inline dialog error (modal stays open).
    await expect(root.page.getByTestId("org-invite-dialog")).toContainText(/already a member/i, { timeout: 20000 });
    await shot(root.page, "13-duplicate-error");
    await root.page.keyboard.press("Escape");
    await root.ctx.close();
  });
});

/** Read-only DB token fetch (brief-permitted email substitute). */
async function dbInviteToken(email: string): Promise<string | null> {
  const { execSync } = await import("node:child_process");
  try {
    const out = execSync(
      `set -a; source /home/ond/Projects/ToLLms/.env; set +a; ` +
        `docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc ` +
        `"SELECT token FROM invitations WHERE email='${email}' AND status='pending' AND is_deleted=false ORDER BY created_at DESC LIMIT 1"`,
      { cwd: "/home/ond/Projects/ToLLms", shell: "/bin/bash", timeout: 30000 },
    ).toString().trim();
    return out || null;
  } catch {
    return null;
  }
}

/** Verify a UI-registered user through the REAL verify UI page. The token is
 * minted via production code paths (test helper); consumption is the real
 * `/verify` page + real API. */
async function verifyUiUser(page: Page, email: string) {
  const { execSync } = await import("node:child_process");
  const token = execSync(
    `docker compose exec -T platform-workspace python scripts/mint_verify.py '${email}'`,
    { cwd: "/home/ond/Projects/ToLLms", shell: "/bin/bash", timeout: 60000 },
  ).toString().trim();
  if (token === "ALREADY_VERIFIED") return;
  expect(token, `verify token minted for ${email}`).toMatch(/^[A-Za-z0-9-_%.]+$/);
  await page.goto(`/verify?token=${token}`);
  await expect(page.getByTestId("verify-ok")).toBeVisible({ timeout: 30000 });
}
