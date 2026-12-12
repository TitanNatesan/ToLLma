// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { PageHeader } from "../PageHeader";
import { useChatStore } from "@/store/chat";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function renderHeader(props: Record<string, unknown>) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(PageHeader, props as never));
  });
  return host;
}

beforeEach(() => {
  useChatStore.setState({ leftSidebarOpen: false });
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  useChatStore.setState({ leftSidebarOpen: false });
  vi.unstubAllGlobals();
});

describe("FE-16 PageHeader", () => {
  it("renders title, subtitle, badges and actions", () => {
    const scope = renderHeader({
      title: "Providers",
      subtitle: "Registered gateways",
      badges: h("span", { "data-testid": "ph-badge" }, "3"),
      actions: h("button", { "data-testid": "ph-action" }, "Add"),
    });
    expect(scope.querySelector("h1")!.textContent).toBe("Providers");
    expect(scope.textContent).toContain("Registered gateways");
    expect(scope.querySelector('[data-testid="ph-badge"]')!.textContent).toBe("3");
    expect(scope.querySelector('[data-testid="ph-action"]')!.textContent).toBe("Add");
  });

  it("opens the left sidebar from the menu button", () => {
    const scope = renderHeader({ title: "Chat" });
    const menu = scope.querySelector('[data-testid="page-header-menu"]') as HTMLButtonElement;
    expect(menu.getAttribute("aria-label")).toBe("Open sidebar");
    act(() => {
      menu.click();
    });
    expect(useChatStore.getState().leftSidebarOpen).toBe(true);
  });

  it("hides the menu button on bare public pages", () => {
    const scope = renderHeader({ title: "Docs", hideMenu: true });
    expect(scope.querySelector('[data-testid="page-header-menu"]')).toBeNull();
    expect(scope.querySelector("h1")!.textContent).toBe("Docs");
  });

  it("pins the header when sticky is set", () => {
    const scope = renderHeader({ title: "Admin", sticky: true });
    const rootEl = scope.firstElementChild!;
    expect(rootEl.className).toContain("sticky");
  });
});
