// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { Logo, ToLLmaMark } from "../Logo";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function renderLogo(el: React.ReactElement) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(el);
  });
  return host;
}

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("FE-16 Logo", () => {
  it("renders the light/dark mark pair with the wordmark by default", () => {
    const scope = renderLogo(h(Logo, {}));
    const imgs = [...scope.querySelectorAll("img")];
    expect(imgs).toHaveLength(2);
    expect(imgs[0].getAttribute("src")).toContain("tollma-light");
    expect(imgs[0].getAttribute("alt")).toBe("ToLLma logo");
    expect(imgs[1].getAttribute("src")).toContain("tollma-dark");
    expect(imgs[1].getAttribute("alt")).toBe("");
    expect(scope.textContent).toContain("ToLLma");
  });

  it("hides the wordmark when hideText is set", () => {
    const scope = renderLogo(h(Logo, { hideText: true }));
    expect(scope.querySelectorAll("img")).toHaveLength(2);
    expect(scope.textContent).not.toContain("ToLLma");
  });

  it("sizes the mark box from the size prop", () => {
    const small = renderLogo(h(ToLLmaMark, { size: "sm" }));
    expect(small.firstElementChild!.className).toContain("size-6");
    if (root) act(() => root!.unmount());
    document.body.innerHTML = "";
    const large = renderLogo(h(ToLLmaMark, { size: "lg" }));
    expect(large.firstElementChild!.className).toContain("size-8");
  });
});
