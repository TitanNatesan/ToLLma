// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, createElement as h, type ReactElement } from "react";
import { createRoot, type Root } from "react-dom/client";

// Regression coverage for DEF-QA-02: the validation success toast used to sit
// on top of the wizard footer (Sileo viewport hardcodes z-index 50), so a
// quick click on Next hit the toast/backdrop and closed the dialog. The toast
// container now lives in a z-40 stacking context below the z-50 dialog.
const mocks = vi.hoisted(() => ({
  draftValidateProvider: vi.fn(),
  mapDiscoveredModels: vi.fn(),
  registerProvider: vi.fn(),
  updateProvider: vi.fn(),
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
  invalidateQueries: vi.fn(),
  setSelectedProviderId: vi.fn(),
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

vi.mock("@/components/ui", async () => {
  const primitives = await import("@/components/ui/primitives");
  const select = await import("@/components/ui/Select");
  const logo = await import("@/components/ui/ProviderLogo");
  return {
    ...primitives,
    Select: select.Select,
    ProviderLogo: logo.ProviderLogo,
  };
});

vi.mock("../CatalogBrowser", () => ({
  CatalogBrowserDialog: () => null,
}));

vi.mock("next/link", async () => {
  const react = await import("react");
  return {
    default: ({
      href,
      children,
      ...rest
    }: {
      href: string;
      children?: unknown;
      [key: string]: unknown;
    }) => react.createElement("a", { href, ...rest }, children as never),
  };
});

vi.mock("sileo", async () => {
  const react = await import("react");
  return {
    Toaster: () =>
      react.createElement("section", {
        "data-sileo-viewport": true,
        "data-position": "bottom-right",
      }),
    sileo: {},
  };
});

vi.mock("@/store/glass", () => ({
  useGlassStore: (selector: (state: { config: { notificationPosition: string } }) => unknown) =>
    selector({ config: { notificationPosition: "bottom-right" } }),
}));

vi.mock("@/store/chat", () => ({
  useChatStore: (selector: (state: { setSelectedProviderId: typeof mocks.setSelectedProviderId }) => unknown) =>
    selector({ setSelectedProviderId: mocks.setSelectedProviderId }),
}));

vi.mock("@tanstack/react-query", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@tanstack/react-query")>();
  return {
    ...actual,
    useQueryClient: () => ({ invalidateQueries: mocks.invalidateQueries }),
  };
});

vi.mock("@/hooks/useProviders", () => ({
  useProviders: () => ({ data: [] }),
  useProviderMutations: () => ({
    update: { mutateAsync: mocks.updateProvider },
  }),
}));

vi.mock("@/hooks/useOrgs", () => ({
  useOrgMutations: () => ({}),
}));

vi.mock("@/hooks/useCatalog", () => ({
  useConnectionTemplate: () => ({ data: null, isLoading: false }),
  useCatalogProviders: () => ({ data: undefined }),
  useCatalogStats: () => ({ data: undefined }),
}));

vi.mock("@/hooks/useGuardrails", () => ({
  useEffectiveGuardrails: () => ({ data: undefined, isPending: false }),
}));

vi.mock("@/services/catalog", () => ({
  templateCredentials: (_template: unknown, creds: Record<string, string>) => creds,
}));

vi.mock("@/services/orgs", () => ({
  createOrgProviderWithModels: vi.fn(),
}));

vi.mock("@/services/api", () => ({
  ApiError: class ApiError extends Error {
    status = 0;
    data: unknown = null;
  },
  draftValidateProvider: mocks.draftValidateProvider,
  mapDiscoveredModels: mocks.mapDiscoveredModels,
  registerProvider: mocks.registerProvider,
  lookupRepositoryModel: vi.fn(),
}));

import { ProviderWizardModal } from "../ProviderWizardModal";
import { Toaster } from "@/components/ui/GlassToaster";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const DRAFT_KEY = "tollma-wizard-draft";
const VALIDATION = {
  valid: true,
  message: "ok",
  latency_ms: 12.3,
  discovered: [
    {
      model_id: "gpt-4o",
      primary_endpoint: "chat_completions",
      endpoint_type: "chat_completions",
    },
  ],
};
const MAPPED = {
  mapped: [
    {
      model_id: "gpt-4o",
      match_type: "provider_specific",
      repository_model_key: null,
      suggested: { name: "GPT-4o", model_id: "gpt-4o" },
      repository_match: {},
    },
  ],
  match_stats: {},
};

let roots: Root[] = [];

function mount(node: ReactElement): HTMLDivElement {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  act(() => {
    root.render(node);
  });
  roots.push(root);
  return host;
}

function seedStep2Draft() {
  sessionStorage.setItem(
    DRAFT_KEY,
    JSON.stringify({
      name: "Acme",
      type: "OPENAI",
      description: "",
      creds: { api_key: "sk-seed" },
      step: 2,
    }),
  );
}

function byTestId<T extends Element = HTMLElement>(id: string): T | null {
  return document.body.querySelector<T>(`[data-testid="${id}"]`);
}

async function flush() {
  await act(async () => {
    await Promise.resolve();
  });
  await act(async () => {});
}

function zIndexFromClassName(el: Element): number | null {
  const match = String((el as HTMLElement).className).match(/\bz-(?:\[(\d+)\]|(\d+))\b/);
  if (!match) return null;
  return Number(match[1] ?? match[2]);
}

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
  document.body.innerHTML = "";
  mocks.draftValidateProvider.mockResolvedValue(VALIDATION);
  mocks.mapDiscoveredModels.mockResolvedValue(MAPPED);
});

afterEach(() => {
  for (const root of roots) {
    act(() => root.unmount());
  }
  roots = [];
  document.body.innerHTML = "";
  sessionStorage.clear();
});

describe("ProviderWizardModal step 2 toast overlap (DEF-QA-02)", () => {
  it("keeps the toast layer below the dialog and advances to step 3 on Next", async () => {
    seedStep2Draft();
    mount(h(Toaster, null));
    mount(h(ProviderWizardModal, { open: true, onClose: vi.fn() }));

    const viewport = document.body.querySelector('[data-sileo-viewport]')!;
    const toastLayer = viewport.parentElement!;
    const dialog = document.body.querySelector('[role="dialog"]')!;

    const toastZ = zIndexFromClassName(toastLayer);
    const dialogZ = zIndexFromClassName(dialog);
    expect(toastZ).not.toBeNull();
    expect(dialogZ).not.toBeNull();
    // Toast layer must sit below the dialog (z-40 < z-50) and not capture
    // pointer events over the wizard footer.
    expect(dialogZ!).toBeGreaterThan(toastZ!);
    expect(toastLayer.className).toContain("pointer-events-none");

    await act(async () => {
      byTestId<HTMLButtonElement>("wiz-validate")!.click();
    });
    await flush();

    expect(byTestId("wiz-validation-result")).not.toBeNull();
    expect(mocks.toastSuccess).toHaveBeenCalledWith(
      expect.stringContaining("Credentials valid"),
    );

    const next = byTestId<HTMLButtonElement>("wiz-next")!;
    expect(next.disabled).toBe(false);

    await act(async () => {
      next.click();
    });
    await flush();

    expect(byTestId("wizard-step-2")).toBeNull();
    expect(byTestId("wiz-selection-count")?.textContent).toContain("1 of 1 models selected");
    expect(mocks.mapDiscoveredModels).toHaveBeenCalledTimes(1);
    expect(mocks.mapDiscoveredModels).toHaveBeenCalledWith(
      expect.objectContaining({ model_ids: ["gpt-4o"] }),
    );

    // A stray repeat click on the old Next node must not re-run mapping or submit.
    await act(async () => {
      next.click();
    });
    await flush();
    expect(mocks.mapDiscoveredModels).toHaveBeenCalledTimes(1);
    expect(mocks.registerProvider).not.toHaveBeenCalled();

    // Validation stays bound to the wizard state when navigating back.
    await act(async () => {
      byTestId<HTMLButtonElement>("wiz-back")!.click();
    });
    expect(byTestId("wizard-step-2")).not.toBeNull();
    expect(byTestId("wiz-validation-result")).not.toBeNull();
    expect(byTestId<HTMLButtonElement>("wiz-next")!.disabled).toBe(false);
  });

  it("invalidates validation and disables Next when a validated credential is edited", async () => {
    seedStep2Draft();
    mount(h(ProviderWizardModal, { open: true, onClose: vi.fn() }));

    await act(async () => {
      byTestId<HTMLButtonElement>("wiz-validate")!.click();
    });
    await flush();
    expect(byTestId<HTMLButtonElement>("wiz-next")!.disabled).toBe(false);

    const input = byTestId<HTMLInputElement>("cred-api_key")!;
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setValue.call(input, "sk-changed");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });

    expect(byTestId("wiz-validation-result")).toBeNull();
    expect(byTestId<HTMLButtonElement>("wiz-next")!.disabled).toBe(true);
  });
});
