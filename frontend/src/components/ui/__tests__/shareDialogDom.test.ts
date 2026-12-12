// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ConversationShare } from "@/types";

type MutateOpts = { onSuccess?: () => void; onError?: (e: unknown) => void };

const mocks = vi.hoisted(() => ({
  shares: undefined as ConversationShare[] | undefined,
  sharePending: false,
  rotatePending: false,
  unsharePending: false,
  useShares: vi.fn((_id: string | null) => ({ data: mocks.shares })),
  shareMutate: vi.fn((_vars: unknown, _opts?: MutateOpts) => {}),
  unshareMutate: vi.fn((_id: unknown, _opts?: MutateOpts) => {}),
  rotateMutate: vi.fn((_id: unknown, _opts?: MutateOpts) => {}),
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
  toastApiError: vi.fn(),
}));

// Hook layer is the isolation boundary (batch-2 technique).
vi.mock("@/hooks/useConversationSearch", () => ({
  useShares: (id: string | null) => mocks.useShares(id),
  useIntelligenceMutations: () => ({
    share: { mutate: mocks.shareMutate, isPending: mocks.sharePending },
    unshare: { mutate: mocks.unshareMutate, isPending: mocks.unsharePending },
    rotate: { mutate: mocks.rotateMutate, isPending: mocks.rotatePending },
  }),
}));

vi.mock("@/lib/notify", () => ({
  toast: { success: mocks.toastSuccess, error: mocks.toastError },
}));

vi.mock("@/lib/errors", () => ({
  toastApiError: mocks.toastApiError,
}));

import { ShareDialog } from "../ShareDialog";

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

function share(overrides: Partial<ConversationShare>): ConversationShare {
  return {
    id: "s1",
    conversation_id: "c1",
    share_token: "tok123",
    share_url: "/share/tok123",
    is_public: true,
    expires_at: null,
    view_count: 3,
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as ConversationShare;
}

function renderDialog(props: { open: boolean; conversationId?: string | null; onOpenChange?: (o: boolean) => void }) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  act(() => {
    root!.render(
      h(QueryClientProvider, { client: qc }, h(ShareDialog, {
        open: props.open,
        conversationId: props.conversationId === undefined ? "c1" : props.conversationId,
        onOpenChange: props.onOpenChange ?? (() => {}),
      })),
    );
  });
  return host;
}

function byTestId<T extends HTMLElement>(id: string) {
  return document.body.querySelector<T>(`[data-testid="${id}"]`)!;
}

function click(el: HTMLElement) {
  act(() => {
    el.click();
  });
}

const dialogEl = () => document.body.querySelector('[data-testid="share-dialog"]')!;

beforeEach(() => {
  vi.clearAllMocks();
  mocks.shares = undefined;
  mocks.sharePending = false;
  mocks.rotatePending = false;
  mocks.unsharePending = false;
  // Default mutation behaviour: succeed via the per-call callbacks the
  // component passes (ShareDialog.tsx:91-94, 107-110, 157-163).
  mocks.shareMutate.mockImplementation((_v: unknown, opts?: MutateOpts) => opts?.onSuccess?.());
  mocks.unshareMutate.mockImplementation((_v: unknown, opts?: MutateOpts) => opts?.onSuccess?.());
  mocks.rotateMutate.mockImplementation((_v: unknown, opts?: MutateOpts) => opts?.onSuccess?.());
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  delete (document as unknown as Record<string, unknown>).execCommand;
  clipboardCleanup();
});

function clipboardCleanup() {
  // navigator.clipboard stub cleanup is handled by vi.unstubAllGlobals where
  // stubbed via vi.stubGlobal; direct defineProperty stubs are reset per-test.
  if (Object.prototype.hasOwnProperty.call(navigator, "clipboard")) {
    delete (navigator as unknown as Record<string, unknown>).clipboard;
  }
}

describe("FE-16 ShareDialog", () => {
  it("renders nothing while closed and does not query shares", () => {
    renderDialog({ open: false });
    expect(document.body.querySelector('[data-testid="share-dialog"]')).toBeNull();
    expect(mocks.useShares).toHaveBeenCalledWith(null);
  });

  it("renders the create flow with expiry options when no share is active", () => {
    mocks.shares = [];
    renderDialog({ open: true });
    const dialog = dialogEl();
    expect(dialog).not.toBeNull();
    expect(dialog.textContent).toContain("Share conversation");
    expect(dialog.textContent).toContain("Anyone with the link can read this conversation");
    expect(mocks.useShares).toHaveBeenCalledWith("c1");
    for (const id of ["share-expiry-never", "share-expiry-24-hours", "share-expiry-7-days", "share-expiry-30-days"]) {
      expect(document.body.querySelector(`[data-testid="${id}"]`)).not.toBeNull();
    }
    expect(byTestId<HTMLButtonElement>("share-create").textContent).toContain("Create share link");
    expect(document.body.querySelector('[data-testid="share-confirm"]')).toBeNull();
    expect(document.body.querySelector('[data-testid="share-link"]')).toBeNull();
  });

  it("disables create when there is no conversation id", () => {
    mocks.shares = [];
    renderDialog({ open: true, conversationId: null });
    expect(byTestId<HTMLButtonElement>("share-create").disabled).toBe(true);
  });

  it("gates minting behind the confirmation warning, then mints with the chosen expiry", () => {
    mocks.shares = [];
    renderDialog({ open: true });
    click(byTestId<HTMLButtonElement>("share-expiry-7-days"));
    expect(byTestId<HTMLButtonElement>("share-expiry-7-days").className).toContain("bg-tollma-50");
    click(byTestId<HTMLButtonElement>("share-create"));
    const confirm = byTestId("share-confirm");
    expect(confirm).not.toBeNull();
    expect(confirm.textContent).toContain("This link will expose your entire conversation");
    expect(mocks.shareMutate).not.toHaveBeenCalled();
    click(byTestId<HTMLButtonElement>("share-confirm-mint"));
    expect(mocks.shareMutate).toHaveBeenCalledTimes(1);
    expect(mocks.shareMutate.mock.calls[0]![0]).toEqual({ conversationId: "c1", expiresInHours: 24 * 7 });
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Share link created");
    // onSuccess clears the confirmation panel (ShareDialog.tsx:157-160).
    expect(document.body.querySelector('[data-testid="share-confirm"]')).toBeNull();
    expect(document.body.querySelector('[data-testid="share-create"]')).not.toBeNull();
  });

  it("cancels the confirmation without minting", () => {
    mocks.shares = [];
    renderDialog({ open: true });
    click(byTestId<HTMLButtonElement>("share-create"));
    expect(document.body.querySelector('[data-testid="share-confirm"]')).not.toBeNull();
    click(byTestId<HTMLButtonElement>("share-confirm-cancel"));
    expect(mocks.shareMutate).not.toHaveBeenCalled();
    expect(document.body.querySelector('[data-testid="share-confirm"]')).toBeNull();
    expect(document.body.querySelector('[data-testid="share-create"]')).not.toBeNull();
  });

  it("surfaces a mint failure via toastApiError and keeps the warning visible", () => {
    mocks.shares = [];
    const err = new Error("boom");
    mocks.shareMutate.mockImplementation((_v: unknown, opts?: MutateOpts) => opts?.onError?.(err));
    renderDialog({ open: true });
    click(byTestId<HTMLButtonElement>("share-create"));
    click(byTestId<HTMLButtonElement>("share-confirm-mint"));
    expect(mocks.toastApiError).toHaveBeenCalledWith(err, { title: "Could not create link" });
    expect(document.body.querySelector('[data-testid="share-confirm"]')).not.toBeNull();
  });

  it("renders the active share link with views and no-expiry copy", () => {
    mocks.shares = [share({})];
    renderDialog({ open: true });
    expect(byTestId("share-link").textContent).toBe(`${window.location.origin}/share/tok123`);
    expect(byTestId("share-views").textContent).toBe("3 views");
    expect(document.body.textContent).toContain("No expiry");
    expect(document.body.querySelector('[data-testid="share-create"]')).toBeNull();
    expect(byTestId<HTMLButtonElement>("share-rotate").textContent).toContain("Regenerate link");
    expect(byTestId<HTMLButtonElement>("share-disable").textContent).toContain("Disable");
  });

  it("shows the expiry date when the active share expires", () => {
    mocks.shares = [share({ expires_at: "2026-02-01T00:00:00Z" })];
    renderDialog({ open: true });
    expect(document.body.textContent).toContain("Expires");
    expect(document.body.textContent).not.toContain("No expiry");
  });

  it("copies the share link via the clipboard and toasts success", async () => {
    mocks.shares = [share({})];
    const writeText = vi.fn(async (_t: string) => {});
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderDialog({ open: true });
    await act(async () => {
      byTestId<HTMLButtonElement>("share-copy").click();
    });
    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/share/tok123`);
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Share link copied");
    expect(mocks.toastError).not.toHaveBeenCalled();
  });

  it("toasts the manual-copy hint when copying fails", async () => {
    mocks.shares = [share({})];
    const writeText = vi.fn(async (_t: string) => {
      throw new Error("denied");
    });
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    (document as unknown as Record<string, unknown>).execCommand = vi.fn(() => false);
    renderDialog({ open: true });
    await act(async () => {
      byTestId<HTMLButtonElement>("share-copy").click();
    });
    expect(mocks.toastError).toHaveBeenCalledWith("Could not copy the link", {
      description: "Select the link text manually to copy it.",
    });
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
  });

  it("regenerates the link via rotate and toasts success", () => {
    mocks.shares = [share({})];
    renderDialog({ open: true });
    click(byTestId<HTMLButtonElement>("share-rotate"));
    expect(mocks.rotateMutate).toHaveBeenCalledTimes(1);
    expect(mocks.rotateMutate.mock.calls[0]![0]).toBe("s1");
    expect(mocks.toastSuccess).toHaveBeenCalledWith("New link generated");
  });

  it("surfaces a rotate failure via toastApiError", () => {
    mocks.shares = [share({})];
    const err = new Error("nope");
    mocks.rotateMutate.mockImplementation((_v: unknown, opts?: MutateOpts) => opts?.onError?.(err));
    renderDialog({ open: true });
    click(byTestId<HTMLButtonElement>("share-rotate"));
    expect(mocks.toastApiError).toHaveBeenCalledWith(err, { title: "Could not regenerate link" });
  });

  it("disables sharing via unshare and toasts success", () => {
    mocks.shares = [share({})];
    renderDialog({ open: true });
    click(byTestId<HTMLButtonElement>("share-disable"));
    expect(mocks.unshareMutate).toHaveBeenCalledTimes(1);
    expect(mocks.unshareMutate.mock.calls[0]![0]).toBe("s1");
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Sharing disabled");
  });

  it("disables rotate/disable while their mutations are pending", () => {
    mocks.shares = [share({})];
    mocks.rotatePending = true;
    mocks.unsharePending = true;
    renderDialog({ open: true });
    expect(byTestId<HTMLButtonElement>("share-rotate").disabled).toBe(true);
    expect(byTestId<HTMLButtonElement>("share-disable").disabled).toBe(true);
  });

  it("resets the confirmation state when the dialog closes via Escape", () => {
    mocks.shares = [];
    const onOpenChange = vi.fn();
    renderDialog({ open: true, onOpenChange });
    click(byTestId<HTMLButtonElement>("share-create"));
    expect(document.body.querySelector('[data-testid="share-confirm"]')).not.toBeNull();
    act(() => {
      dialogEl().dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    });
    expect(onOpenChange).toHaveBeenCalledWith(false);
    // handleOpenChange clears confirming (ShareDialog.tsx:38-44).
    expect(document.body.querySelector('[data-testid="share-confirm"]')).toBeNull();
    expect(document.body.querySelector('[data-testid="share-create"]')).not.toBeNull();
  });
});
