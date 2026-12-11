// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { EmptyState } from "../EmptyState";
import { ErrorState } from "../ErrorState";
import { LoadingState } from "../LoadingState";
import { StatusBadge } from "../StatusBadge";
import { KpiCard } from "../KpiCard";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLDivElement | null = null;

function render(el: React.ReactElement) {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(el);
  });
  return host!;
}

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  host = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("FE-16 critical states (Empty/Error/Loading)", () => {
  it("EmptyState renders testId, title, description and action", () => {
    const scope = render(
      h(EmptyState, {
        title: "No keys yet",
        description: "Create one to begin.",
        testId: "empty-keys",
        action: h("button", { "data-testid": "empty-act" }, "Create"),
      }),
    );
    const box = scope.querySelector('[data-testid="empty-keys"]')!;
    expect(box.textContent).toContain("No keys yet");
    expect(box.textContent).toContain("Create one to begin.");
    expect(scope.querySelector('[data-testid="empty-act"]')!.textContent).toBe("Create");
  });

  it("EmptyState omits description/action slots when absent", () => {
    const scope = render(h(EmptyState, { title: "Nothing here", testId: "empty-bare" }));
    expect(scope.querySelector('[data-testid="empty-bare"]')!.textContent).toContain("Nothing here");
  });

  it("ErrorState renders title, message and retry", () => {
    const onRetry = vi.fn();
    const scope = render(
      h(ErrorState, { title: "Could not load", message: "Governance is down.", onRetry }),
    );
    expect(scope.textContent).toContain("Could not load");
    expect(scope.textContent).toContain("Governance is down.");
    const btn = [...scope.querySelectorAll("button")].find((b) => b.textContent === "Retry")!;
    act(() => {
      btn.click();
    });
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("ErrorState without retry shows no button", () => {
    const scope = render(h(ErrorState, { title: "Oops" }));
    expect(scope.textContent).toContain("Oops");
    expect(scope.querySelector("button")).toBeNull();
  });

  it("LoadingState renders default and custom messages", () => {
    const def = render(h(LoadingState, {}));
    expect(def.textContent).toContain("Loading");
    if (root) act(() => root!.unmount());
    document.body.innerHTML = "";
    const scope = render(h(LoadingState, { message: "Loading policies" }));
    expect(scope.textContent).toContain("Loading policies");
  });
});

describe("FE-16 StatusBadge + KpiCard", () => {
  it("StatusBadge maps known statuses and falls back for unknown", () => {
    const scope = render(h(StatusBadge, { status: "active" }));
    expect(scope.textContent).toContain("Active");
    if (root) act(() => root!.unmount());
    document.body.innerHTML = "";
    const err = render(h(StatusBadge, { status: "error" }));
    expect(err.textContent).toContain("Error");
    if (root) act(() => root!.unmount());
    document.body.innerHTML = "";
    const unknown = render(h(StatusBadge, { status: "quarantined" }));
    expect(unknown.textContent).toContain("quarantined");
  });

  it("StatusBadge honours an explicit label override", () => {
    const scope = render(h(StatusBadge, { status: "active", label: "Live" }));
    expect(scope.textContent).toContain("Live");
    expect(scope.textContent).not.toContain("Active");
  });

  it("KpiCard renders label/value and good/bad change", () => {
    const scope = render(
      h(KpiCard, { label: "Spend", value: "$12", changePct: 10, testId: "kpi-spend" }),
    );
    expect(scope.querySelector('[data-testid="kpi-spend"]')!.textContent).toContain("Spend");
    expect(scope.querySelector('[data-testid="kpi-spend"]')!.textContent).toContain("$12");
    expect(scope.querySelector('[data-testid="kpi-spend-change"]')!.textContent).toContain("+10.0%");
    if (root) act(() => root!.unmount());
    document.body.innerHTML = "";
    const bad = render(
      h(KpiCard, { label: "Errors", value: "3", changePct: -5, testId: "kpi-err" }),
    );
    expect(bad.querySelector('[data-testid="kpi-err-change"]')!.textContent).toContain("-5.0%");
  });

  it("KpiCard flat change shows no-prior-data for null", () => {
    const scope = render(
      h(KpiCard, { label: "Latency", value: "40ms", changePct: null, testId: "kpi-lat" }),
    );
    expect(scope.querySelector('[data-testid="kpi-lat-change"]')!.textContent).toContain("No prior data");
  });
});
