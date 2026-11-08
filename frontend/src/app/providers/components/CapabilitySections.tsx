"use client";

import { useState } from "react";
import { Braces, ScanText } from "lucide-react";
import { Badge, Button, EmptyState, Input, LoadingState, Select } from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useAuthStore } from "@/store/auth";
import type { Provider } from "@/types";
import {
  useEmbeddingDefault,
  useEmbeddingModels,
  useTestEmbedding,
} from "@/hooks/useProviderCapabilities";
import {
  DEFAULT_PROBE_TEXT,
  MAX_PROBE_CHARS,
  deploymentRefStatus,
  type EmbeddingModel,
} from "@/services/providerCapabilities";

function ScopeBadge({ isOrg, orgName }: { isOrg: boolean; orgName?: string | null }) {
  return isOrg ? (
    <Badge variant="secondary" className="text-[10px]" title="Organization providers are shared with every member">
      {orgName ?? "Organization"}
    </Badge>
  ) : (
    <Badge variant="secondary" className="text-[10px]" title="Personal providers are visible only to you">
      Personal
    </Badge>
  );
}

function SectionShell({
  icon: Icon,
  title,
  scope,
  testId,
  children,
}: {
  icon: typeof Braces;
  title: string;
  scope: React.ReactNode;
  testId: string;
  children: React.ReactNode;
}) {
  return (
    <div
      className="rounded-lg border border-zinc-200 bg-zinc-50/50 p-3.5 dark:border-zinc-800 dark:bg-zinc-900/30"
      data-testid={testId}
    >
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Icon aria-hidden="true" className="size-3.5 text-zinc-500" />
        <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400">{title}</span>
        {scope}
      </div>
      {children}
    </div>
  );
}

function RetryError({ error, onRetry, testId }: { error: unknown; onRetry: () => void; testId: string }) {
  return (
    <p className="text-xs text-red-600 dark:text-red-400" data-testid={testId}>
      {parseApiError(error).message}{" "}
      <button type="button" className="rounded-sm underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-tollma-500/60" onClick={onRetry}>
        Retry
      </button>
    </p>
  );
}

/** Platform embedding registry: default summary, model picker, and the
 *  session-authed test probe. The registry is platform-global (no
 *  per-provider assignment route exists); any active user may probe.
 *  Deployment refs never render — presence badge only. */
export function EmbeddingSection({
  provider,
  isOrg,
  orgName,
}: {
  provider: Provider;
  isOrg: boolean;
  orgName?: string | null;
}) {
  const modelsQuery = useEmbeddingModels(true);
  const defaultQuery = useEmbeddingDefault(true);
  const list = modelsQuery.data ?? null;
  const error = modelsQuery.error ?? defaultQuery.error;

  function retry() {
    void modelsQuery.refetch();
    void defaultQuery.refetch();
  }

  return (
    <SectionShell icon={Braces} title="Embedding" scope={<ScopeBadge isOrg={isOrg} orgName={orgName} />} testId={`embedding-section-${provider.id}`}>
      {modelsQuery.isPending || defaultQuery.isPending ? (
        <LoadingState message="Loading embedding models…" className="py-4" />
      ) : error ? (
        <RetryError error={error} onRetry={retry} testId={`embedding-error-${provider.id}`} />
      ) : !list || list.length === 0 ? (
        <EmptyState
          title="No embedding models registered"
          description="The platform embedding registry is empty — register a row via POST /api/v1/embedding-models first."
          testId={`embedding-unavailable-${provider.id}`}
        />
      ) : (
        <EmbeddingProbeForm
          providerId={provider.id}
          models={list}
          defaultModel={defaultQuery.data ?? null}
        />
      )}
    </SectionShell>
  );
}

// Selection derives during render (no effect sync): explicit pick wins,
// then the platform default, then the first active row. Background refetches
// never steal the open dropdown or focus.
function EmbeddingProbeForm({
  providerId,
  models,
  defaultModel,
}: {
  providerId: string;
  models: EmbeddingModel[];
  defaultModel: EmbeddingModel | null;
}) {
  const probe = useTestEmbedding();
  const [pickedKey, setPickedKey] = useState<string | null>(null);
  const [text, setText] = useState(DEFAULT_PROBE_TEXT);

  const activeKey =
    pickedKey ?? defaultModel?.model_key ?? models.find((m) => m.is_active)?.model_key ?? models[0]?.model_key ?? null;
  const active = models.find((m) => m.model_key === activeKey) ?? null;
  const result = probe.data?.model_key === activeKey ? probe.data : null;

  function runTest() {
    const input = text.trim();
    if (!activeKey || !input) return;
    probe.mutate(
      { modelKey: activeKey, text: input.slice(0, MAX_PROBE_CHARS) },
      {
        onSuccess: (r) =>
          toast.success(`Embedding OK — ${r.dims} dims in ${Math.round(r.latency_ms)}ms.`, {
            description: r.model_key,
          }),
        onError: (e) => toastApiError(e, { title: "Embedding test failed" }),
      },
    );
  }

  return (
    <div className="flex flex-col gap-2.5">
      <p className="text-[11px] text-zinc-500" data-testid={`embedding-default-${providerId}`}>
        {defaultModel
          ? `Platform default: ${defaultModel.model_key} · ${defaultModel.dimensions ?? "unverified"} dims`
          : "No platform default configured — probing a registry model."}
      </p>
      <label className="flex flex-col gap-1 text-xs">
        <span className="font-medium text-zinc-600 dark:text-zinc-400">Embedding model</span>
        <Select
          value={activeKey ?? ""}
          onChange={(e) => setPickedKey(e.target.value || null)}
          disabled={probe.isPending}
          aria-label="Embedding model"
          data-testid={`embedding-model-${providerId}`}
        >
          {models.map((m) => (
            <option
              key={m.id}
              value={m.model_key}
              disabled={!m.is_active}
            >
              {m.model_key} · {m.dimensions ?? "unverified"} dims{m.is_active ? "" : " · inactive"}
            </option>
          ))}
        </Select>
      </label>
      {active && (
        <p className="flex flex-wrap items-center gap-1.5 text-[11px] text-zinc-500">
          <span>{active.status}</span>
          <span aria-hidden="true">·</span>
          <span>{active.modalities.join(", ") || "text"}</span>
          <span aria-hidden="true">·</span>
          <Badge
            variant="secondary"
            className="text-[10px]"
            title="Connection details stay server-side; non-admins see redacted."
            data-testid={`embedding-deployment-${providerId}`}
          >
            deployment: {deploymentRefStatus(active)}
          </Badge>
        </p>
      )}
      <label className="flex flex-col gap-1 text-xs">
        <span className="font-medium text-zinc-600 dark:text-zinc-400">Probe text</span>
        <Input
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={MAX_PROBE_CHARS}
          placeholder="Text to embed (never stored, vectors never returned)"
          aria-label="Probe text"
          data-testid={`embedding-text-${providerId}`}
          autoComplete="off"
        />
      </label>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="outline"
          className="h-7 text-[11px]"
          disabled={!activeKey || !text.trim() || probe.isPending}
          onClick={runTest}
          data-testid={`embedding-test-${providerId}`}
        >
          {probe.isPending ? "Testing…" : "Test embedding"}
        </Button>
        {result && (
          <span className="text-[11px] text-zinc-500" data-testid={`embedding-test-result-${providerId}`}>
            {result.dims} dims · {Math.round(result.latency_ms)}ms
          </span>
        )}
      </div>
    </div>
  );
}

/** No per-provider OCR route exists on the backend (OCR is the platform
 *  extractor), so this section is an honest gap note, not a form. */
export function OcrSection({
  provider,
  isOrg,
  orgName,
}: {
  provider: Provider;
  isOrg: boolean;
  orgName?: string | null;
}) {
  return (
    <SectionShell icon={ScanText} title="OCR" scope={<ScopeBadge isOrg={isOrg} orgName={orgName} />} testId={`ocr-section-${provider.id}`}>
      <p className="text-xs text-zinc-500" data-testid={`ocr-unavailable-${provider.id}`}>
        No per-provider OCR endpoint exists on the backend — OCR runs on the
        platform extractor, so there is nothing to configure here.
      </p>
    </SectionShell>
  );
}

/** Platform default embedding model — read-only. The default pointer is
 *  server config (`embedding_platform_default`); row PATCH edits fields,
 *  not the pointer, so this panel never writes. Rendered for platform
 *  admins only (visibility hint — the backend owns enforcement). */
export function PlatformDefaultsSection() {
  const user = useAuthStore((s) => s.user);
  const isAdmin = user?.platform_role === "platform_admin";
  const query = useEmbeddingDefault(isAdmin);
  const saved = query.data ?? null;

  if (!isAdmin) return null;

  return (
    <SectionShell icon={Braces} title="Platform defaults" scope={<Badge variant="outline" className="text-[10px]">Admin</Badge>} testId="platform-defaults">
      {query.isPending ? (
        <LoadingState message="Loading platform defaults…" className="py-4" />
      ) : query.error ? (
        <RetryError error={query.error} onRetry={() => void query.refetch()} testId="platform-defaults-error" />
      ) : !saved ? (
        <EmptyState
          title="No platform default configured"
          description="The server default doesn't match a registry row yet."
          testId="platform-defaults-unavailable"
        />
      ) : (
        <div className="flex flex-col gap-2.5">
          <dl className="grid grid-cols-2 gap-2 text-xs text-zinc-600 dark:text-zinc-400">
            <div className="flex justify-between gap-2">
              <dt>Default model:</dt>
              <dd className="font-mono text-[11px] font-semibold text-zinc-900 dark:text-zinc-100" data-testid="platform-default-model">
                {saved.model_key}
              </dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt>Dimensions:</dt>
              <dd className="font-semibold text-zinc-900 dark:text-zinc-100">
                {saved.dimensions ?? "unverified"}
              </dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt>Status:</dt>
              <dd className="font-semibold text-zinc-900 dark:text-zinc-100">{saved.status}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt>Deployment:</dt>
              <dd>
                <Badge
                  variant="secondary"
                  className="text-[10px]"
                  title="Connection details stay server-side; non-admins see redacted."
                  data-testid="platform-default-deployment"
                >
                  {deploymentRefStatus(saved)}
                </Badge>
              </dd>
            </div>
          </dl>
          <p className="text-[11px] text-zinc-500">
            Read-only: the default pointer is server config. Registry rows are
            admin-managed via PATCH /api/v1/embedding-models/{"{id}"}.
          </p>
        </div>
      )}
    </SectionShell>
  );
}
