// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { CapabilityBadge } from "../CapabilityBadge";
import { TooltipProvider } from "../primitives";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function renderBadge(props: Record<string, unknown>) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(TooltipProvider, null, h(CapabilityBadge, props as never)));
  });
  return host;
}

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("FE-16 CapabilityBadge", () => {
  it("renders the full label with an icon for a known capability", () => {
    const scope = renderBadge({ capability: "supports_reasoning" });
    expect(scope.textContent).toContain("Reasoning");
    expect(scope.querySelector("svg")).not.toBeNull();
  });

  it("renders the short label in compact mode", () => {
    const scope = renderBadge({ capability: "supports_tool_calling", compact: true });
    expect(scope.textContent).toContain("Tools");
    expect(scope.textContent).not.toContain("Tool Calling");
  });

  it("renders icon-only when the label is hidden", () => {
    const scope = renderBadge({ capability: "supports_vision", showLabel: false });
    expect(scope.querySelector("svg")).not.toBeNull();
    expect(scope.textContent).not.toContain("Vision");
  });

  it("falls back to the raw capability key with no icon for unknown keys", () => {
    const scope = renderBadge({ capability: "supports_teleportation" });
    expect(scope.textContent).toContain("supports_teleportation");
    expect(scope.querySelector("svg")).toBeNull();
  });

  it("passes a custom className through to the badge", () => {
    const scope = renderBadge({ capability: "supports_text", className: "cap-marker" });
    expect(scope.querySelector(".cap-marker")).not.toBeNull();
    expect(scope.textContent).toContain("Text");
  });
});
