// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { SectionHeader } from "../SectionHeader";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function renderHeader(props: Record<string, unknown>) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(SectionHeader, props as never));
  });
  return host;
}

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("FE-16 SectionHeader", () => {
  it("renders title, description, badge and action in the default tone", () => {
    const scope = renderHeader({
      title: "Usage",
      description: "Last 30 days",
      badge: h("span", { "data-testid": "sh-badge" }, "New"),
      action: h("button", { "data-testid": "sh-action" }, "Export"),
    });
    const heading = scope.querySelector("h2")!;
    expect(heading.textContent).toBe("Usage");
    expect(heading.className).not.toContain("uppercase");
    expect(scope.textContent).toContain("Last 30 days");
    expect(scope.querySelector('[data-testid="sh-badge"]')!.textContent).toBe("New");
    expect(scope.querySelector('[data-testid="sh-action"]')!.textContent).toBe("Export");
  });

  it("uses the small uppercase label tone when tone=label", () => {
    const scope = renderHeader({ title: "Audit", tone: "label" });
    expect(scope.querySelector("h2")!.className).toContain("uppercase");
    expect(scope.querySelector("h2")!.className).toContain("text-[11px]");
  });

  it("omits description and action slots when absent", () => {
    const scope = renderHeader({ title: "Bare" });
    expect(scope.querySelector("h2")!.textContent).toBe("Bare");
    expect(scope.querySelector("p")).toBeNull();
    expect(scope.querySelector("button")).toBeNull();
  });
});
