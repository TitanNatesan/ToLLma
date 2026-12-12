// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { SidebarSettings } from "../SidebarSettings";
import { useAuthStore } from "@/store/auth";
import type { User } from "@/types";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function renderSettings(activeId: string) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(SidebarSettings, { activeId: activeId as never }));
  });
  return host;
}

function setUser(user: User | null) {
  // Seed the real zustand store directly; the component only reads platform_role.
  act(() => {
    useAuthStore.setState({ user });
  });
}

const ADMIN_USER = {
  id: "u-admin",
  email: "admin@example.com",
  full_name: "Admin",
  email_verified: true,
  platform_role: "platform_admin",
  auth_provider: "EMAIL",
  provider: "local",
  avatar_url: null,
  created_at: "2026-01-01T00:00:00Z",
} as User;

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  useAuthStore.setState({ user: null });
  window.history.pushState(null, "", "/");
});

describe("FE-16 SidebarSettings", () => {
  it("renders section links with hashes and marks only the active one", () => {
    const scope = renderSettings("chat");
    const nav = scope.querySelector('[data-testid="sidebar-settings-sections"]')!;
    expect(nav).not.toBeNull();
    expect(scope.querySelector('[data-testid="sidebar-settings-profile"]')!.getAttribute("href")).toBe("/settings#profile");
    expect(scope.querySelector('[data-testid="sidebar-settings-danger-zone"]')!.textContent).toContain("Danger zone");
    const active = scope.querySelector('[data-testid="sidebar-settings-chat"]')!;
    expect(active.getAttribute("aria-current")).toBe("page");
    expect(scope.querySelector('[data-testid="sidebar-settings-profile"]')!.getAttribute("aria-current")).toBeNull();
  });

  it("hides the Embeddings shortcut for non-admin users and shows it for platform admins", () => {
    const scope = renderSettings("profile");
    expect(scope.querySelector('[data-testid="sidebar-settings-embeddings"]')).toBeNull();
    setUser(ADMIN_USER);
    expect(scope.querySelector('[data-testid="sidebar-settings-embeddings"]')).not.toBeNull();
    expect(scope.querySelector('[data-testid="sidebar-settings-embeddings"]')!.textContent).toContain("Embeddings");
  });

  it("drives the URL hash on section click", () => {
    const scope = renderSettings("profile");
    const link = scope.querySelector<HTMLAnchorElement>('[data-testid="sidebar-settings-sessions"]')!;
    act(() => {
      link.click();
    });
    expect(window.location.hash).toBe("#sessions");
  });
});
