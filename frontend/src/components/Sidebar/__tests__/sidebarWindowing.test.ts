// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

import { SidebarConversations } from "../SidebarConversations";
import { useChatStore } from "@/store/chat";
import type { Conversation } from "@/types";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// Freeze rAF unconditionally: the scroll-driven viewport never advances
// (re-window on scroll is a real-browser behavior, BLOCKED-ENV) and motion
// clocks never tick (presence assertions are unaffected). With the initial
// viewport ({top: 0, height: 640}), fallback rowH 32 and pitch 34, the window
// stays deterministic: winStart 0, winEnd ceil(640/34)+10 = 29.
window.requestAnimationFrame = (() => 0) as unknown as typeof window.requestAnimationFrame;
window.cancelAnimationFrame = (() => {}) as unknown as typeof window.cancelAnimationFrame;
if (typeof window.matchMedia !== "function") {
  window.matchMedia = (() => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  })) as unknown as typeof window.matchMedia;
}
if (typeof window.ResizeObserver === "undefined") {
  window.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}

type IOCallback = (entries: Array<{ isIntersecting: boolean }>) => void;
let ioCallback: IOCallback | null = null;

class FakeIO {
  constructor(cb: IOCallback) {
    ioCallback = cb;
  }
  observe() {}
  unobserve() {}
  disconnect() {}
}

function makeConvs(n: number, pinned = 0): Conversation[] {
  return Array.from({ length: n }, (_, i) => ({
    id: `c-${i}`,
    title: `Chat ${i}`,
    message_count: 1,
    is_pinned: i < pinned,
  })) as unknown as Conversation[];
}

function mockPaged(pages: Array<{ items: Conversation[]; nextCursor: string | null }>) {
  return vi.fn(async (url: string) => {
    const cursor = new URL(url).searchParams.get("cursor");
    const page = !cursor ? pages[0] : pages[1];
    return new Response(JSON.stringify({ items: page.items, nextCursor: page.nextCursor }));
  });
}

let root: Root | null = null;

async function renderSidebar(fetchMock: ReturnType<typeof vi.fn>) {
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("IntersectionObserver", FakeIO);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(QueryClientProvider, { client: qc }, h(SidebarConversations, null)));
  });
  await act(async () => {});
  return { host, qc };
}

function itemIds(host: ParentNode): string[] {
  return [...host.querySelectorAll('[data-testid^="conversation-item-"]')].map(
    (el) => el.getAttribute("data-testid")!,
  );
}

function spacerHeights(host: ParentNode): string[] {
  // Window spacers are the only divs carrying aria-hidden + explicit height.
  return [...host.querySelectorAll('div[aria-hidden="true"]')]
    .map((el) => (el as HTMLElement).style.height)
    .filter((height) => height !== "");
}

beforeEach(() => {
  ioCallback = null;
  useChatStore.setState({ sidebarSearch: "", streaming: false, activeConversationId: null });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
});

describe("SidebarConversations windowing (FE-13 sidebar)", () => {
  it("renders 60 or fewer recent conversations fully, with no spacers", async () => {
    const { host } = await renderSidebar(mockPaged([{ items: makeConvs(60), nextCursor: null }]));
    await vi.waitFor(() => expect(itemIds(host)).toHaveLength(60));
    expect(spacerHeights(host)).toEqual([]);
  });

  it("windows above 60: mounts the first window plus a bottom spacer", async () => {
    const { host } = await renderSidebar(mockPaged([{ items: makeConvs(61), nextCursor: null }]));
    // ceil(640 / 34) + 10 overscan rows from the frozen initial viewport.
    await vi.waitFor(() => expect(itemIds(host)).toHaveLength(29));
    expect(spacerHeights(host)).toEqual(["1088px"]);
  });

  it("keeps pinned conversations fully rendered alongside the window", async () => {
    const convs = [...makeConvs(2, 2), ...makeConvs(61).map((c, i) => ({ ...c, id: `r-${i}` }))];
    const { host } = await renderSidebar(mockPaged([{ items: convs, nextCursor: null }]));
    await vi.waitFor(() => expect(itemIds(host)).toHaveLength(2 + 29));
    expect(host.textContent).toContain("Pinned");
    expect(host.querySelector('[data-testid="conversation-item-c-0"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="conversation-item-c-1"]')).not.toBeNull();
    expect(itemIds(host)).toHaveLength(2 + 29);
  });

  it("loads the next cursor page when the sentinel intersects", async () => {
    const page1 = makeConvs(20);
    const page2 = makeConvs(20).map((c, i) => ({ ...c, id: `p2-${i}`, title: `Page2 ${i}` }));
    const fetchMock = mockPaged([
      { items: page1, nextCursor: "c2" },
      { items: page2, nextCursor: null },
    ]);
    const { host } = await renderSidebar(fetchMock);
    await vi.waitFor(() => expect(itemIds(host)).toHaveLength(20));
    act(() => {
      ioCallback!([{ isIntersecting: true }]);
    });
    await vi.waitFor(() => expect(itemIds(host)).toHaveLength(40));
    const urls = fetchMock.mock.calls.map(([u]) => String(u));
    expect(urls).toHaveLength(2);
    expect(urls[1]).toContain("cursor=c2");
    expect(host.textContent).toContain("Page2 0");
  });

  it("rename flow is unchanged: opens an input prefilled with the title", async () => {
    const { host } = await renderSidebar(mockPaged([{ items: makeConvs(3), nextCursor: null }]));
    await vi.waitFor(() => expect(host.querySelector('[data-testid="rename-button-c-1"]')).not.toBeNull());
    act(() => {
      (host.querySelector('[data-testid="rename-button-c-1"]') as HTMLElement).click();
    });
    const input = host.querySelector('input[aria-label="Conversation title"]') as HTMLInputElement;
    expect(input).not.toBeNull();
    expect(input.value).toBe("Chat 1");
  });

  it("delete flow is unchanged: opens the shared confirm dialog", async () => {
    const { host } = await renderSidebar(mockPaged([{ items: makeConvs(3), nextCursor: null }]));
    await vi.waitFor(() => expect(host.querySelector('[data-testid="delete-button-c-2"]')).not.toBeNull());
    act(() => {
      (host.querySelector('[data-testid="delete-button-c-2"]') as HTMLElement).click();
    });
    expect(document.body.querySelector('[data-testid="key-confirm-dialog"]')).not.toBeNull();
    expect(document.body.querySelector('[data-testid="key-confirm-action"]')).not.toBeNull();
    expect(host.textContent).toContain("Chat 2");
  });
});
