// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ShortcutsOverlay } from "../ShortcutsOverlay";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// jsdom has no ResizeObserver, which cmdk (Command.List) constructs on mount.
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

function renderOverlay(open: boolean, onClose = () => {}) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(ShortcutsOverlay, { open, onClose }));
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

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("FE-16 ShortcutsOverlay", () => {
  it("renders nothing while closed", () => {
    renderOverlay(false);
    expect(document.body.querySelector('[data-testid="shortcuts-overlay"]')).toBeNull();
  });

  it("renders grouped shortcuts with labels and key chips when open", () => {
    renderOverlay(true);
    const overlay = document.body.querySelector('[data-testid="shortcuts-overlay"]')!;
    expect(overlay).not.toBeNull();
    expect(document.body.querySelector('[data-testid="shortcuts-input"]')).not.toBeNull();
    // One row per registry entry, in shortcut-<id> testid form.
    expect(document.body.querySelector('[data-testid="shortcut-new_chat"]')!.textContent).toContain("New chat");
    expect(document.body.querySelector('[data-testid="shortcut-command_palette"]')!.textContent).toContain("Open command palette");
    expect(document.body.querySelector('[data-testid="shortcut-search_conversations"]')).not.toBeNull();
    // displayKeys maps Ctrl -> Ctrl/⌘ on the chips.
    expect(overlay.textContent).toContain("Ctrl/⌘+K");
    // Group headings from the registry grouping.
    expect(overlay.textContent).toContain("Chat");
    expect(overlay.textContent).toContain("Navigation");
  });

  it("filters rows by the search input and shows the empty state on no match", () => {
    renderOverlay(true);
    const input = document.body.querySelector<HTMLInputElement>(
      '[data-testid="shortcuts-input"]',
    )!;
    setInputValue(input, "zzzznope");
    const empty = [...document.body.querySelectorAll("*")].find(
      (el) => el.textContent === "No shortcuts found.",
    )!;
    expect(empty).toBeDefined();
    expect(empty.hasAttribute("hidden")).toBe(false);
    // cmdk unmounts filtered-out rows entirely.
    expect(document.body.querySelector('[data-testid="shortcut-new_chat"]')).toBeNull();
    // A matching query keeps only the matching rows mounted.
    setInputValue(input, "palette");
    expect(document.body.querySelector('[data-testid="shortcut-command_palette"]')).not.toBeNull();
    expect(document.body.querySelector('[data-testid="shortcut-new_chat"]')).toBeNull();
  });

  it("closes via Escape", () => {
    const onClose = vi.fn();
    renderOverlay(true, onClose);
    act(() => {
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
