// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ConfirmDialog } from "../ConfirmDialog";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLDivElement | null = null;

function renderDialog(props: Record<string, unknown>) {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(h(ConfirmDialog, props as never));
  });
  return document.body.querySelector('[data-testid="confirm-dialog"]')!;
}

function confirmButton() {
  return document.body.querySelector('[data-testid="confirm-dialog-action"]') as HTMLButtonElement;
}

function cancelButton() {
  return [...document.body.querySelectorAll("button")].find((b) => b.textContent === "Cancel")!;
}

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  host = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

const BASE = {
  open: true,
  title: "Delete key?",
  description: "This cannot be undone.",
  confirmLabel: "Delete",
  onClose: () => {},
};

describe("ConfirmDialog dialog behavior (FE-11 shared dialog)", () => {
  it("renders with default testids, title and labels", () => {
    const dialog = renderDialog({ ...BASE, onConfirm: () => {} });
    expect(dialog.textContent).toContain("Delete key?");
    expect(confirmButton().textContent).toContain("Delete");
    expect(cancelButton().textContent).toBe("Cancel");
  });

  it("pins custom testids when provided", () => {
    renderDialog({
      ...BASE,
      onConfirm: () => {},
      testId: "x-dialog",
      confirmTestId: "x-go",
    });
    expect(document.body.querySelector('[data-testid="x-dialog"]')).not.toBeNull();
    expect(document.body.querySelector('[data-testid="x-go"]')).not.toBeNull();
    expect(document.body.querySelector('[data-testid="confirm-dialog"]')).toBeNull();
  });

  it("auto-closes on successful confirm", async () => {
    const onClose = vi.fn();
    renderDialog({ ...BASE, onClose, onConfirm: async () => {} });
    await act(async () => {
      confirmButton().click();
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("disables both buttons while working and blocks Escape-close", async () => {
    const onClose = vi.fn();
    let release!: () => void;
    renderDialog({
      ...BASE,
      onClose,
      onConfirm: () => new Promise<void>((r) => (release = r)),
    });
    act(() => {
      confirmButton().click();
    });
    expect(confirmButton().disabled).toBe(true);
    expect(cancelButton().disabled).toBe(true);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(onClose).not.toHaveBeenCalled();
    await act(async () => {
      release();
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("honours an external busy flag", () => {
    renderDialog({ ...BASE, busy: true, onConfirm: () => {} });
    expect(confirmButton().disabled).toBe(true);
    expect(cancelButton().disabled).toBe(true);
  });

  it("shows the inline error and stays open on confirm failure", async () => {
    const onClose = vi.fn();
    renderDialog({
      ...BASE,
      onClose,
      onConfirm: async () => {
        throw new Error("Key is still in use.");
      },
    });
    await act(async () => {
      confirmButton().click();
    });
    expect(document.body.textContent).toContain("Key is still in use.");
    expect(onClose).not.toHaveBeenCalled();
    expect(confirmButton().disabled).toBe(false);
  });

  it("shows the destructive guard icon only when destructive", () => {
    const dialog = renderDialog({ ...BASE, onConfirm: () => {} });
    expect(dialog.querySelector("svg")).toBeNull();
    if (root) act(() => root!.unmount());
    document.body.innerHTML = "";
    const destructive = renderDialog({ ...BASE, destructive: true, onConfirm: () => {} });
    expect(destructive.querySelector("svg")).not.toBeNull();
  });
});
