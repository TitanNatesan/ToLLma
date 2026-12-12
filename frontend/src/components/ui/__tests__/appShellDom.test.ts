// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// FE-16 batch-2 deferred AppShell (BLOCKED-DEFER there: QueryClient +
// useOrgs/ScopeSync + Sidebar + CommandPalette + shortcuts + matchMedia).
// Isolation boundary here is the heavy child components (Sidebar,
// SidebarReveal, CommandPalette, ShortcutsOverlay, banners) stubbed to
// testid markers that echo the props AppShell wires into them, plus the
// hook layer (useOrgs data, useGlobalShortcuts callback capture). The
// shell's own wiring (children slot, shortcut/palette open state,
// backdrop/reveal conditional, mobile close, ScopeSync reconcile against
// the real org store) is the real AppShell code under test.
const mocks = vi.hoisted(() => ({
  orgData: undefined as { id: string }[] | undefined,
  shortcuts: null as { openShortcuts: () => void; openCommandPalette: () => void } | null,
}));

vi.mock("@/components/Sidebar/Sidebar", async () => {
  const { createElement: h } = await import("react");
  return {
    Sidebar: ({ onOpenCommandPalette }: { onOpenCommandPalette?: () => void }) =>
      h(
        "div",
        { "data-testid": "appshell-sidebar" },
        h(
          "button",
          { type: "button", "data-testid": "appshell-sidebar-palette", onClick: onOpenCommandPalette },
          "open palette",
        ),
      ),
  };
});

vi.mock("@/components/Sidebar/SidebarReveal", async () => {
  const { createElement: h } = await import("react");
  return {
    SidebarReveal: ({ onOpenCommandPalette }: { onOpenCommandPalette?: () => void }) =>
      h(
        "div",
        { "data-testid": "appshell-sidebar-reveal" },
        h(
          "button",
          { type: "button", "data-testid": "appshell-reveal-palette", onClick: onOpenCommandPalette },
          "open palette",
        ),
      ),
  };
});

// Mirrors the real useCommandPalette state hook (CommandPalette.tsx:465-470):
// AppShell owns open/setOpen; only the palette panel itself is stubbed.
vi.mock("../CommandPalette", async () => {
  const { createElement: h, useState } = await import("react");
  return {
    CommandPalette: ({ open, onClose }: { open: boolean; onClose: () => void }) =>
      h(
        "div",
        { "data-testid": "appshell-command-palette", "data-open": String(open) },
        open
          ? h(
              "button",
              { type: "button", "data-testid": "appshell-palette-close", onClick: onClose },
              "close palette",
            )
          : null,
      ),
    useCommandPalette: () => {
      const [open, setOpen] = useState(false);
      return { open, setOpen };
    },
  };
});

vi.mock("../ShortcutsOverlay", async () => {
  const { createElement: h } = await import("react");
  return {
    ShortcutsOverlay: ({ open, onClose }: { open: boolean; onClose: () => void }) =>
      h(
        "div",
        { "data-testid": "appshell-shortcuts-overlay", "data-open": String(open) },
        open
          ? h(
              "button",
              { type: "button", "data-testid": "appshell-shortcuts-close", onClick: onClose },
              "close shortcuts",
            )
          : null,
      ),
  };
});

vi.mock("../OfflineBanner", async () => {
  const { createElement: h } = await import("react");
  return { OfflineBanner: () => h("div", { "data-testid": "appshell-offline-banner" }) };
});

vi.mock("../VerificationBanner", async () => {
  const { createElement: h } = await import("react");
  return { VerificationBanner: () => h("div", { "data-testid": "appshell-verification-banner" }) };
});

// ScopeSync (AppShell.tsx:22-43) only reads orgs.data[].id, so the stub
// hook mirrors exactly that slice of the useOrgs result.
vi.mock("@/hooks/useOrgs", () => ({
  useOrgs: () => ({ data: mocks.orgData }),
}));

// Capture the callbacks AppShell registers (AppShell.tsx:77) so tests can
// drive the real openShortcuts/openCommandPalette closures AppShell passes.
vi.mock("@/hooks/useShortcuts", () => ({
  useGlobalShortcuts: (actions: {
    openShortcuts: () => void;
    openCommandPalette: () => void;
  }) => {
    mocks.shortcuts = actions;
  },
}));

import { AppShell } from "../AppShell";
import { useChatStore } from "@/store/chat";
import { useOrgStore } from "@/store/org";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// jsdom has no matchMedia; AppShell probes "(max-width: 767px)" on mount
// and on sidebar-open (AppShell.tsx:53,63). Stub mirrors the real
// sidebarWindowing.test.ts:24 shape, answering per the mobile flag.
function stubMatchMedia(mobile: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: mobile && query.includes("max-width: 767px"),
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  }));
}

let root: Root | null = null;

function renderShell() {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  act(() => {
    root!.render(
      h(
        QueryClientProvider,
        { client: qc },
        h(AppShell, null, h("main", { "data-testid": "appshell-content" }, "page body")),
      ),
    );
  });
  return host;
}

function unmount() {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
}

beforeEach(() => {
  stubMatchMedia(false);
  mocks.orgData = [{ id: "org-1" }, { id: "org-2" }];
  mocks.shortcuts = null;
  localStorage.clear();
  useChatStore.setState(useChatStore.getInitialState(), true);
  useOrgStore.setState({ context: { type: "personal" } });
});

afterEach(() => {
  unmount();
  vi.unstubAllGlobals();
  useChatStore.setState(useChatStore.getInitialState(), true);
  useOrgStore.setState({ context: { type: "personal" } });
  localStorage.clear();
});

describe("FE-16 AppShell (child-mocked)", () => {
  it("renders children plus every shell slot with overlays closed, and the reveal rail while collapsed", () => {
    useChatStore.setState({ leftSidebarOpen: false });
    const scope = renderShell();
    expect(scope.querySelector('[data-testid="appshell-content"]')!.textContent).toBe("page body");
    expect(scope.querySelector('[data-testid="appshell-sidebar"]')).not.toBeNull();
    expect(scope.querySelector('[data-testid="appshell-sidebar-reveal"]')).not.toBeNull();
    expect(scope.querySelector('[data-testid="appshell-offline-banner"]')).not.toBeNull();
    expect(scope.querySelector('[data-testid="appshell-verification-banner"]')).not.toBeNull();
    expect(scope.querySelector('[data-testid="appshell-command-palette"]')!.getAttribute("data-open")).toBe("false");
    expect(scope.querySelector('[data-testid="appshell-shortcuts-overlay"]')!.getAttribute("data-open")).toBe("false");
    expect(scope.querySelector('[data-testid="sidebar-backdrop"]')).toBeNull();
  });

  it("opens the command palette from the sidebar and reveal buttons and closes it via onClose", () => {
    useChatStore.setState({ leftSidebarOpen: false });
    const scope = renderShell();
    const paletteOpen = () =>
      scope.querySelector('[data-testid="appshell-command-palette"]')!.getAttribute("data-open");
    expect(paletteOpen()).toBe("false");
    act(() => {
      scope.querySelector<HTMLButtonElement>('[data-testid="appshell-sidebar-palette"]')!.click();
    });
    expect(paletteOpen()).toBe("true");
    act(() => {
      scope.querySelector<HTMLButtonElement>('[data-testid="appshell-palette-close"]')!.click();
    });
    expect(paletteOpen()).toBe("false");
    // Collapsed-rail entry point is wired the same way (AppShell.tsx:89).
    act(() => {
      scope.querySelector<HTMLButtonElement>('[data-testid="appshell-reveal-palette"]')!.click();
    });
    expect(paletteOpen()).toBe("true");
  });

  it("drives the shortcuts overlay and palette toggle through the registered global-shortcut callbacks", () => {
    useChatStore.setState({ leftSidebarOpen: false });
    const scope = renderShell();
    expect(mocks.shortcuts).not.toBeNull();
    const overlayOpen = () =>
      scope.querySelector('[data-testid="appshell-shortcuts-overlay"]')!.getAttribute("data-open");
    const paletteOpen = () =>
      scope.querySelector('[data-testid="appshell-command-palette"]')!.getAttribute("data-open");
    act(() => {
      mocks.shortcuts!.openShortcuts();
    });
    expect(overlayOpen()).toBe("true");
    // openShortcuts is set-true, not a toggle (AppShell.tsx:56).
    act(() => {
      mocks.shortcuts!.openShortcuts();
    });
    expect(overlayOpen()).toBe("true");
    act(() => {
      scope.querySelector<HTMLButtonElement>('[data-testid="appshell-shortcuts-close"]')!.click();
    });
    expect(overlayOpen()).toBe("false");
    // openCommandPalette toggles (AppShell.tsx:57).
    act(() => {
      mocks.shortcuts!.openCommandPalette();
    });
    expect(paletteOpen()).toBe("true");
    act(() => {
      mocks.shortcuts!.openCommandPalette();
    });
    expect(paletteOpen()).toBe("false");
  });

  it("hides the reveal rail and shows a backdrop while the sidebar is open; backdrop click closes it", () => {
    useChatStore.setState({ leftSidebarOpen: true });
    const scope = renderShell();
    expect(scope.querySelector('[data-testid="appshell-sidebar-reveal"]')).toBeNull();
    const backdrop = scope.querySelector('[data-testid="sidebar-backdrop"]')!;
    expect(backdrop).not.toBeNull();
    act(() => {
      (backdrop as HTMLElement).click();
    });
    expect(useChatStore.getState().leftSidebarOpen).toBe(false);
    expect(scope.querySelector('[data-testid="sidebar-backdrop"]')).toBeNull();
    expect(scope.querySelector('[data-testid="appshell-sidebar-reveal"]')).not.toBeNull();
  });

  it("closes the sidebar on mount when the viewport is mobile", () => {
    stubMatchMedia(true);
    useChatStore.setState({ leftSidebarOpen: true });
    renderShell();
    expect(useChatStore.getState().leftSidebarOpen).toBe(false);
  });

  it("ScopeSync drops an org context the mocked membership list no longer contains", () => {
    useOrgStore.setState({ context: { type: "org", orgId: "gone-org", orgName: "Gone" } });
    mocks.orgData = [{ id: "org-1" }];
    renderShell();
    expect(useOrgStore.getState().context).toEqual({ type: "personal" });
  });

  it("ScopeSync keeps an org context that is still in the membership list", () => {
    useOrgStore.setState({ context: { type: "org", orgId: "org-1", orgName: "One" } });
    renderShell();
    expect(useOrgStore.getState().context).toEqual({ type: "org", orgId: "org-1", orgName: "One" });
  });
});
