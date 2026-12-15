// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

const mocks = vi.hoisted(() => ({
  pathname: "/organizations/org-missing",
  useOrgs: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("next/link", async () => {
  const { createElement } = await import("react");
  return {
    default: ({
      href,
      children,
      ...rest
    }: {
      href: string;
      children?: unknown;
      [key: string]: unknown;
    }) => createElement("a", { href, ...rest }, children as never),
  };
});

vi.mock("framer-motion", async () => {
  const { createElement } = await import("react");
  return {
    motion: {
      aside: ({
        animate: _animate,
        transition: _transition,
        ...rest
      }: {
        animate?: unknown;
        transition?: unknown;
        [key: string]: unknown;
      }) => createElement("aside", rest),
    },
  };
});

vi.mock("@/hooks/useOrgs", () => ({
  useOrgs: mocks.useOrgs,
  useOrg: () => ({ data: undefined, isLoading: false, isError: false }),
}));

vi.mock("../SidebarHeader", () => ({ SidebarHeader: () => null }));
vi.mock("../SidebarNavigation", () => ({
  SidebarPersonalNav: () => h("div", { "data-testid": "personal-nav-marker" }),
  SidebarLogoutNav: () => null,
}));
vi.mock("../SidebarAdmin", () => ({
  SidebarAdmin: () => null,
  ADMIN_SECTION_IDS: [],
}));
vi.mock("../SidebarSettings", () => ({
  SidebarSettings: () => null,
  SETTINGS_SECTION_IDS: [],
}));
vi.mock("../SidebarConversations", () => ({ SidebarConversations: () => null }));
vi.mock("../SidebarProviders", () => ({ SidebarProviders: () => null }));
vi.mock("../SidebarAnalytics", () => ({
  SidebarAnalytics: () => null,
  ANALYTICS_REPORT_IDS: [],
}));
vi.mock("../SidebarFooter", () => ({ SidebarFooter: () => null }));
vi.mock("../SidebarOrgNav", () => ({
  SidebarOrgNav: () => h("div", { "data-testid": "org-nav-marker" }),
}));
vi.mock("../SidebarPanelPortal", () => ({ SidebarContextSlot: () => null }));

import { Sidebar } from "../Sidebar";
import { useChatStore } from "@/store/chat";
import { useOrgStore } from "@/store/org";
import { useAuthStore } from "@/store/auth";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function renderSidebar() {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(Sidebar, null));
  });
  return host;
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.pathname = "/organizations/org-missing";
  useChatStore.setState({ leftSidebarOpen: true, navVisible: true });
  useOrgStore.setState({ context: { type: "personal" } });
  useAuthStore.setState({ user: null });
  if (typeof window.matchMedia !== "function") {
    window.matchMedia = (() => ({
      matches: false,
      addEventListener() {},
      removeEventListener() {},
    })) as unknown as typeof window.matchMedia;
  }
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
});

describe("Sidebar org scope fallback (DEF-QA-10)", () => {
  it("falls back to personal nav when the loaded org list lacks the URL org", () => {
    mocks.useOrgs.mockReturnValue({
      data: [{ id: "org-other", name: "Other", slug: "other", is_root: false }],
      isPending: false,
    });
    const host = renderSidebar();
    expect(host.querySelector('[data-testid="personal-nav-marker"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="org-nav-marker"]')).toBeNull();
  });

  it("keeps the URL org fallback while the org list is loading", () => {
    mocks.useOrgs.mockReturnValue({ data: undefined, isPending: true });
    const host = renderSidebar();
    expect(host.querySelector('[data-testid="org-nav-marker"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="personal-nav-marker"]')).toBeNull();
  });

  it("renders org nav when the URL org is present in the org list", () => {
    mocks.useOrgs.mockReturnValue({
      data: [{ id: "org-missing", name: "Present", slug: "present", is_root: false }],
      isPending: false,
    });
    const host = renderSidebar();
    expect(host.querySelector('[data-testid="org-nav-marker"]')).not.toBeNull();
  });
});
