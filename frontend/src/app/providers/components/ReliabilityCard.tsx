"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, RefreshCw } from "lucide-react";
import { Badge, Button, ErrorState, LoadingState } from "@/components/ui";
import { cn } from "@/lib/utils";
import { parseApiError } from "@/lib/errors";
import { getProviderReliability } from "@/services/api";
import { fmtDateTime } from "@/app/api-keys/components/StatusPill";

const BREAKER_VARIANT: Record<string, "success" | "warning" | "destructive" | "secondary"> = {
  closed: "success",
  "half-open": "warning",
  open: "destructive",
};

function breakerLabel(state: string): string {
  if (state === "closed") return "Closed — traffic flowing";
  if (state === "open") return "Open — requests fast-fail";
  if (state === "half-open") return "Half-open — probing recovery";
  return state;
}

/**
 * Breaker + health readout for one provider (never probes the provider).
 * Display-only: refresh re-reads the snapshot, validation still lives on
 * the Validate button above.
 */
export function ReliabilityCard({ providerId }: { providerId: string }) {
  const reliabilityQuery = useQuery({
    queryKey: ["provider-reliability", providerId],
    queryFn: () => getProviderReliability(providerId),
    staleTime: 30_000,
  });

  return (
    <div
      className="rounded-lg border border-zinc-200 bg-zinc-50/50 p-3.5 text-xs text-zinc-600 dark:border-zinc-800 dark:bg-zinc-900/30 dark:text-zinc-400"
      data-testid="provider-reliability"
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Activity className="size-3.5 text-zinc-500" />
          <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
            Reliability
          </span>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="h-7 gap-1.5 text-[11px]"
          onClick={() => void reliabilityQuery.refetch()}
          disabled={reliabilityQuery.isFetching}
          data-testid="reliability-refresh"
        >
          <RefreshCw
            className={cn("size-3", reliabilityQuery.isFetching && "animate-spin")}
          />
          Refresh
        </Button>
      </div>

      {reliabilityQuery.isPending && <LoadingState message="Loading reliability…" />}
      {reliabilityQuery.error && (
        <ErrorState
          title="Could not load reliability"
          message={parseApiError(reliabilityQuery.error).message}
          onRetry={() => void reliabilityQuery.refetch()}
        />
      )}
      {reliabilityQuery.data && (
        <dl className="grid grid-cols-2 gap-2" data-testid="reliability-body">
          <div className="flex items-center justify-between gap-2">
            <dt>Breaker:</dt>
            <dd>
              <Badge
                variant={BREAKER_VARIANT[reliabilityQuery.data.breaker.state] ?? "secondary"}
                className="text-[10px]"
                data-testid="reliability-breaker"
                title={breakerLabel(reliabilityQuery.data.breaker.state)}
              >
                {reliabilityQuery.data.breaker.state}
              </Badge>
            </dd>
          </div>
          <div className="flex justify-between gap-2">
            <dt>Failures:</dt>
            <dd
              className="font-semibold tabular-nums text-zinc-900 dark:text-zinc-100"
              data-testid="reliability-failures"
            >
              {reliabilityQuery.data.breaker.failures}/{reliabilityQuery.data.breaker.threshold}
            </dd>
          </div>
          <div className="flex justify-between gap-2">
            <dt>Health:</dt>
            <dd
              className="font-semibold text-zinc-900 dark:text-zinc-100"
              data-testid="reliability-health"
            >
              {reliabilityQuery.data.validation_status}
            </dd>
          </div>
          <div className="flex justify-between gap-2">
            <dt>Last checked:</dt>
            <dd
              className="truncate font-semibold text-zinc-900 dark:text-zinc-100"
              title={reliabilityQuery.data.last_validated_at ?? undefined}
              data-testid="reliability-checked"
            >
              {fmtDateTime(reliabilityQuery.data.last_validated_at)}
            </dd>
          </div>
        </dl>
      )}
    </div>
  );
}
