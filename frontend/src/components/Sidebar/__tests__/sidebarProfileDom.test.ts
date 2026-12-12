// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

// WorkspaceMenuContent pulls next/navigation + useOrgs (WorkspaceMenu.tsx:48-53);
// the profile card's own pinned surface is the identity block + collapse
// toggle, with the dropdown closed. Stub the menu body at the same
// module boundary SidebarProfile imports it from.
vi.mock("../WorkspaceMenu", async () => {
  const { createElement: h } = await import("react");
  return {
    WorkspaceMenuContent: () =>
      h("div", { "data-testid": "workspace-menu-stub" }, "workspace menu stub"),
  };
});

import { SidebarProfile } from "../SidebarProfile";
import { useAuthStore } from "@/store/auth";
import { useOrgStore } from "@/store/org";
import type { User } from "@/types";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// Radix dropdown primitives in the ui barrel need these jsdom gaps closed.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as Record<string, unknown>).ResizeObserver = ResizeObserverStub;
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}

let root: Root | null = null;

function setUser(user: User | null) {
  act(() => {
    useAuthStore.setState({ user });
  });
}

function user(overrides: Partial<User>): User {
  return {
    id: "u1",
    email: "ada@example.com",
    full_name: "Ada Lovelace",
    email_verified: true,
    platform_role: "user",
    auth_provider: "EMAIL",
    provider: "local",
    avatar_url: null,
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as User;
}

function renderProfile(props: Partial<{ navOpen: boolean; hideToggle: boolean }> = {}) {
  const callbacks = {
    onToggleNav: vi.fn<() => void>(),
    onPeekNav: vi.fn<() => void>(),
    onUnpeekNav: vi.fn<() => void>(),
  };
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(
      h(SidebarProfile, {
        navOpen: props.navOpen ?? false,
        hideToggle: props.hideToggle,
        onToggleNav: callbacks.onToggleNav,
        onPeekNav: callbacks.onPeekNav,
        onUnpeekNav: callbacks.onUnpeekNav,
      }),
    );
  });
  return { host, callbacks };
}

function unmount() {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
}

beforeEach(() => {
  useOrgStore.setState({ context: { type: "personal" } });
});

afterEach(() => {
  unmount();
  vi.unstubAllGlobals();
  useAuthStore.setState({ user: null });
  useOrgStore.setState({ context: { type: "personal" } });
});

describe("FE-16 SidebarProfile", () => {
  it("renders nothing when there is no signed-in user", () => {
    setUser(null);
    const { host } = renderProfile();
    expect(host.querySelector('[data-testid="sidebar-profile"]')).toBeNull();
  });

  it("renders display name, avatar initial, Personal workspace and the trigger aria-label", () => {
    setUser(user({}));
    const { host } = renderProfile();
    expect(host.querySelector('[data-testid="sidebar-profile"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="user-avatar"]')!.textContent).toBe("A");
    expect(host.querySelector('[data-testid="workspace-menu-trigger"]')!.textContent).toContain("Ada Lovelace");
    expect(host.querySelector('[data-testid="workspace-menu-trigger"]')!.textContent).toContain("Personal");
    expect(host.querySelector('[data-testid="workspace-menu-trigger"]')!.getAttribute("aria-label")).toBe(
      "Workspace menu, signed in as ada@example.com. Current workspace Personal",
    );
  });

  it("shows the org name in the workspace slot when an org context is active", () => {
    setUser(user({}));
    useOrgStore.setState({ context: { type: "org", orgId: "org-1", orgName: "Acme Org" } });
    const { host } = renderProfile();
    expect(host.querySelector('[data-testid="workspace-menu-trigger"]')!.getAttribute("aria-label")).toBe(
      "Workspace menu, signed in as ada@example.com. Current workspace Acme Org",
    );
  });

  it("falls back to User / user@example.com for blank name and email", () => {
    setUser(user({ full_name: "   ", email: "" }));
    const { host } = renderProfile();
    expect(host.querySelector('[data-testid="workspace-menu-trigger"]')!.textContent).toContain("User");
    expect(host.querySelector('[data-testid="user-avatar"]')!.textContent).toBe("U");
  });

  it("wires the collapse toggle: label/expanded state, click, and focus peek/unpeek", () => {
    setUser(user({}));
    const { host, callbacks } = renderProfile({ navOpen: false });
    const btn = host.querySelector<HTMLButtonElement>('[data-testid="sidebar-collapse-btn"]')!;
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(btn.getAttribute("aria-label")).toBe("Show navigation");
    expect(btn.title).toBe("Show navigation");
    expect(btn.disabled).toBe(false);
    act(() => {
      btn.click();
    });
    expect(callbacks.onToggleNav).toHaveBeenCalledTimes(1);
    act(() => {
      btn.focus();
    });
    expect(callbacks.onPeekNav).toHaveBeenCalledTimes(1);
    act(() => {
      btn.blur();
    });
    expect(callbacks.onUnpeekNav).toHaveBeenCalledTimes(1);
    unmount();
    const expanded = renderProfile({ navOpen: true });
    const btn2 = expanded.host.querySelector<HTMLButtonElement>('[data-testid="sidebar-collapse-btn"]')!;
    expect(btn2.getAttribute("aria-expanded")).toBe("true");
    expect(btn2.getAttribute("aria-label")).toBe("Hide navigation");
  });

  it("hides the toggle from interaction when hideToggle is set", () => {
    setUser(user({}));
    const { host } = renderProfile({ hideToggle: true });
    const btn = host.querySelector<HTMLButtonElement>('[data-testid="sidebar-collapse-btn"]')!;
    expect(btn.disabled).toBe(true);
    expect(btn.getAttribute("aria-hidden")).toBe("true");
    expect(btn.tabIndex).toBe(-1);
    expect(btn.className).toContain("hidden");
  });
});
