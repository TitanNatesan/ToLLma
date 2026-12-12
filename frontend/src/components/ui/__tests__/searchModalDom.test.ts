// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { SearchResponse, SearchResult } from "@/types";

const mocks = vi.hoisted(() => ({
  data: undefined as SearchResponse | undefined,
  isFetching: false,
  useConversationSearch: vi.fn(
    (query: string) =>
      ({
        data: query.trim().length >= 2 ? mocks.data : undefined,
        isFetching: mocks.isFetching,
      }) as { data?: SearchResponse; isFetching: boolean },
  ),
}));

// Hook layer is the isolation boundary (batch-2 technique): the mocked hook
// mirrors the real >=2-char gate in useConversationSearch.ts:29.
vi.mock("@/hooks/useConversationSearch", () => ({
  useConversationSearch: (query: string) => mocks.useConversationSearch(query),
}));

import { SearchModal } from "../SearchModal";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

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

function result(overrides: Partial<SearchResult>): SearchResult {
  return {
    conversation_id: "c1",
    conversation_title: "Roadmap chat",
    message_id: null,
    role: null,
    kind: "conversation",
    snippet: "plain snippet",
    provider_id: null,
    provider_name: "OpenAI",
    model_id: null,
    model_name: null,
    created_at: "2026-01-01T00:00:00Z",
    rank: 1,
    ...overrides,
  } as SearchResult;
}

function renderModal(props: { open: boolean; onOpenChange?: (o: boolean) => void; onSelect?: (r: SearchResult) => void }) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  act(() => {
    root!.render(
      h(QueryClientProvider, { client: qc }, h(SearchModal, {
        open: props.open,
        onOpenChange: props.onOpenChange ?? (() => {}),
        onSelect: props.onSelect ?? (() => {}),
      })),
    );
  });
  return host;
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

function advanceDebounce() {
  act(() => {
    vi.advanceTimersByTime(200);
  });
}

function keydown(target: Element, key: string) {
  act(() => {
    target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  mocks.data = undefined;
  mocks.isFetching = false;
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("FE-16 SearchModal", () => {
  it("renders nothing while closed", () => {
    renderModal({ open: false });
    expect(document.body.querySelector('[data-testid="search-modal"]')).toBeNull();
  });

  it("renders the input and the <2-char hint while open with an empty query", () => {
    renderModal({ open: true });
    const dialog = document.body.querySelector('[data-testid="search-modal"]')!;
    expect(dialog).not.toBeNull();
    expect(dialog.textContent).toContain("Search conversations");
    const input = dialog.querySelector<HTMLInputElement>('[data-testid="search-modal-input"]')!;
    expect(input).not.toBeNull();
    expect(input.placeholder).toContain("Search conversations and messages");
    expect(dialog.textContent).toContain("Type at least two characters");
    expect(dialog.textContent).toContain("Esc close");
    expect(mocks.useConversationSearch).toHaveBeenCalledWith("");
  });

  it("keeps the hint for a 1-char query even after the debounce fires", () => {
    renderModal({ open: true });
    const input = document.body.querySelector<HTMLInputElement>('[data-testid="search-modal-input"]')!;
    setInputValue(input, "r");
    advanceDebounce();
    expect(mocks.useConversationSearch).toHaveBeenLastCalledWith("r");
    expect(document.body.textContent).toContain("Type at least two characters");
    expect(document.body.querySelector('[data-testid="search-empty"]')).toBeNull();
  });

  it("renders mocked results with highlight, model chip, provider and total after debounce", () => {
    const hit = result({
      conversation_id: "c1",
      conversation_title: "Roadmap chat",
      kind: "conversation",
      snippet: "the <mark>roadmap</mark> plan",
      provider_name: "OpenAI",
      model_name: "gpt-x",
    });
    const msg = result({
      conversation_id: "c2",
      conversation_title: "Budget chat",
      message_id: "m9",
      kind: "message",
      role: "user",
      snippet: "second hit",
      provider_name: null,
      model_name: null,
    });
    mocks.data = { query: "road", total: 2, results: [hit, msg] };
    renderModal({ open: true });
    const input = document.body.querySelector<HTMLInputElement>('[data-testid="search-modal-input"]')!;
    setInputValue(input, "road");
    // Debounce (SearchModal.tsx:24) has not fired yet: no results, no calls with "road".
    expect(document.body.querySelector('[data-testid="search-result-0"]')).toBeNull();
    advanceDebounce();
    expect(mocks.useConversationSearch).toHaveBeenLastCalledWith("road");
    const first = document.body.querySelector('[data-testid="search-result-0"]')!;
    const second = document.body.querySelector('[data-testid="search-result-1"]')!;
    expect(first).not.toBeNull();
    expect(second).not.toBeNull();
    expect(first.textContent).toContain("Roadmap chat");
    expect(first.textContent).toContain("gpt-x");
    expect(first.textContent).toContain("OpenAI");
    expect(first.querySelector("mark")!.textContent).toBe("roadmap");
    expect(second.textContent).toContain("Budget chat");
    expect(second.textContent).toContain("unknown provider");
    expect(document.body.textContent).toContain("2 results");
  });

  it("shows the empty state for a >=2-char query with no hits", () => {
    mocks.data = { query: "zzzz", total: 0, results: [] };
    renderModal({ open: true });
    const input = document.body.querySelector<HTMLInputElement>('[data-testid="search-modal-input"]')!;
    setInputValue(input, "zzzz");
    advanceDebounce();
    const empty = document.body.querySelector('[data-testid="search-empty"]')!;
    expect(empty).not.toBeNull();
    expect(empty.textContent).toContain("No matches for “zzzz”.");
    expect(document.body.querySelector('[data-testid="search-result-0"]')).toBeNull();
  });

  it("shows the fetching indicator and suppresses the empty state while fetching", () => {
    mocks.data = { query: "road", total: 0, results: [] };
    mocks.isFetching = true;
    renderModal({ open: true });
    const input = document.body.querySelector<HTMLInputElement>('[data-testid="search-modal-input"]')!;
    setInputValue(input, "road");
    advanceDebounce();
    expect(document.body.textContent).toContain("searching…");
    expect(document.body.querySelector('[data-testid="search-empty"]')).toBeNull();
  });

  it("navigates with ArrowDown/ArrowUp and selects the active result on Enter", () => {
    const onSelect = vi.fn();
    const onOpenChange = vi.fn();
    const first = result({ conversation_id: "c1", message_id: null });
    const second = result({ conversation_id: "c2", conversation_title: "Second", message_id: "m2", kind: "message" });
    mocks.data = { query: "road", total: 2, results: [first, second] };
    renderModal({ open: true, onSelect, onOpenChange });
    const input = document.body.querySelector<HTMLInputElement>('[data-testid="search-modal-input"]')!;
    setInputValue(input, "road");
    advanceDebounce();
    const r0 = document.body.querySelector<HTMLButtonElement>('[data-testid="search-result-0"]')!;
    const r1 = document.body.querySelector<HTMLButtonElement>('[data-testid="search-result-1"]')!;
    expect(r0.className).toContain("bg-zinc-100");
    expect(r1.className).not.toContain("bg-zinc-100");
    keydown(input, "ArrowDown");
    expect(r1.className).toContain("bg-zinc-100");
    expect(r0.className).not.toContain("bg-zinc-100");
    // ArrowDown clamps at the last row.
    keydown(input, "ArrowDown");
    expect(r1.className).toContain("bg-zinc-100");
    keydown(input, "ArrowUp");
    expect(r0.className).toContain("bg-zinc-100");
    keydown(input, "Enter");
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledWith(first);
    expect(onOpenChange).toHaveBeenCalledWith(false);
    // Closing clears the query (handleOpenChange, SearchModal.tsx:32-38).
    expect(input.value).toBe("");
    expect(document.body.textContent).toContain("Type at least two characters");
  });

  it("does not select on Enter when there are no results", () => {
    const onSelect = vi.fn();
    mocks.data = { query: "zzzz", total: 0, results: [] };
    renderModal({ open: true, onSelect });
    const input = document.body.querySelector<HTMLInputElement>('[data-testid="search-modal-input"]')!;
    setInputValue(input, "zzzz");
    advanceDebounce();
    keydown(input, "Enter");
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("selects on result click and closes", () => {
    const onSelect = vi.fn();
    const onOpenChange = vi.fn();
    const hit = result({ conversation_id: "c9", conversation_title: "Clicked chat" });
    mocks.data = { query: "road", total: 1, results: [hit] };
    renderModal({ open: true, onSelect, onOpenChange });
    const input = document.body.querySelector<HTMLInputElement>('[data-testid="search-modal-input"]')!;
    setInputValue(input, "road");
    advanceDebounce();
    expect(document.body.textContent).toContain("1 result");
    expect(document.body.textContent).not.toContain("1 results");
    act(() => {
      document.body.querySelector<HTMLButtonElement>('[data-testid="search-result-0"]')!.click();
    });
    expect(onSelect).toHaveBeenCalledWith(hit);
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("closes on Escape via the Radix dialog and clears the query", () => {
    const onOpenChange = vi.fn();
    mocks.data = { query: "road", total: 0, results: [] };
    renderModal({ open: true, onOpenChange });
    const input = document.body.querySelector<HTMLInputElement>('[data-testid="search-modal-input"]')!;
    setInputValue(input, "road");
    advanceDebounce();
    expect(input.value).toBe("road");
    const dialog = document.body.querySelector('[data-testid="search-modal"]')!;
    keydown(dialog, "Escape");
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(input.value).toBe("");
  });
});
