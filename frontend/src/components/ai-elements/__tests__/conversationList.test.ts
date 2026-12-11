// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { Conversation, ConversationContent } from "../conversation";
import { scrollMessageToTop } from "@/app/components/chat/ConversationFlow";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// jsdom has no ResizeObserver; use-stick-to-bottom only needs observe/
// unobserve/disconnect to exist (no resize assertions in this suite).
if (typeof window.ResizeObserver === "undefined") {
  window.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}

function makeMessages(n: number) {
  return Array.from({ length: n }, (_, i) =>
    h(
      "div",
      { key: `m-${i}`, id: `m-${i}`, "data-testid": `message-assistant` },
      h("p", null, `Message body number ${i} with selectable text.`),
      h("button", { type: "button", "aria-label": `Copy message ${i}` }, "Copy"),
    ),
  );
}

let root: Root | null = null;

function renderContent(children: ReturnType<typeof makeMessages>) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(
      h(Conversation, {
        scrollTestId: "message-list",
        children: h(ConversationContent, null, ...children),
      }),
    );
  });
  return host;
}

function contentEl(host: ParentNode): Element {
  // The virtualization classes live on the ConversationContent wrapper,
  // the parent of the mounted message nodes.
  return host.querySelector('[data-testid="message-assistant"]')!.parentElement!;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  if (root) act(() => root!.unmount());
  root = null;
  if (typeof document !== "undefined") document.body.innerHTML = "";
});

describe("ConversationContent 200-message contract (FE-13 messages)", () => {
  it("keeps all 200 messages mounted (no unmounting window)", () => {
    const host = renderContent(makeMessages(200));
    expect(host.querySelectorAll('[data-testid="message-assistant"]')).toHaveLength(200);
  });

  it("carries the content-visibility virtualization classes", () => {
    const host = renderContent(makeMessages(200));
    const content = contentEl(host);
    expect(content.className).toContain("[&>*]:[content-visibility:auto]");
    expect(content.className).toContain("[&>*]:[contain-intrinsic-size:auto_320px]");
  });

  it("renders full message text as real DOM text (selection spans messages)", () => {
    const host = renderContent(makeMessages(200));
    const items = host.querySelectorAll('[data-testid="message-assistant"]');
    expect(items[0].textContent).toContain("Message body number 0 with selectable text.");
    expect(items[199].textContent).toContain("Message body number 199 with selectable text.");
  });

  it("keeps per-message actions keyboard-focusable (no tab-order removal)", () => {
    const host = renderContent(makeMessages(200));
    const buttons = [...host.querySelectorAll("button")];
    expect(buttons).toHaveLength(200);
    for (const button of buttons) {
      expect((button as HTMLButtonElement).tabIndex).toBeGreaterThanOrEqual(0);
      expect((button as HTMLButtonElement).disabled).toBe(false);
    }
  });
});

describe("scrollMessageToTop (FE-13 highlight scroll)", () => {
  it("returns false when the anchor is not rendered", () => {
    expect(scrollMessageToTop("m-missing")).toBe(false);
  });

  it("scrolls the message anchor into view and reports landed", () => {
    const el = document.createElement("div");
    el.id = "m-7";
    document.body.appendChild(el);
    const scrollIntoView = vi.fn();
    el.scrollIntoView = scrollIntoView as unknown as typeof el.scrollIntoView;
    expect(scrollMessageToTop("m-7")).toBe(true);
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(scrollIntoView.mock.calls[0][0]).toMatchObject({ block: "start", behavior: "smooth" });
  });

  it("honours prefers-reduced-motion with instant scrolling", () => {
    const el = document.createElement("div");
    el.id = "m-8";
    document.body.appendChild(el);
    const scrollIntoView = vi.fn();
    el.scrollIntoView = scrollIntoView as unknown as typeof el.scrollIntoView;
    vi.stubGlobal(
      "matchMedia",
      () => ({ matches: true }) as unknown as MediaQueryList,
    );
    expect(scrollMessageToTop("m-8")).toBe(true);
    expect(scrollIntoView.mock.calls[0][0]).toMatchObject({ behavior: "auto" });
  });

  it("returns false without a document (SSR safety)", () => {
    vi.stubGlobal("document", undefined);
    expect(scrollMessageToTop("m-9")).toBe(false);
  });
});
