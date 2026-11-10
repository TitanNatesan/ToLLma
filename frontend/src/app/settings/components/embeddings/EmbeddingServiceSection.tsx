"use client";

import { useState } from "react";
import { AlertTriangle, Download, FlaskConical, RefreshCw } from "lucide-react";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  ErrorState,
  Input,
  LoadingState,
  Select,
  StatusBadge,
  Switch,
  Textarea,
} from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useAuthStore } from "@/store/auth";
import {
  downloadFraction,
  EMBEDDING_BATCH_OPTIONS,
  EMBEDDING_CONCURRENCY_OPTIONS,
  EMBEDDING_DEVICE_OPTIONS,
  EMBEDDING_PRECISION_OPTIONS,
  formatBytes,
  formatDimsChange,
  isEmbeddingUnavailable,
  isSwitchingLifecycle,
  normalizeBenchmarkResult,
  normalizeCapabilities,
  normalizeDownloadEntries,
  planRequiresExplicitConfirm,
  type EmbeddingCapabilities,
  type EmbeddingConfigRequest,
  type ServicePlanRead,
} from "@/services/embeddingService";
import {
  useBenchmarkEmbedding,
  useEmbeddingCatalog,
  useEmbeddingDownloads,
  useEmbeddingStatus,
  useEmbeddingSwitchMutations,
  usePlanEmbeddingConfig,
} from "@/hooks/useEmbeddingService";

const CUSTOM_VALUE = "__custom";

/** Finite number or null (embd extras are deployment-dependent). */
function numOrNull(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function formatUptime(seconds: number | null): string {
  if (seconds === null || seconds < 0) return "—";
  const s = Math.floor(seconds);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h`;
  return `${Math.floor(h / 24)}d`;
}

function CapabilityBadges({ caps }: { caps: EmbeddingCapabilities | null }) {
  if (!caps) return <span className="text-[11px] text-zinc-400">no capabilities reported</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {caps.text_embedding && <Badge variant="secondary" className="px-1.5 py-0 text-[10px]">text</Badge>}
      {caps.image_embedding && <Badge variant="secondary" className="px-1.5 py-0 text-[10px]">image</Badge>}
      {caps.multimodal && <Badge variant="secondary" className="px-1.5 py-0 text-[10px]">multimodal</Badge>}
      {!caps.text_embedding && !caps.image_embedding && !caps.multimodal && (
        <span className="text-[11px] text-zinc-400">no capabilities reported</span>
      )}
    </span>
  );
}

/** Admin-only embedding-service management. Non-admins render nothing
 *  (the backend enforces; this is the UI hide). Backend errors surface
 *  honestly — there is no mock fallback. */
export function EmbeddingServiceSection() {
  const user = useAuthStore((s) => s.user);
  const isAdmin = user?.platform_role === "platform_admin";
  const statusQuery = useEmbeddingStatus(isAdmin);
  const catalogQuery = useEmbeddingCatalog(isAdmin);
  const planMut = usePlanEmbeddingConfig();
  const { switchModel, download } = useEmbeddingSwitchMutations();
  const benchmark = useBenchmarkEmbedding();

  const [draft, setDraft] = useState<Partial<EmbeddingConfigRequest & { useCustom: boolean; customId: string }> | null>(null);
  const [plan, setPlan] = useState<ServicePlanRead | null>(null);
  const [planOpen, setPlanOpen] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [acked, setAcked] = useState(false);
  const [benchText, setBenchText] = useState("The quick brown fox");

  // All hooks stay above the early returns (rules-of-hooks).
  const status = statusQuery.data ?? null;
  const active = status?.active_model ?? null;
  const busy = active ? isSwitchingLifecycle(active.lifecycle) : false;
  const downloadsQuery = useEmbeddingDownloads(busy, isAdmin);

  if (!isAdmin) return null;

  const catalog = catalogQuery.data;
  const catalogMissing = isEmbeddingUnavailable(catalogQuery.error);
  const downloads = normalizeDownloadEntries(downloadsQuery.data?.result);

  function patch(p: Partial<NonNullable<typeof draft>>) {
    setDraft((d) => ({ ...(d ?? {}), ...p }));
  }

  if (statusQuery.isPending) return <LoadingState message="Loading embedding service…" />;
  if (statusQuery.error || !status || !active) {
    return (
      <ErrorState
        title="Could not load embedding service"
        message={statusQuery.error ? parseApiError(statusQuery.error).message : "The backend returned no service state."}
        onRetry={() => void statusQuery.refetch()}
      />
    );
  }
  // Non-null aliases for event handlers (narrowing does not cross closures).
  const liveActive = active;
  const liveStatus = status;

  const catalogIds = (catalog ?? []).map((m) => m.model_id);
  const defaultModel = draft?.model_id ?? liveActive.model_id;
  const catalogKnown = catalog !== undefined;
  const useCustom = draft?.useCustom ?? (catalogKnown && !catalogIds.includes(defaultModel));
  const customId = draft?.customId ?? (useCustom ? defaultModel : "");
  const effectiveModel = useCustom ? customId.trim() : defaultModel;
  const catalogEntry = (catalog ?? []).find((m) => m.model_id === effectiveModel);
  const catalogCaps = catalogEntry ? normalizeCapabilities(catalogEntry.capabilities) : null;
  const noTextSupport = catalogCaps ? !catalogCaps.text_embedding : false;
  const needsDownload = catalogEntry ? !catalogEntry.downloaded : true;

  const orUnset = (v: string | null | undefined) => (v === "" || v == null ? undefined : v);
  const form: EmbeddingConfigRequest = {
    model_id: effectiveModel,
    revision: orUnset(draft?.revision ?? liveActive.revision),
    device: orUnset(draft?.device ?? liveActive.device),
    precision: orUnset(draft?.precision ?? liveActive.precision),
    batch_size: draft?.batch_size ?? undefined,
    concurrency: draft?.concurrency ?? undefined,
    normalize: draft?.normalize ?? true,
  };
  const formDisabled = busy || planMut.isPending || switchModel.isPending;
  const saveDisabled = formDisabled || effectiveModel === "";

  function onSave() {
    setPlanError(null);
    setAcked(false);
    planMut.mutate(form, {
      onSuccess: (r) => {
        setPlan(r);
        setPlanOpen(true);
      },
      onError: (e) => toastApiError(e, { title: "Could not plan config change" }),
    });
  }

  function onConfirmSwitch() {
    if (!plan) return;
    setPlanError(null);
    switchModel.mutate(
      { model_id: plan.model_id, revision: plan.revision },
      {
        onSuccess: (r) => {
          setPlanOpen(false);
          setPlan(null);
          setDraft(null);
          toast.success(`Switched to ${r.model_id}`, {
            description: `Live-validated at ${r.dimensions} dims`,
          });
        },
        onError: (e) => setPlanError(parseApiError(e).message),
      },
    );
  }

  function onDownload() {
    if (!effectiveModel) return;
    download.mutate(
      { model_id: effectiveModel, revision: form.revision },
      {
        onSuccess: () => toast.success(`Download requested: ${effectiveModel}`),
        onError: (e) => toastApiError(e, { title: "Download failed" }),
      },
    );
  }

  function onBenchmark() {
    const inputs = benchText.split("\n").map((t) => t.trim()).filter(Boolean).slice(0, 5);
    if (inputs.length === 0) return;
    benchmark.mutate(
      { ...(effectiveModel ? { model_id: effectiveModel } : {}), inputs },
      {
        onSuccess: () => toast.success("Benchmark complete."),
        onError: (e) => toastApiError(e, { title: "Benchmark failed" }),
      },
    );
  }

  const caps = normalizeCapabilities(liveStatus.embd.capabilities) ?? catalogCaps;
  const uptimeS = numOrNull(liveStatus.embd.uptime_s);
  const reqTotal = numOrNull(liveStatus.embd.requests_total);
  const errTotal = numOrNull(liveStatus.embd.errors_total);
  const lastLat = numOrNull(liveStatus.embd.last_latency_ms);
  const lastErr =
    typeof liveStatus.embd.last_error === "string" && liveStatus.embd.last_error !== ""
      ? liveStatus.embd.last_error
      : null;
  const hasInference = uptimeS !== null || reqTotal !== null || errTotal !== null || lastLat !== null;
  const benchSummary = benchmark.data ? normalizeBenchmarkResult(benchmark.data.result) : null;
  const dimsMismatch = (dims: number | null) => dims !== null && dims !== liveActive.dimensions;

  return (
    <div className="flex flex-col gap-4" data-testid="emb-section">
      {/* Active model card */}
      <div className="rounded-lg border border-zinc-200 p-3.5 dark:border-zinc-800" data-testid="emb-active-card">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400">Active model</span>
          <StatusBadge status={liveActive.lifecycle === "READY" ? "active" : liveActive.lifecycle === "FAILED" || liveActive.lifecycle === "ERROR" ? "error" : "syncing"} label={liveActive.lifecycle} />
        </div>
        <p className="truncate font-mono text-sm font-semibold text-zinc-900 dark:text-zinc-100" data-testid="emb-active-model" title={liveActive.model_id}>
          {liveActive.model_id}
        </p>
        <dl className="mt-2 grid grid-cols-2 gap-2 text-xs text-zinc-600 sm:grid-cols-3 dark:text-zinc-400">
          <div className="flex justify-between gap-2"><dt>Revision:</dt><dd className="font-mono font-semibold text-zinc-900 dark:text-zinc-100">{liveActive.revision ?? "—"}</dd></div>
          <div className="flex justify-between gap-2"><dt>Runtime:</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100">{liveActive.runtime ?? "—"}</dd></div>
          <div className="flex justify-between gap-2"><dt>Device:</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100" data-testid="emb-active-device">{liveActive.device ?? "—"}</dd></div>
          <div className="flex justify-between gap-2"><dt>Precision:</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100">{liveActive.precision ?? "—"}</dd></div>
          <div className="flex justify-between gap-2"><dt>Dims:</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100" data-testid="emb-active-dims">{liveActive.dimensions}</dd></div>
          <div className="flex justify-between gap-2"><dt>Platform default:</dt><dd className="font-mono font-semibold text-zinc-900 dark:text-zinc-100">{liveStatus.platform_default}</dd></div>
        </dl>
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
          <span className="text-zinc-500">Capabilities:</span>
          <CapabilityBadges caps={caps} />
        </div>
        {hasInference && (
          <dl className="mt-2 grid grid-cols-2 gap-2 border-t border-zinc-100 pt-2 text-xs text-zinc-600 sm:grid-cols-4 dark:border-zinc-900 dark:text-zinc-400" data-testid="emb-inference">
            <div className="flex justify-between gap-2"><dt>Uptime:</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100">{formatUptime(uptimeS)}</dd></div>
            <div className="flex justify-between gap-2"><dt>Requests:</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100" data-testid="emb-requests">{reqTotal !== null ? reqTotal.toLocaleString() : "—"}</dd></div>
            <div className="flex justify-between gap-2"><dt>Errors:</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100" data-testid="emb-errors">{errTotal !== null ? errTotal.toLocaleString() : "—"}</dd></div>
            <div className="flex justify-between gap-2"><dt>Last latency:</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100">{lastLat != null ? `${Math.round(lastLat)}ms` : "—"}</dd></div>
          </dl>
        )}
        {lastErr && (
          <p className="mt-2 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300" data-testid="emb-last-error">
            {lastErr}
          </p>
        )}
        {liveStatus.catalog_error && (
          <p className="mt-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200" data-testid="emb-catalog-error">
            Catalog warning: {liveStatus.catalog_error}
          </p>
        )}
      </div>

      {/* Config form */}
      <div className="rounded-lg border border-zinc-200 p-3.5 dark:border-zinc-800" data-testid="emb-config">
        <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-zinc-400">Configuration</div>
        {busy && (
          <p className="mb-2 text-xs text-zinc-500" data-testid="emb-busy-note">
            Service is {liveActive.lifecycle} — configuration is disabled until it settles.
          </p>
        )}
        {catalogMissing && (
          <p className="mb-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200" data-testid="emb-catalog-missing">
            Model catalog unavailable (GET /api/v1/embedding-service/models → 404). Enter a repository id manually.
          </p>
        )}
        <div className="flex flex-col gap-2.5">
          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium text-zinc-600 dark:text-zinc-400">Model</span>
            <Select
              value={useCustom ? CUSTOM_VALUE : defaultModel}
              onChange={(e) => {
                const v = e.target.value;
                patch(v === CUSTOM_VALUE ? { useCustom: true } : { useCustom: false, model_id: v });
              }}
              disabled={formDisabled}
              aria-label="Embedding model"
              data-testid="emb-model"
            >
              {(catalog ?? []).map((m) => (
                <option key={m.model_id} value={m.model_id} title={m.model_id}>
                  {m.model_id} · {m.dims ?? "unverified"} dims{m.downloaded ? "" : " · not downloaded"}
                </option>
              ))}
              {!catalogIds.includes(liveActive.model_id) && (
                <option value={liveActive.model_id} title={liveActive.model_id}>{liveActive.model_id} · current</option>
              )}
              <option value={CUSTOM_VALUE}>Custom repository id…</option>
            </Select>
          </label>
          {useCustom && (
            <label className="flex flex-col gap-1 text-xs">
              <span className="font-medium text-zinc-600 dark:text-zinc-400">Custom repository id</span>
              <Input
                value={customId}
                onChange={(e) => patch({ customId: e.target.value })}
                disabled={formDisabled}
                placeholder="org/model-id"
                autoComplete="off"
                aria-label="Custom repository id"
                data-testid="emb-custom-id"
              />
            </label>
          )}
          {noTextSupport && (
            <p className="flex items-start gap-1.5 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200" data-testid="emb-no-text-warn">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
              This model does not report text-embedding support — switching to it will be rejected.
            </p>
          )}
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <label className="flex flex-col gap-1 text-xs">
              <span className="font-medium text-zinc-600 dark:text-zinc-400">Revision</span>
              <Input value={form.revision ?? ""} onChange={(e) => patch({ revision: e.target.value || null })} disabled={formDisabled} placeholder="e.g. 5c38ec7c…" autoComplete="off" aria-label="Revision" data-testid="emb-revision" />
            </label>
            <label className="flex flex-col gap-1 text-xs">
              <span className="font-medium text-zinc-600 dark:text-zinc-400">Device</span>
              <Select value={form.device ?? ""} onChange={(e) => patch({ device: e.target.value })} disabled={formDisabled} aria-label="Device" data-testid="emb-device">
                {EMBEDDING_DEVICE_OPTIONS.map((o) => (
                  <option key={o.value || "default"} value={o.value} disabled={o.disabled}>{o.label}</option>
                ))}
              </Select>
            </label>
            <label className="flex flex-col gap-1 text-xs">
              <span className="font-medium text-zinc-600 dark:text-zinc-400">Precision</span>
              <Select value={form.precision ?? ""} onChange={(e) => patch({ precision: e.target.value })} disabled={formDisabled} aria-label="Precision" data-testid="emb-precision">
                {EMBEDDING_PRECISION_OPTIONS.map((o) => (
                  <option key={o.value || "default"} value={o.value} disabled={o.disabled}>{o.label}</option>
                ))}
              </Select>
            </label>
          </div>
          <p className="text-[11px] text-zinc-500">Greyed-out device / precision options are rejected by this deployment — disabled here instead of failing late.</p>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs">
              <span className="font-medium text-zinc-600 dark:text-zinc-400">Batch size</span>
              <Select value={form.batch_size != null ? String(form.batch_size) : ""} onChange={(e) => patch({ batch_size: e.target.value ? Number(e.target.value) : null })} disabled={formDisabled} aria-label="Batch size" data-testid="emb-batch">
                {EMBEDDING_BATCH_OPTIONS.map((o) => (
                  <option key={o.value || "default"} value={o.value}>{o.label}</option>
                ))}
              </Select>
            </label>
            <label className="flex flex-col gap-1 text-xs">
              <span className="font-medium text-zinc-600 dark:text-zinc-400">Concurrency</span>
              <Select value={form.concurrency != null ? String(form.concurrency) : ""} onChange={(e) => patch({ concurrency: e.target.value ? Number(e.target.value) : null })} disabled={formDisabled} aria-label="Concurrency" data-testid="emb-concurrency">
                {EMBEDDING_CONCURRENCY_OPTIONS.map((o) => (
                  <option key={o.value || "default"} value={o.value}>{o.label}</option>
                ))}
              </Select>
            </label>
          </div>
          <label className="flex items-center gap-2 text-xs">
            <Switch checked={form.normalize ?? true} onCheckedChange={(v) => patch({ normalize: v })} disabled={formDisabled} aria-label="Normalize embeddings" data-testid="emb-normalize" />
            <span className="text-zinc-600 dark:text-zinc-400">Normalize embeddings</span>
          </label>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" className="h-8 text-xs" onClick={onSave} disabled={saveDisabled} data-testid="emb-save">
              {planMut.isPending ? "Planning…" : "Save & review plan"}
            </Button>
            {needsDownload && effectiveModel !== "" && (
              <Button size="sm" variant="outline" className="h-8 gap-1.5 text-xs" onClick={onDownload} disabled={formDisabled || download.isPending} data-testid="emb-download">
                <Download className="size-3.5" />
                {download.isPending ? "Starting…" : "Download model"}
              </Button>
            )}
            {!needsDownload && effectiveModel !== "" && (
              <span className="inline-flex items-center text-[11px] text-zinc-500" data-testid="emb-downloaded-note">Model files present.</span>
            )}
          </div>
        </div>
      </div>

      {/* Downloads */}
      <div className="rounded-lg border border-zinc-200 p-3.5 dark:border-zinc-800" data-testid="emb-downloads">
        <div className="mb-2 flex items-center gap-2">
          <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400">Downloads</span>
          <Button size="sm" variant="ghost" className="size-6 p-0" onClick={() => void downloadsQuery.refetch()} aria-label="Refresh downloads" data-testid="emb-downloads-refresh">
            <RefreshCw className="size-3.5" />
          </Button>
        </div>
        {downloadsQuery.isPending ? (
          <LoadingState message="Loading downloads…" className="py-2" />
        ) : downloadsQuery.error ? (
          <p className="text-xs text-zinc-500">Download status unavailable.</p>
        ) : downloads.length === 0 ? (
          <p className="text-xs text-zinc-500">No active downloads.</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {downloads.map((d, i) => {
              const frac = downloadFraction(d);
              const key = d.model_id ?? `entry-${i}`;
              return (
                <li key={key} className="text-xs" data-testid={`emb-download-${key}`}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-medium text-zinc-800 dark:text-zinc-200">{d.model_id ?? "unknown model"}</span>
                    {d.status && <Badge variant="secondary" className="px-1.5 py-0 text-[10px]">{d.status}</Badge>}
                    {frac !== null ? (
                      <span className="text-[11px] text-zinc-500">{Math.round(frac * 100)}% · {formatBytes(d.bytes_done)} of {formatBytes(d.bytes_total)}</span>
                    ) : (
                      <span className="text-[11px] text-zinc-500">size unknown — downloading…</span>
                    )}
                  </div>
                  {frac !== null && (
                    <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800" role="progressbar" aria-label={`Download progress for ${key}`} aria-valuenow={Math.round(frac * 100)} aria-valuemin={0} aria-valuemax={100}>
                      <div className="h-full rounded-full bg-tollma-500" style={{ width: `${frac * 100}%` }} />
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* KB pins (collections pinned to dims) */}
      {liveStatus.kb_pins.length > 0 && (
        <div className="rounded-lg border border-zinc-200 p-3.5 dark:border-zinc-800" data-testid="emb-kb-pins">
          <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-zinc-400">Knowledge bases</div>
          <ul className="flex flex-col gap-1.5 text-xs">
            {liveStatus.kb_pins.map((p, i) => (
              <li key={p.model_key ?? `pin-${i}`} className="flex flex-wrap items-center gap-2" data-testid={`emb-kb-pin-${p.model_key ?? i}`}>
                <span className="font-mono font-medium text-zinc-800 dark:text-zinc-200">{p.model_key ?? "unmapped model"}</span>
                <span className="text-zinc-500">{p.dimensions ?? "—"} dims · {p.kb_count} KB{p.kb_count === 1 ? "" : "s"}</span>
                {p.collections.map((c) => (
                  <span key={c} className="font-mono text-[11px] text-zinc-500">{c}</span>
                ))}
                {dimsMismatch(p.dimensions) && <Badge variant="warning" className="px-1.5 py-0 text-[10px]">dims differ — re-embedding needed</Badge>}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Benchmark */}
      <div className="rounded-lg border border-zinc-200 p-3.5 dark:border-zinc-800" data-testid="emb-benchmark">
        <div className="mb-2 flex items-center gap-2">
          <FlaskConical className="size-3.5 text-zinc-500" />
          <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400">Benchmark</span>
        </div>
        <label className="flex flex-col gap-1 text-xs">
          <span className="font-medium text-zinc-600 dark:text-zinc-400">Probe texts (one per line, max 5)</span>
          <Textarea value={benchText} onChange={(e) => setBenchText(e.target.value)} rows={2} disabled={benchmark.isPending} aria-label="Benchmark texts" data-testid="emb-bench-text" />
        </label>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Button size="sm" variant="outline" className="h-8 text-xs" onClick={onBenchmark} disabled={benchmark.isPending || benchText.trim() === ""} data-testid="emb-bench-run">
            {benchmark.isPending ? "Running…" : "Run benchmark"}
          </Button>
          {benchmark.error && <span className="text-xs text-red-600 dark:text-red-400" data-testid="emb-bench-error">{parseApiError(benchmark.error).message}</span>}
        </div>
        {benchmark.data && (
          <div className="mt-2" data-testid="emb-bench-results">
            {benchSummary?.perInputMs ? (
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-left text-zinc-400">
                    <th className="py-1 pr-2 font-medium">Input</th>
                    <th className="py-1 pr-2 font-medium">Latency</th>
                  </tr>
                </thead>
                <tbody>
                  {benchSummary.perInputMs.map((ms, i) => (
                    <tr key={i} className="border-t border-zinc-100 dark:border-zinc-900">
                      <td className="py-1 pr-2 text-zinc-600 dark:text-zinc-400">#{i + 1}</td>
                      <td className="py-1 pr-2 font-mono text-zinc-800 dark:text-zinc-200">{Math.round(ms)}ms</td>
                    </tr>
                  ))}
                  <tr className="border-t border-zinc-100 font-semibold dark:border-zinc-900">
                    <td className="py-1 pr-2">Batch ({benchSummary.device ?? "—"}, {benchSummary.dims ?? "—"} dims)</td>
                    <td className="py-1 pr-2 font-mono">{benchSummary.batchMs != null ? `${Math.round(benchSummary.batchMs)}ms` : "—"}</td>
                  </tr>
                </tbody>
              </table>
            ) : (
              <pre className="overflow-x-auto rounded-md bg-zinc-50 p-2 font-mono text-[11px] text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300">
                {JSON.stringify(benchmark.data.result, null, 2)}
              </pre>
            )}
          </div>
        )}
      </div>

      {/* Plan confirmation modal */}
      <Dialog open={planOpen} onOpenChange={(next) => { if (!next && !switchModel.isPending) { setPlanOpen(false); setPlanError(null); } }}>
        <DialogContent className="max-w-md p-4" data-testid="emb-plan-dialog">
          <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            Confirm embedding model change
          </DialogTitle>
          <DialogDescription asChild>
            <div className="mt-2 text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
              {plan && (
                <dl className="flex flex-col gap-1.5">
                  <div className="flex justify-between gap-2"><dt>Current:</dt><dd className="font-mono font-semibold text-zinc-800 dark:text-zinc-200" data-testid="emb-plan-current">{liveActive.model_id}</dd></div>
                  <div className="flex justify-between gap-2"><dt>Requested:</dt><dd className="font-mono font-semibold text-zinc-800 dark:text-zinc-200" data-testid="emb-plan-requested">{plan.model_id}</dd></div>
                  <div className="flex justify-between gap-2"><dt>Revision:</dt><dd className="font-mono font-semibold text-zinc-800 dark:text-zinc-200">{plan.revision ?? "—"}</dd></div>
                  <div className="flex justify-between gap-2"><dt>Dims source:</dt><dd className="font-semibold text-zinc-800 dark:text-zinc-200">{plan.dimensions_source}</dd></div>
                  <div className="flex justify-between gap-2"><dt>Download:</dt><dd className="font-semibold text-zinc-800 dark:text-zinc-200" data-testid="emb-plan-download">{needsDownload ? "required — model files not present" : "not required — files present"}</dd></div>
                  <div className="flex justify-between gap-2"><dt>Dims change:</dt><dd className="font-semibold text-zinc-800 dark:text-zinc-200" data-testid="emb-plan-dims">{formatDimsChange(plan, liveActive.dimensions) ?? "none"}</dd></div>
                  <div className="flex justify-between gap-2"><dt>Affected collections:</dt><dd className="font-semibold text-zinc-800 dark:text-zinc-200" data-testid="emb-plan-collections">{plan.affected_collections.length > 0 ? plan.affected_collections.join(", ") : "none"}</dd></div>
                  <div className="flex justify-between gap-2"><dt>Re-embedding:</dt><dd className="font-semibold text-zinc-800 dark:text-zinc-200" data-testid="emb-plan-reembed">{plan.re_embedding_needed ? "required" : "not required"}</dd></div>
                </dl>
              )}
              {plan && planRequiresExplicitConfirm(plan) && (
                <label className="mt-3 flex cursor-pointer items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200">
                  <input type="checkbox" checked={acked} onChange={(e) => setAcked(e.target.checked)} className="mt-0.5" data-testid="emb-plan-ack" />
                  I understand this changes vector width and existing embeddings must be re-embedded.
                </label>
              )}
              {planError && (
                <p className="mt-3 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300" data-testid="emb-plan-error">
                  {planError}
                </p>
              )}
              <div className="mt-4 flex justify-end gap-2">
                <Button variant="outline" size="sm" onClick={() => setPlanOpen(false)} disabled={switchModel.isPending}>
                  Cancel
                </Button>
                <Button
                  size="sm"
                  onClick={onConfirmSwitch}
                  disabled={switchModel.isPending || (plan !== null && planRequiresExplicitConfirm(plan) && !acked)}
                  data-testid="emb-plan-confirm"
                >
                  {switchModel.isPending ? "Switching…" : "Confirm switch"}
                </Button>
              </div>
            </div>
          </DialogDescription>
        </DialogContent>
      </Dialog>
    </div>
  );
}
