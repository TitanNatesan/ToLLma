// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  feed: null as unknown as Record<string, unknown>,
  renameMutate: vi.fn(),
  pinMutate: vi.fn(),
  removeMutateAsync: vi.fn(async () => {}),
  refetch: vi.fn(async () => {}),
  fetchNextPage: vi.fn(async () => {}),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
}));

// The hook layer is the component's isolation boundary for conversation
// data/mutations: stubbing it avoids a QueryClient + network entirely.
vi.mock("@/hooks/useChat", () => ({
  useConversationsInfinite: () => mocks.feed,
  useConversationMutations: () => ({
    rename: { mutate: mocks.renameMutate },
    pin: { mutate: mocks.pinMutate },
    remove: { mutateAsync: mocks.removeMutateAsync },
  }),
}));

import { SidebarConversations } from "../SidebarConversations";
import { useChatStore } from "@/store/chat";
import type { Conversation } from "@/types";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// jsdom gaps used by framer-motion / scroll effects in this tree.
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

function setFeed(items: Conversation[]) {
  mocks.feed = {
    data: { pages: [{ items }] },
    hasNextPage: false,
    isFetchingNextPage: false,
    isPending: false,
    isError: false,
    refetch: mocks.refetch,
    fetchNextPage: mocks.fetchNextPage,
  };
}

function renderSidebar() {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(SidebarConversations, {}));
  });
  return host;
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  )!.set!;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  useChatStore.setState(useChatStore.getInitialState(), true);
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  useChatStore.setState(useChatStore.getInitialState(), true);
});

describe("FE-16 SidebarConversations", () => {
  it("renders pinned/recent rows, hides empty drafts, and selects on click", () => {
    setFeed([
      conv({ id: "c-pin", title: "Pinned chat", is_pinned: true }),
      conv({ id: "c1", title: "Roadmap chat" }),
      conv({ id: "c-empty", title: "Abandoned draft", message_count: 0 }),
    ]);
    const scope = renderSidebar();
    expect(scope.querySelector('[data-testid="conversation-item-c-pin"]')!.textContent).toContain("Pinned chat");
    expect(scope.querySelector('[data-testid="conversation-item-c1"]')!.textContent).toContain("Roadmap chat");
    expect(scope.querySelector('[data-testid="conversation-item-c-empty"]')).toBeNull();
    expect(scope.querySelector('[data-testid="pin-button-c1"]')!.getAttribute("aria-label")).toBe("Pin");
    act(() => {
      scope.querySelector<HTMLButtonElement>('[data-testid="conversation-item-c1"]')!.click();
    });
    expect(useChatStore.getState().activeConversationId).toBe("c1");
    expect(mocks.push).toHaveBeenCalledWith("/c/c1");
  });

  it("renames on blur with the trimmed title, and not when unchanged", () => {
    setFeed([conv({ id: "c1", title: "Roadmap chat" })]);
    const scope = renderSidebar();
    act(() => {
      scope.querySelector<HTMLButtonElement>('[data-testid="rename-button-c1"]')!.click();
    });
    const input = scope.querySelector<HTMLInputElement>('input[aria-label="Conversation title"]')!;
    expect(input).not.toBeNull();
    expect(input.value).toBe("Roadmap chat");
    setInputValue(input, "  Roadmap 2026  ");
    act(() => {
      input.blur();
    });
    expect(mocks.renameMutate).toHaveBeenCalledTimes(1);
    expect(mocks.renameMutate).toHaveBeenCalledWith({ id: "c1", title: "Roadmap 2026" });
    // Re-opening and blurring unchanged does not rename again.
    act(() => {
      scope.querySelector<HTMLButtonElement>('[data-testid="rename-button-c1"]')!.click();
    });
    const again = scope.querySelector<HTMLInputElement>('input[aria-label="Conversation title"]')!;
    act(() => {
      again.blur();
    });
    expect(mocks.renameMutate).toHaveBeenCalledTimes(1);
  });

  it("pins on pin-button click with the toggled flag", () => {
    setFeed([conv({ id: "c1", title: "Roadmap chat", is_pinned: true })]);
    const scope = renderSidebar();
    expect(scope.querySelector('[data-testid="pin-button-c1"]')!.getAttribute("aria-label")).toBe("Unpin");
    act(() => {
      scope.querySelector<HTMLButtonElement>('[data-testid="pin-button-c1"]')!.click();
    });
    expect(mocks.pinMutate).toHaveBeenCalledWith({ id: "c1", pinned: false });
  });

  it("deletes via the confirm dialog and clears the active conversation", async () => {
    useChatStore.setState({ activeConversationId: "c1" });
    setFeed([conv({ id: "c1", title: "Roadmap chat" })]);
    const scope = renderSidebar();
    act(() => {
      scope.querySelector<HTMLButtonElement>('[data-testid="delete-button-c1"]')!.click();
    });
    expect(document.body.querySelector('[data-testid="key-confirm-dialog"]')).not.toBeNull();
    expect(document.body.textContent).toContain("Delete conversation");
    await act(async () => {
      document.body.querySelector<HTMLButtonElement>('[data-testid="key-confirm-action"]')!.click();
    });
    expect(mocks.removeMutateAsync).toHaveBeenCalledWith("c1");
    expect(useChatStore.getState().activeConversationId).toBeNull();
    expect(mocks.replace).toHaveBeenCalledWith("/");
  });

  it("disables delete while streaming", () => {
    useChatStore.setState({ streaming: true });
    setFeed([conv({ id: "c1", title: "Roadmap chat" })]);
    const scope = renderSidebar();
    const del = scope.querySelector<HTMLButtonElement>('[data-testid="delete-button-c1"]')!;
    expect(del.disabled).toBe(true);
    expect(del.getAttribute("aria-label")).toBe("Stop generation before deleting");
  });

  it("shows the empty copy and wires the search input to the chat store", () => {
    setFeed([]);
    const scope = renderSidebar();
    expect(scope.textContent).toContain("No conversations yet");
    const search = scope.querySelector<HTMLInputElement>('[data-testid="conversation-search"]')!;
    expect(search).not.toBeNull();
    setInputValue(search, "road");
    expect(useChatStore.getState().sidebarSearch).toBe("road");
  });
});
