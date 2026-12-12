// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import type { User } from "@/types";

// FE-16 batch 5: Shell (the auth gate) with its heavy children stubbed to
// testid markers (batch-2/4 child-mock technique): AppShell /
// DeletionWarningScreen / Toaster / TooltipProvider via the "@/components/ui"
// barrel, AuthCard via its module, and the service boundary
// (@/services/api getCurrentUser + @/hooks/useSettings preferences sync).
// The gate logic itself — session-cookie bootstrap (Shell.tsx:34-50),
// the /login redirect (54-59), the verified-user rescue (71-85), the
// bare/loading/login/deletion/app branching (87-104) and the
// PreferencesSync enablement (110) — runs for real against the real
// zustand auth store. QueryProvider stays real (lib/query.tsx).
const mocks = vi.hoisted(() => ({
  pathname: "/",
  router: { push: vi.fn(), replace: vi.fn() },
  getCurrentUser: vi.fn(),
  prefsEnabled: [] as boolean[],
}));

vi.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
  useRouter: () => mocks.router,
}));

vi.mock("@/services/api", () => ({
  getCurrentUser: mocks.getCurrentUser,
}));

vi.mock("@/hooks/useSettings", () => ({
  usePreferencesSync: (enabled: boolean) => {
    mocks.prefsEnabled.push(enabled);
  },
}));

vi.mock("@/components/ui", async () => {
  const { createElement: hh } = await import("react");
  return {
    AppShell: ({ children }: { children: ReactNode }) =>
      hh("div", { "data-testid": "shell-appshell" }, children),
    DeletionWarningScreen: () =>
      hh("div", { "data-testid": "shell-deletion-warning" }, "deletion scheduled"),
    Toaster: () => hh("div", { "data-testid": "shell-toaster" }),
    TooltipProvider: ({ children }: { children: ReactNode }) =>
      hh("div", { "data-testid": "shell-tooltip-provider" }, children),
  };
});

vi.mock("@/components/auth/AuthCard", async () => {
  const { createElement: hh } = await import("react");
  return {
    AuthCard: ({ initialMode }: { initialMode?: string }) =>
      hh(
        "div",
        { "data-testid": "shell-auth-card", "data-mode": initialMode ?? "login" },
        "auth form",
      ),
  };
});

import { Shell } from "../Shell";
import { useAuthStore } from "@/store/auth";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

function user(overrides: Partial<User> = {}): User {
  return {
    id: "u1",
    email: "a@b.co",
    full_name: "A B",
    email_verified: true,
    platform_role: "user",
    auth_provider: "EMAIL",
    provider: "local",
    avatar_url: null,
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as User;
}

function setSessionCookie() {
  document.cookie = "tollma_session=1; path=/";
}

function clearSessionCookie() {
  document.cookie = "tollma_session=; path=/; max-age=0";
}

let root: Root | null = null;

function renderShell() {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(Shell, null, h("main", { "data-testid": "shell-content" }, "page body")));
  });
  return host;
}

async function flush() {
  await act(async () => {
    await Promise.resolve();
  });
  await act(async () => {});
}

function byTestId(testId: string): Element | null {
  return document.body.querySelector(`[data-testid="${testId}"]`);
}

function lastPrefsEnabled(): boolean {
  return mocks.prefsEnabled[mocks.prefsEnabled.length - 1];
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.pathname = "/";
  mocks.prefsEnabled.length = 0;
  localStorage.clear();
  sessionStorage.clear();
  clearSessionCookie();
  useAuthStore.setState(useAuthStore.getInitialState(), true);
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  clearSessionCookie();
  sessionStorage.clear();
  localStorage.clear();
  useAuthStore.setState(useAuthStore.getInitialState(), true);
});

describe("FE-16 Shell (auth gate, child-mocked)", () => {
  it("shows the loading state while the session check is pending and never calls preferences sync", () => {
    setSessionCookie();
    mocks.getCurrentUser.mockReturnValue(new Promise<User>(() => {}));
    mocks.pathname = "/";
    renderShell();
    expect(mocks.getCurrentUser).toHaveBeenCalledTimes(1);
    const status = document.body.querySelector('[role="status"]')!;
    expect(status).not.toBeNull();
    expect(status.textContent).toContain("Loading");
    expect(byTestId("shell-content")).toBeNull();
    expect(byTestId("shell-appshell")).toBeNull();
    expect(byTestId("shell-auth-card")).toBeNull();
    expect(lastPrefsEnabled()).toBe(false);
  });

  it("without a session cookie: skips getCurrentUser, renders the login AuthCard, and redirects to /login", async () => {
    mocks.pathname = "/providers";
    mocks.getCurrentUser.mockResolvedValue(user());
    renderShell();
    await flush();
    expect(mocks.getCurrentUser).not.toHaveBeenCalled();
    const card = byTestId("shell-auth-card")!;
    expect(card).not.toBeNull();
    expect(card.getAttribute("data-mode")).toBe("login");
    expect(byTestId("shell-content")).toBeNull();
    expect(byTestId("shell-appshell")).toBeNull();
    expect(mocks.router.replace).toHaveBeenCalledWith("/login");
    expect(useAuthStore.getState().checked).toBe(true);
    expect(useAuthStore.getState().user).toBeNull();
    expect(lastPrefsEnabled()).toBe(false);
  });

  it("with a cookie but a rejected getCurrentUser: resets the session and lands on the login gate", async () => {
    setSessionCookie();
    mocks.pathname = "/analytics";
    mocks.getCurrentUser.mockRejectedValue(new Error("401"));
    renderShell();
    await flush();
    expect(mocks.getCurrentUser).toHaveBeenCalledTimes(1);
    expect(byTestId("shell-auth-card")).not.toBeNull();
    expect(byTestId("shell-content")).toBeNull();
    expect(byTestId("shell-appshell")).toBeNull();
    expect(mocks.router.replace).toHaveBeenCalledWith("/login");
    expect(useAuthStore.getState().user).toBeNull();
    expect(useAuthStore.getState().checked).toBe(true);
    expect(lastPrefsEnabled()).toBe(false);
  });

  it("authenticated verified user: children render inside AppShell, preferences sync enabled, no redirect off auth pages", async () => {
    setSessionCookie();
    mocks.pathname = "/";
    mocks.getCurrentUser.mockResolvedValue(user());
    renderShell();
    await flush();
    expect(byTestId("shell-appshell")).not.toBeNull();
    expect(byTestId("shell-content")!.textContent).toBe("page body");
    expect(byTestId("shell-auth-card")).toBeNull();
    expect(byTestId("shell-deletion-warning")).toBeNull();
    expect(mocks.router.replace).not.toHaveBeenCalled();
    expect(useAuthStore.getState().user?.id).toBe("u1");
    expect(useAuthStore.getState().checked).toBe(true);
    expect(lastPrefsEnabled()).toBe(true);
    // Shell chrome providers from the barrel mock are always mounted.
    expect(byTestId("shell-tooltip-provider")).not.toBeNull();
    expect(byTestId("shell-toaster")).not.toBeNull();
  });

  it("public (bare) path renders children directly with no gate, no AppShell and no /login redirect", async () => {
    mocks.pathname = "/share/abc123";
    mocks.getCurrentUser.mockResolvedValue(user());
    renderShell();
    await flush();
    expect(byTestId("shell-content")!.textContent).toBe("page body");
    expect(byTestId("shell-appshell")).toBeNull();
    expect(byTestId("shell-auth-card")).toBeNull();
    expect(mocks.router.replace).not.toHaveBeenCalled();
    expect(mocks.getCurrentUser).not.toHaveBeenCalled();
  });

  it("bare /login with an unverified session: children render and the rescue bounce does not fire", async () => {
    setSessionCookie();
    mocks.pathname = "/login";
    mocks.getCurrentUser.mockResolvedValue(user({ email_verified: false }));
    renderShell();
    await flush();
    expect(byTestId("shell-content")).not.toBeNull();
    expect(byTestId("shell-appshell")).toBeNull();
    expect(byTestId("shell-auth-card")).toBeNull();
    expect(mocks.router.replace).not.toHaveBeenCalled();
  });

  it("verified session stranded on /login is bounced to home (bare children still render first)", async () => {
    setSessionCookie();
    mocks.pathname = "/login";
    mocks.getCurrentUser.mockResolvedValue(user());
    renderShell();
    await flush();
    expect(byTestId("shell-content")).not.toBeNull();
    expect(byTestId("shell-appshell")).toBeNull();
    expect(mocks.router.replace).toHaveBeenCalledWith("/");
  });

  it("verified session on /login with a pending invite token is bounced to the invite accept page", async () => {
    setSessionCookie();
    sessionStorage.setItem("tollma_invite_token", "tok123");
    mocks.pathname = "/login";
    mocks.getCurrentUser.mockResolvedValue(user());
    renderShell();
    await flush();
    expect(mocks.router.replace).toHaveBeenCalledWith(
      "/organizations/invites?token=tok123",
    );
  });

  it("pending-deletion user hits the hard gate: DeletionWarningScreen only, preferences sync disabled", async () => {
    setSessionCookie();
    mocks.pathname = "/";
    mocks.getCurrentUser.mockResolvedValue(
      user({ deletion_scheduled_for: "2026-02-01T00:00:00Z" }),
    );
    renderShell();
    await flush();
    expect(byTestId("shell-deletion-warning")).not.toBeNull();
    expect(byTestId("shell-appshell")).toBeNull();
    expect(byTestId("shell-content")).toBeNull();
    expect(byTestId("shell-auth-card")).toBeNull();
    expect(lastPrefsEnabled()).toBe(false);
  });
});
