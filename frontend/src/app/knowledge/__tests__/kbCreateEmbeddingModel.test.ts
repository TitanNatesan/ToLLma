// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h, type ReactElement } from "react";
import { createRoot, type Root } from "react-dom/client";

const mocks = vi.hoisted(() => ({
  createMutateAsync: vi.fn(),
  removeMutateAsync: vi.fn(),
  useEmbeddingModels: vi.fn(),
  useEmbeddingDefault: vi.fn(),
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/lib/notify", () => ({
  toast: {
    success: mocks.toastSuccess,
    error: mocks.toastError,
    warning: vi.fn(),
    info: vi.fn(),
    loading: vi.fn(),
    promise: vi.fn(),
    dismiss: vi.fn(),
  },
}));

vi.mock("@/lib/errors", () => ({
  parseApiError: (e: unknown) => ({ message: e instanceof Error ? e.message : "error" }),
  toastApiError: mocks.toastError,
}));

vi.mock("@/hooks/useOrgs", () => ({
  useOrgs: () => ({ data: [], isPending: false }),
}));

vi.mock("@/hooks/useKnowledge", () => ({
  useKbs: () => ({ data: { items: [] }, isPending: false, error: null, refetch: vi.fn() }),
  useKbMutations: () => ({
    create: { mutateAsync: mocks.createMutateAsync },
    remove: { mutateAsync: mocks.removeMutateAsync },
  }),
}));

vi.mock("@/hooks/useProviderCapabilities", () => ({
  useEmbeddingModels: mocks.useEmbeddingModels,
  useEmbeddingDefault: mocks.useEmbeddingDefault,
}));

vi.mock("@/app/api-keys/components/ConfirmDialog", () => ({
  ConfirmDialog: () => null,
}));

if (typeof Element.prototype.scrollIntoView !== "function") {
  Element.prototype.scrollIntoView = () => {};
}

import KnowledgePage from "../page";
import type { EmbeddingModel } from "@/services/providerCapabilities";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const MODEL_A = {
  id: "11111111-1111-4111-8111-111111111111",
  model_key: "baai-bge-small-en-v1.5",
  provider: "local",
  is_active: true,
  status: "active",
  dimensions: 384,
} as unknown as EmbeddingModel;

const MODEL_B = {
  id: "22222222-2222-4222-8222-222222222222",
  model_key: "openai-text-embedding-3-small",
  provider: "openai",
  is_active: true,
  status: "active",
  dimensions: 1536,
} as unknown as EmbeddingModel;

let root: Root | null = null;

function render(node: ReactElement) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => {
    root!.render(node);
  });
  return host;
}

async function flush() {
  await act(async () => {
    await Promise.resolve();
  });
  await act(async () => {});
}

function byTestId<T extends Element = HTMLElement>(id: string): T | null {
  return document.body.querySelector<T>(`[data-testid="${id}"]`);
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.createMutateAsync.mockResolvedValue(undefined);
  mocks.useEmbeddingModels.mockReturnValue({ data: [MODEL_A, MODEL_B], isPending: false });
  mocks.useEmbeddingDefault.mockReturnValue({ data: MODEL_B, isPending: false });
});

afterEach(() => {
  if (root) act(() => root!.unmount());
  root = null;
  document.body.innerHTML = "";
});

describe("KB create dialog embedding model picker (DEF-QA-05)", () => {
  it("selects the platform default embedding model and submits its id", async () => {
    render(h(KnowledgePage, null));
    act(() => {
      byTestId<HTMLButtonElement>("kb-new")!.click();
    });
    await flush();

    const trigger = byTestId<HTMLButtonElement>("kb-embedding-model");
    expect(trigger).not.toBeNull();
    expect(trigger!.textContent).toContain(MODEL_B.model_key);
    expect(trigger!.textContent).toContain(MODEL_B.provider);

    act(() => {
      trigger!.click();
    });
    await flush();
    const optionTexts = [...document.body.querySelectorAll('[role="option"]')].map(
      (el) => el.textContent,
    );
    expect(optionTexts.some((t) => t?.includes(MODEL_A.model_key))).toBe(true);
    expect(optionTexts.some((t) => t?.includes(MODEL_B.model_key))).toBe(true);

    setInputValue(byTestId<HTMLInputElement>("kb-name")!, "support-docs");
    act(() => {
      byTestId<HTMLButtonElement>("kb-create-submit")!.click();
    });
    await flush();

    expect(mocks.createMutateAsync).toHaveBeenCalledWith({
      name: "support-docs",
      embedding_model_id: MODEL_B.id,
      owner_org_id: null,
    });
  });

  it("shows an admin-register notice and disables Create when the registry is empty", async () => {
    mocks.useEmbeddingModels.mockReturnValue({ data: [], isPending: false });
    mocks.useEmbeddingDefault.mockReturnValue({ data: null, isPending: false });

    render(h(KnowledgePage, null));
    act(() => {
      byTestId<HTMLButtonElement>("kb-new")!.click();
    });
    await flush();

    expect(byTestId("kb-embedding-model")).toBeNull();
    const notice = byTestId("kb-embedding-empty");
    expect(notice).not.toBeNull();
    expect(notice!.textContent).toMatch(/administrator/i);
    expect(notice!.textContent).toMatch(/register/i);

    setInputValue(byTestId<HTMLInputElement>("kb-name")!, "support-docs");
    expect(byTestId<HTMLButtonElement>("kb-create-submit")!.disabled).toBe(true);
  });

  it("shows an unservable notice and disables Create when no model is active and verified", async () => {
    const inactive = {
      ...MODEL_A,
      id: "33333333-3333-4333-8333-333333333333",
      is_active: false,
    } as unknown as EmbeddingModel;
    const unverified = {
      ...MODEL_B,
      id: "44444444-4444-4444-8444-444444444444",
      dimensions: null,
    } as unknown as EmbeddingModel;
    mocks.useEmbeddingModels.mockReturnValue({ data: [inactive, unverified], isPending: false });
    mocks.useEmbeddingDefault.mockReturnValue({ data: null, isPending: false });

    render(h(KnowledgePage, null));
    act(() => {
      byTestId<HTMLButtonElement>("kb-new")!.click();
    });
    await flush();

    const notice = byTestId("kb-embedding-unservable");
    expect(notice).not.toBeNull();
    expect(notice!.textContent).toMatch(/active/i);
    expect(notice!.textContent).toMatch(/verified/i);
    expect(byTestId("kb-embedding-empty")).toBeNull();
    expect(byTestId("kb-embedding-error")).toBeNull();
    expect(byTestId("kb-embedding-model")).toBeNull();

    setInputValue(byTestId<HTMLInputElement>("kb-name")!, "support-docs");
    expect(byTestId<HTMLButtonElement>("kb-create-submit")!.disabled).toBe(true);
  });

  it("falls back to the first servable model when the platform default is inactive", async () => {
    const inactiveDefault = { ...MODEL_B, is_active: false } as unknown as EmbeddingModel;
    mocks.useEmbeddingModels.mockReturnValue({ data: [inactiveDefault, MODEL_A], isPending: false });
    mocks.useEmbeddingDefault.mockReturnValue({ data: inactiveDefault, isPending: false });

    render(h(KnowledgePage, null));
    act(() => {
      byTestId<HTMLButtonElement>("kb-new")!.click();
    });
    await flush();

    const trigger = byTestId<HTMLButtonElement>("kb-embedding-model");
    expect(trigger).not.toBeNull();
    expect(trigger!.textContent).toContain(MODEL_A.model_key);

    act(() => {
      trigger!.click();
    });
    await flush();
    const options = [...document.body.querySelectorAll<HTMLButtonElement>('[role="option"]')];
    const inactiveOption = options.find((el) => el.textContent?.includes(MODEL_B.model_key));
    expect(inactiveOption).toBeDefined();
    expect(inactiveOption!.disabled).toBe(true);
    expect(inactiveOption!.textContent).toContain("inactive");

    setInputValue(byTestId<HTMLInputElement>("kb-name")!, "support-docs");
    act(() => {
      byTestId<HTMLButtonElement>("kb-create-submit")!.click();
    });
    await flush();

    expect(mocks.createMutateAsync).toHaveBeenCalledWith({
      name: "support-docs",
      embedding_model_id: MODEL_A.id,
      owner_org_id: null,
    });
  });

  it("shows an error notice instead of the empty notice when the registry query fails", async () => {
    mocks.useEmbeddingModels.mockReturnValue({
      data: undefined,
      isPending: false,
      isError: true,
    });
    mocks.useEmbeddingDefault.mockReturnValue({ data: null, isPending: false, isError: false });

    render(h(KnowledgePage, null));
    act(() => {
      byTestId<HTMLButtonElement>("kb-new")!.click();
    });
    await flush();

    const notice = byTestId("kb-embedding-error");
    expect(notice).not.toBeNull();
    expect(notice!.textContent).toMatch(/could not load embedding models/i);
    expect(byTestId("kb-embedding-empty")).toBeNull();
    expect(byTestId("kb-embedding-model")).toBeNull();

    setInputValue(byTestId<HTMLInputElement>("kb-name")!, "support-docs");
    expect(byTestId<HTMLButtonElement>("kb-create-submit")!.disabled).toBe(true);
  });
});
