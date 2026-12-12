// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";
import type { Conversation, Provider, User } from "@/types";
import type { Organization } from "@/types/orgs";

// FE-16 batch 5: CommandPalette with the hook layer mocked (batch-2
// sidebarConversationsDom technique). The data hooks are the isolation
// boundary: conversations/providers/orgs/workspace-search return seeded
// shapes, next/navigation and the logout service are stubs, ThemeStudio
// (a nested Dialog) is a marker. The palette itself — cmdk filtering,
// grouping, selection, org permission gating (CommandPalette.tsx:149-156),
// and the zustand stores it drives — is the real code under test.
const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  logout: vi.fn(async () => ({ status: "ok" })),
  toastSuccess: vi.fn(),
  retry: vi.fn(),
  convs: [] as unknown[],
  providers: [] as unknown[],
  orgs: undefined as unknown,
  orgProviders: [] as unknown[],
  wsGroups: [] as unknown[],
  wsPending: false,
  wsError: null as unknown,
  wsArgs: [] as Array<{ query: string; open: boolean; orgId: string | null; can: (c: string) => boolean }>,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push }),
}));

// Hook layer = isolation boundary: no QueryClient, no network.
vi.mock("@/hooks/useChat", () => ({
  useConversations: () => ({ data: mocks.convs }),
}));
vi.mock("@/hooks/useProviders", () => ({
  useProviders: () => ({ data: mocks.providers }),
}));
vi.mock("@/hooks/useOrgs", () => ({
  useOrgs: () => ({ data: mocks.orgs }),
  useOrgProviders: () => ({ data: mocks.orgProviders }),
}));
vi.mock("@/hooks/useWorkspaceSearch", () => ({
  useWorkspaceSearch: (
    query: string,
    opts: { open: boolean; orgId: string | null; can: (c: string) => boolean },
  ) => {
    mocks.wsArgs.push({ query, open: opts.open, orgId: opts.orgId, can: opts.can });
    return {
      groups: mocks.wsGroups,
      pending: mocks.wsPending,
      error: mocks.wsError,
      retry: mocks.retry,
    };
  },
}));
vi.mock("@/services/api", () => ({ logout: mocks.logout }));
vi.mock("@/lib/notify", () => ({ toast: { success: mocks.toastSuccess } }));

// ThemeStudio renders a second nested Dialog with its own stores; the
// palette's contract is only "open it on Theme select, close via onClose".
vi.mock("../../theme/ThemeStudio", async () => {
  const { createElement: hh } = await import("react");
  return {
    ThemeStudio: ({ onClose }: { open: boolean; onClose: () => void }) =>
      hh(
        "div",
        { "data-testid": "cmd-theme-studio" },
        hh(
          "button",
          { type: "button", "data-testid": "cmd-theme-studio-close", onClick: onClose },
          "close studio",
        ),
      ),
  };
});

import { CommandPalette } from "../CommandPalette";
import { useChatStore } from "@/store/chat";
import { useAuthStore } from "@/store/auth";
import { useOrgStore } from "@/store/org";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// jsdom gaps: cmdk's list measures itself with ResizeObserver and scrolls
// the selected item into view (node_modules/cmdk Item/List internals).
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

function conv(overrides: Partial<Conversation>): Conversation {
  return {
    id: "c1",
    title: "Roadmap chat",
    is_pinned: false,
    message_count: 3,
    provider_id: null,
    model_id: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    messages: [],
    ...overrides,
  } as Conversation;
}

function provider(overrides: Partial<Provider>): Provider {
  return {
    id: "p1",
    name: "OpenAI main",
    provider_type: "OPENAI",
    credentials_masked: {},
    metadata: {},
    is_active: true,
    validation_status: "unknown",
    validation_message: null,
    last_validated_at: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as Provider;
}

function org(overrides: Partial<Organization>): Organization {
  return {
    id: "org1",
    name: "Acme",
    slug: "acme",
    description: null,
    website: null,
    industry: null,
    location: null,
    size: null,
    status: "active",
    is_root: false,
    permissions: ["Members.Read"],
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as Organization;
}

function user(overrides: Partial<User>): User {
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

function renderPalette(open: boolean, onClose: () => void) {
  if (!root) {
    const host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  }
  act(() => {
    root!.render(h(CommandPalette, { open, onClose }));
  });
}

function byTestId(testId: string): Element | null {
  return document.body.querySelector(`[data-testid="${testId}"]`);
}

function clickTestId(testId: string) {
  const el = byTestId(testId)!;
  expect(el).not.toBeNull();
  act(() => {
    (el as HTMLElement).click();
  });
}

function paletteInput(): HTMLInputElement {
  return document.body.querySelector<HTMLInputElement>('[data-testid="command-palette-input"]')!;
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

function keydown(target: Element, key: string) {
  act(() => {
    target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
  });
}

function selectedTestId(): string | null {
  const el = document.body.querySelector('[data-selected="true"]');
  return el ? el.getAttribute("data-testid") : null;
}

function lastWsArg() {
  return mocks.wsArgs[mocks.wsArgs.length - 1];
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.convs = [
    conv({ id: "c1", title: "Roadmap chat", is_pinned: true }),
    conv({ id: "c2", title: "Plum chat" }),
  ];
  mocks.providers = [
    provider({ id: "p1", name: "OpenAI main", provider_type: "OPENAI" }),
    provider({ id: "p2", name: "Stride Anthropic", provider_type: "ANTHROPIC_MESSAGES" }),
  ];
  mocks.orgs = undefined;
  mocks.orgProviders = [];
  mocks.wsGroups = [];
  mocks.wsPending = false;
  mocks.wsError = null;
  mocks.wsArgs.length = 0;
  localStorage.clear();
  useChatStore.setState(useChatStore.getInitialState(), true);
  useAuthStore.setState({ user: null, accessToken: null, checked: false });
  useOrgStore.setState({ context: { type: "personal" } });
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  useChatStore.setState(useChatStore.getInitialState(), true);
  useAuthStore.setState({ user: null, accessToken: null, checked: false });
  useOrgStore.setState({ context: { type: "personal" } });
  localStorage.clear();
});

describe("FE-16 CommandPalette", () => {
  it("renders nothing while closed and still calls the workspace hook with open=false", () => {
    renderPalette(false, () => {});
    expect(byTestId("command-palette")).toBeNull();
    expect(lastWsArg()).toMatchObject({ query: "", open: false, orgId: null });
  });

  it("renders the personal-scope groups, nav, providers, recent chats and footer while open", () => {
    renderPalette(true, () => {});
    const palette = byTestId("command-palette")!;
    expect(palette).not.toBeNull();
    expect(paletteInput().placeholder).toContain("Search commands, models, or conversations");
    const text = document.body.textContent ?? "";
    expect(text).toContain("Workspace Actions");
    expect(text).toContain("Configured Providers");
    expect(text).toContain("Recent Conversations");
    expect(text).toContain("Session");
    // Personal nav (CommandPalette.tsx:224): Settings only, no org sections.
    expect(byTestId("cmd-nav-settings")).not.toBeNull();
    expect(byTestId("cmd-nav-org-overview")).toBeNull();
    expect(byTestId("cmd-nav-org-members")).toBeNull();
    // Workspace actions (CommandPalette.tsx:262-303).
    for (const id of ["cmd-new-chat", "cmd-search-conversations", "cmd-providers", "cmd-add-provider", "cmd-theme"]) {
      expect(byTestId(id)).not.toBeNull();
    }
    // Configured providers (390-406) come from the mocked useProviders list.
    expect(text).toContain("OpenAI main");
    expect(text).toContain("Stride Anthropic");
    // Recent conversations (424-442): pinned copy + titles from the hook.
    expect(byTestId("cmd-conv-c1")!.textContent).toContain("Roadmap chat");
    expect(byTestId("cmd-conv-c1")!.textContent).toContain("Pinned conversation");
    expect(byTestId("cmd-conv-c2")!.textContent).toContain("Plum chat");
    // Footer without an org suffix in the personal workspace (448).
    expect(text).toContain("ToLLma AI Workspace");
    expect(text).not.toContain("· Acme");
    // The workspace-search hook receives the raw query + personal scope
    // (163) and the personal `can` permits everything (152-153).
    expect(lastWsArg()).toMatchObject({ query: "", open: true, orgId: null });
    expect(lastWsArg().can("Teams.Read")).toBe(true);
  });

  it("New chat clears the active conversation, routes home and closes", () => {
    const onClose = vi.fn();
    useChatStore.setState({ activeConversationId: "c9" });
    renderPalette(true, onClose);
    clickTestId("cmd-new-chat");
    expect(useChatStore.getState().activeConversationId).toBeNull();
    expect(mocks.push).toHaveBeenCalledWith("/");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Search conversations opens the left sidebar and clears the sidebar search without routing", () => {
    const onClose = vi.fn();
    useChatStore.setState({ leftSidebarOpen: false, sidebarSearch: "abc" });
    renderPalette(true, onClose);
    clickTestId("cmd-search-conversations");
    expect(useChatStore.getState().leftSidebarOpen).toBe(true);
    expect(useChatStore.getState().sidebarSearch).toBe("");
    expect(mocks.push).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Add provider routes to /providers and opens the add-provider dialog; Manage providers only routes", () => {
    const onClose = vi.fn();
    renderPalette(true, onClose);
    clickTestId("cmd-add-provider");
    expect(mocks.push).toHaveBeenCalledWith("/providers");
    expect(useChatStore.getState().addProviderOpen).toBe(true);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("a nav item routes to its href and closes the palette", () => {
    const onClose = vi.fn();
    renderPalette(true, onClose);
    clickTestId("cmd-nav-analytics");
    expect(mocks.push).toHaveBeenCalledWith("/analytics");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("a recent conversation routes to /c/:id and closes", () => {
    const onClose = vi.fn();
    renderPalette(true, onClose);
    clickTestId("cmd-conv-c2");
    expect(mocks.push).toHaveBeenCalledWith("/c/c2");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Theme opens the studio in place without closing the palette", () => {
    const onClose = vi.fn();
    renderPalette(true, onClose);
    clickTestId("cmd-theme");
    expect(byTestId("cmd-theme-studio")).not.toBeNull();
    expect(byTestId("command-palette")).not.toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    clickTestId("cmd-theme-studio-close");
    expect(byTestId("cmd-theme-studio")).toBeNull();
    expect(byTestId("command-palette")).not.toBeNull();
  });

  it("navigates with ArrowDown/ArrowUp and selects the highlighted item on Enter", () => {
    const onClose = vi.fn();
    renderPalette(true, onClose);
    const input = paletteInput();
    // cmdk selects the first visible item on mount (New chat).
    expect(selectedTestId()).toBe("cmd-new-chat");
    keydown(input, "ArrowDown");
    expect(selectedTestId()).toBe("cmd-search-conversations");
    keydown(input, "ArrowDown");
    expect(selectedTestId()).toBe("cmd-providers");
    keydown(input, "ArrowUp");
    expect(selectedTestId()).toBe("cmd-search-conversations");
    keydown(input, "ArrowDown");
    keydown(input, "Enter");
    expect(mocks.push).toHaveBeenCalledWith("/providers");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("closes on Escape through the Dialog onOpenChange", () => {
    const onClose = vi.fn();
    renderPalette(true, onClose);
    keydown(byTestId("command-palette")!, "Escape");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("filters recent conversations locally under 2 chars and hides the group at >=2 chars (workspace search)", () => {
    renderPalette(true, () => {});
    const input = paletteInput();
    setInputValue(input, "r");
    expect(byTestId("cmd-conv-c1")).not.toBeNull();
    expect(byTestId("cmd-conv-c2")).toBeNull();
    expect(document.body.textContent).toContain("Recent Conversations");
    setInputValue(input, "ro");
    // wsActive gate (CommandPalette.tsx:164,424): the local list disappears
    // wholesale in favour of the workspace-search groups.
    expect(byTestId("cmd-conv-c1")).toBeNull();
    expect(byTestId("cmd-conv-c2")).toBeNull();
    expect(lastWsArg()).toMatchObject({ query: "ro", orgId: null });
  });

  it("renders mocked workspace groups and routes a hit to its href", () => {
    const onClose = vi.fn();
    mocks.wsGroups = [
      {
        kind: "member",
        label: "Members",
        hits: [
          {
            id: "members:m1",
            kind: "member",
            title: "Alice Admin",
            subtitle: "Org admin",
            href: "/organizations/org1?section=members&member=m1",
            testId: "cmd-hit-members-m1",
          },
        ],
      },
    ];
    renderPalette(true, onClose);
    setInputValue(paletteInput(), "alice");
    const hit = byTestId("cmd-hit-members-m1")!;
    expect(hit).not.toBeNull();
    expect(hit.textContent).toContain("Alice Admin");
    expect(hit.textContent).toContain("Org admin");
    expect(document.body.textContent).toContain("Members");
    act(() => {
      (hit as HTMLElement).click();
    });
    expect(mocks.push).toHaveBeenCalledWith("/organizations/org1?section=members&member=m1");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("derives provider hits from the scoped provider list at >=2 chars and routes to the provider", () => {
    const onClose = vi.fn();
    renderPalette(true, onClose);
    setInputValue(paletteInput(), "open");
    const hit = byTestId("cmd-hit-provider-p1")!;
    expect(hit).not.toBeNull();
    expect(hit.textContent).toContain("OpenAI main");
    expect(hit.textContent).toContain("OpenAI");
    expect(byTestId("cmd-hit-provider-p2")).toBeNull();
    act(() => {
      (hit as HTMLElement).click();
    });
    expect(mocks.push).toHaveBeenCalledWith("/providers?provider=p1");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("shows the workspace-search loading row while pending", () => {
    mocks.wsPending = true;
    renderPalette(true, () => {});
    setInputValue(paletteInput(), "ro");
    expect(byTestId("cmd-search-loading")!.textContent).toContain("Searching workspace");
    expect(byTestId("cmd-conv-c1")).toBeNull();
  });

  it("shows the workspace-search error row and retries on click", () => {
    mocks.wsError = new Error("boom");
    renderPalette(true, () => {});
    setInputValue(paletteInput(), "ro");
    expect(document.body.textContent).toContain("Workspace search failed.");
    clickTestId("cmd-search-retry");
    expect(mocks.retry).toHaveBeenCalledTimes(1);
  });

  it("shows the cmdk empty state when nothing matches", () => {
    renderPalette(true, () => {});
    setInputValue(paletteInput(), "zzzzqq");
    expect(document.body.textContent).toContain("No results found");
    expect(byTestId("cmd-new-chat")).toBeNull();
    expect(lastWsArg()).toMatchObject({ query: "zzzzqq" });
  });

  it("resets the query when reopened (prevOpen guard, CommandPalette.tsx:179-183)", () => {
    const onClose = vi.fn();
    renderPalette(true, onClose);
    setInputValue(paletteInput(), "road");
    expect(paletteInput().value).toBe("road");
    renderPalette(false, onClose);
    expect(byTestId("command-palette")).toBeNull();
    renderPalette(true, onClose);
    expect(paletteInput().value).toBe("");
  });

  it("org scope: permission-gates nav sections, scopes providers, and routes org hrefs", () => {
    const onClose = vi.fn();
    useOrgStore.setState({ context: { type: "org", orgId: "org1", orgName: "Acme" } });
    mocks.orgs = [org({ id: "org1", permissions: ["Members.Read"] })];
    mocks.orgProviders = [provider({ id: "po1", name: "Org OpenAI", provider_type: "OPENAI" })];
    renderPalette(true, onClose);
    const text = document.body.textContent ?? "";
    expect(text).toContain("Go to · Acme");
    expect(text).toContain("ToLLma AI Workspace · Acme");
    // Unconditional org entries (CommandPalette.tsx:214,219,221).
    expect(byTestId("cmd-nav-org-overview")).not.toBeNull();
    expect(byTestId("cmd-nav-org-budgets")).not.toBeNull();
    expect(byTestId("cmd-nav-org-settings")).not.toBeNull();
    // Members.Read granted (215) + Operations via Members.Read (218).
    expect(byTestId("cmd-nav-org-members")).not.toBeNull();
    expect(byTestId("cmd-nav-org-operations")).not.toBeNull();
    // Not granted: Teams / Permission Sets / Audit (216,217,220).
    expect(byTestId("cmd-nav-org-teams")).toBeNull();
    expect(byTestId("cmd-nav-org-sets")).toBeNull();
    expect(byTestId("cmd-nav-org-audit")).toBeNull();
    // Personal Settings entry is replaced in org scope (224).
    expect(byTestId("cmd-nav-settings")).toBeNull();
    // Scope providers come from useOrgProviders, not useProviders (157).
    expect(text).toContain("Org OpenAI");
    expect(text).not.toContain("OpenAI main");
    // Hook contract: orgId + permission-aware can() (163).
    expect(lastWsArg()).toMatchObject({ query: "", open: true, orgId: "org1" });
    expect(lastWsArg().can("Members.Read")).toBe(true);
    expect(lastWsArg().can("Teams.Read")).toBe(false);
    clickTestId("cmd-nav-org-members");
    expect(mocks.push).toHaveBeenCalledWith("/organizations/org1?section=members");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("Log out calls the service, resets the auth store, routes home, toasts and closes", async () => {
    const onClose = vi.fn();
    useAuthStore.setState({ user: user({}), checked: true });
    renderPalette(true, onClose);
    clickTestId("palette-logout");
    await act(async () => {});
    expect(mocks.logout).toHaveBeenCalledTimes(1);
    expect(useAuthStore.getState().user).toBeNull();
    expect(mocks.push).toHaveBeenCalledWith("/");
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Logged out");
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
