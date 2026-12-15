"use client";

import { memo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Route, SlidersHorizontal } from "lucide-react";
import { Badge, Button, EmptyState, ErrorState, LoadingState, Select, Switch } from "@/components/ui";
import { fmtDateTime } from "./StatusPill";
import { toastApiError } from "@/lib/errors";
import { toast } from "@/lib/notify";
import {
  apiKeyErrorMessage,
  getKeyRouting,
  listKeyRoutingDecisions,
  putKeyRouting,
} from "@/services/apiKeys";
import type { KeyRoutingDecision, RoutingStrategy } from "@/types/apiKeys";

/** Strategies accepted by the backend selector (unknown values 422). */
const STRATEGIES: ReadonlyArray<{ value: RoutingStrategy; label: string }> = [
  { value: "cost", label: "Cost — cheapest eligible model" },
  { value: "quality", label: "Quality — best eligible model" },
  { value: "latency", label: "Latency — fastest eligible model" },
];

function isKnownStrategy(value: string): value is RoutingStrategy {
  return STRATEGIES.some((s) => s.value === value);
}

function DecisionRow({ decision }: { decision: KeyRoutingDecision }) {
  return (
    <li
      data-testid={`routing-decision-${decision.id}`}
      className="flex flex-col gap-1 rounded-lg border border-zinc-200/80 px-2.5 py-2 text-[11px] dark:border-zinc-800/80"
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="secondary" className="font-mono text-[10px]">
          {decision.request_id}
        </Badge>
        <Badge variant="outline" className="text-[10px]">
          {decision.strategy}
        </Badge>
        <span className="ml-auto font-mono text-[10px] tabular-nums text-zinc-400">
          {decision.latency_ms}ms
        </span>
      </div>
      <p className="truncate text-zinc-600 dark:text-zinc-300">
        {decision.selected_model ?? decision.selected_provider ?? "no model selected"}
      </p>
      <p className="font-mono text-[10px] text-zinc-400" title={decision.created_at}>
        {fmtDateTime(decision.created_at)}
      </p>
    </li>
  );
}

/**
 * Per-key routing switch: strategy select + enabled toggle, plus the
 * decision audit trail. Editing the pinned default model stays server-side
 * (shown read-only when present); only strategy, enabled and
 * allow_user_override are editable here and PUT on save.
 */
export const RoutingPanel = memo(function RoutingPanel({ keyId }: { keyId: string }) {
  const qc = useQueryClient();
  const configQuery = useQuery({
    queryKey: ["key-routing", keyId],
    queryFn: () => getKeyRouting(keyId),
    staleTime: 30_000,
  });
  const decisionsQuery = useQuery({
    queryKey: ["key-routing-decisions", keyId],
    queryFn: () => listKeyRoutingDecisions(keyId),
    staleTime: 30_000,
  });

  const saved = configQuery.data ?? null;
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [strategy, setStrategy] = useState<RoutingStrategy | null>(null);
  const [allowOverride, setAllowOverride] = useState<boolean | null>(null);

  // Null local state = untouched: effective values fall back to the saved
  // config, then to defaults (disabled, cost strategy — also used when the
  // saved strategy is unknown here — and caller override allowed).
  const effectiveEnabled = enabled ?? saved?.enabled ?? false;
  const effectiveStrategy = strategy ?? (saved && isKnownStrategy(saved.strategy) ? saved.strategy : "cost");
  const effectiveOverride = allowOverride ?? saved?.allow_user_override ?? true;
  const dirty =
    enabled !== null || strategy !== null || allowOverride !== null;

  const saveMutation = useMutation({
    mutationFn: () =>
      putKeyRouting(keyId, {
        enabled: effectiveEnabled,
        strategy: effectiveStrategy,
        allow_user_override: effectiveOverride,
      }),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["key-routing", keyId] });
      setEnabled(null);
      setStrategy(null);
      setAllowOverride(null);
      toast.success("Routing updated");
    },
    onError: (e) => toastApiError(e, { title: "Could not save routing" }),
  });

  if (configQuery.isPending) return <LoadingState message="Loading routing…" />;
  if (configQuery.error) {
    return (
      <ErrorState
        title="Could not load routing"
        message={apiKeyErrorMessage(configQuery.error)}
        onRetry={() => void configQuery.refetch()}
      />
    );
  }

  const pinned = saved?.default_model as { provider_id?: unknown; model_id?: unknown } | null;
  const decisions = decisionsQuery.data ?? [];

  return (
    <div className="space-y-3" data-testid="key-routing">
      <div className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-800">
        <div className="mb-2 flex items-center gap-2">
          <SlidersHorizontal className="size-3.5 text-zinc-400" />
          <p className="text-[10px] font-medium uppercase tracking-wider text-zinc-400">
            Routing switch
          </p>
        </div>

        <div className="flex items-center justify-between gap-2 py-1">
          <div>
            <p className="text-xs font-medium text-zinc-700 dark:text-zinc-300">Enabled</p>
            <p className="text-[10px] text-zinc-400">Route this key through the selector.</p>
          </div>
          <Switch
            checked={effectiveEnabled}
            onCheckedChange={setEnabled}
            aria-label="Routing enabled"
            data-testid="routing-enabled"
          />
        </div>

        <div className="flex min-w-0 flex-col gap-1 py-1">
          <label
            htmlFor="routing-strategy"
            className="text-[10px] font-medium uppercase tracking-wider text-zinc-400"
          >
            Strategy
          </label>
          <Select
            id="routing-strategy"
            value={effectiveStrategy}
            onChange={(event) => {
              if (isKnownStrategy(event.target.value)) setStrategy(event.target.value);
            }}
            data-testid="routing-strategy"
            aria-label="Routing strategy"
          >
            {STRATEGIES.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </Select>
        </div>

        <div className="flex items-center justify-between gap-2 py-1">
          <div>
            <p className="text-xs font-medium text-zinc-700 dark:text-zinc-300">Allow user override</p>
            <p className="text-[10px] text-zinc-400">Callers may pin a model per request.</p>
          </div>
          <Switch
            checked={effectiveOverride}
            onCheckedChange={setAllowOverride}
            aria-label="Allow user override"
            data-testid="routing-override"
          />
        </div>

        {pinned && (
          <p className="mt-1 truncate font-mono text-[10px] text-zinc-400" data-testid="routing-pinned">
            Pinned: {String(pinned.provider_id ?? "?")} / {String(pinned.model_id ?? "?")}
          </p>
        )}

        {dirty && (
          <div className="mt-2 flex justify-end gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setEnabled(null);
                setStrategy(null);
                setAllowOverride(null);
              }}
            >
              Reset
            </Button>
            <Button
              size="sm"
              onClick={() => saveMutation.mutate()}
              disabled={saveMutation.isPending}
              data-testid="routing-save"
            >
              Save routing
            </Button>
          </div>
        )}
      </div>

      <div className="space-y-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
          Recent decisions
        </h3>
        {decisionsQuery.isPending && <LoadingState message="Loading decisions…" />}
        {decisionsQuery.error && (
          <ErrorState
            title="Could not load decisions"
            message={apiKeyErrorMessage(decisionsQuery.error)}
            onRetry={() => void decisionsQuery.refetch()}
          />
        )}
        {!decisionsQuery.isPending && !decisionsQuery.error && decisions.length === 0 && (
          <EmptyState
            icon={Route}
            title="No routing decisions yet"
            description="Deterministic selections for this key are audited here, newest first."
            testId="routing-decisions-empty"
          />
        )}
        {!decisionsQuery.isPending && !decisionsQuery.error && decisions.length > 0 && (
          <ol className="space-y-1.5" data-testid="routing-decisions-list">
            {decisions.map((decision) => (
              <DecisionRow key={decision.id} decision={decision} />
            ))}
          </ol>
        )}
      </div>
    </div>
  );
});
