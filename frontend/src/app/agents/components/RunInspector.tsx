"use client";

import { useEffect, useMemo, useState } from "react";
import { Activity } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  ErrorState,
  LoadingState,
  Select,
} from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import {
  useAgentMutations,
  useAgentRunOut,
  useAgentRunStepsOut,
  useAgentRuns,
  useRunApprovals,
} from "@/hooks/useAgents";
import { isAgentRunUnavailable } from "@/services/agentRuns";
import { shouldPollRun } from "@/services/agents";
import { subscribeRunEvents, type RunStreamEvent } from "@/services/agentRuns";

const STATUS_FILTERS = ["all", "queued", "running", "awaiting_approval", "succeeded", "failed", "cancelled"] as const;

function isLive(status: string | undefined): boolean {
  return shouldPollRun(status);
}

/** Runs/steps/events inspector for one agent. Display only — no run bodies. */
export function RunInspector({ agentId }: { agentId: string }) {
  const mut = useAgentMutations();
  const [status, setStatus] = useState<(typeof STATUS_FILTERS)[number]>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [eventLog, setEventLog] = useState<{ runId: string | null; items: RunStreamEvent[] }>({
    runId: null,
    items: [],
  });

  const runs = useAgentRuns(agentId, {
    status: status === "all" ? undefined : status,
    refetchInterval: 5000,
  });

  // Selection derives from the live list: the explicit pick wins while it
  // exists, otherwise the newest run. No mirror state, no sync effect.
  const items = useMemo(() => runs.data?.items ?? [], [runs.data]);
  const effectiveId =
    selectedId && items.some((r) => r.id === selectedId)
      ? selectedId
      : (items[0]?.id ?? null);
  const events = eventLog.runId === effectiveId ? eventLog.items : [];

  const live = useAgentRunOut(effectiveId, (data) => isLive(data?.status));
  const steps = useAgentRunStepsOut(
    effectiveId,
    (data) => isLive(live.data?.status) || data === undefined,
  );
  const approvals = useRunApprovals(
    effectiveId,
    live.data?.status === "awaiting_approval" ? 3000 : false,
  );

  // Live SSE events while the selected run is active. Best-effort: polling
  // above still carries status/steps when the stream drops.
  useEffect(() => {
    if (!effectiveId || !isLive(live.data?.status)) return;
    const runId = effectiveId;
    const controller = new AbortController();
    void subscribeRunEvents(runId, controller.signal, (event) => {
      setEventLog((prev) => {
        const base = prev.runId === runId ? prev.items : [];
        const items = base.length > 100 ? [...base.slice(-99), event] : [...base, event];
        return { runId, items };
      });
    }).catch((e: unknown) => {
      if (e instanceof Error && e.name === "AbortError") return;
    });
    return () => controller.abort();
  }, [effectiveId, live.data?.status]);

  async function cancel() {
    if (!effectiveId) return;
    try {
      await mut.cancelRun.mutateAsync(effectiveId);
      toast.success("Run cancelled.");
    } catch (e) {
      toastApiError(e, { title: "Cancel failed" });
    }
  }

  return (
    <Card data-testid="run-inspector">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <Activity className="size-4" aria-hidden />
          Runs inspector
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as typeof status);
              setSelectedId(null);
            }}
            aria-label="Run status filter"
            data-testid="runs-status-filter"
            className="max-w-48"
          >
            {STATUS_FILTERS.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
          {effectiveId && live.data && isLive(live.data.status) && (
            <Button size="sm" variant="outline" onClick={() => void cancel()} data-testid="run-cancel">
              Cancel run
            </Button>
          )}
        </div>

        {runs.isPending && <LoadingState message="Loading runs…" />}
        {runs.error && !isAgentRunUnavailable(runs.error) && (
          <ErrorState
            title="Could not load runs"
            message={parseApiError(runs.error).message}
            onRetry={() => void runs.refetch()}
          />
        )}
        {!runs.isPending && !runs.error && items.length === 0 && (
          <EmptyState
            title={status === "all" ? "No runs yet" : `No ${status} runs`}
            description="Fire a test invoke above to create the first run."
            testId="no-runs"
          />
        )}
        {!runs.isPending && !runs.error && items.length > 0 && (
          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap gap-1.5" role="listbox" aria-label="Runs">
              {items.map((r) => (
                <button
                  key={r.id}
                  type="button"
                  role="option"
                  aria-selected={r.id === selectedId}
                  onClick={() => setSelectedId(r.id)}
                  data-testid={`run-row-${r.id}`}
                  className={
                    r.id === selectedId
                      ? "rounded-md bg-zinc-900 px-2 py-1 font-mono text-[11px] text-white dark:bg-zinc-100 dark:text-zinc-900"
                      : "rounded-md bg-zinc-100 px-2 py-1 font-mono text-[11px] text-zinc-600 hover:bg-zinc-200 dark:bg-zinc-800 dark:text-zinc-300 dark:hover:bg-zinc-700"
                  }
                >
                  {r.id.slice(0, 8)} · {r.status}
                </button>
              ))}
            </div>

            {live.data && (
              <div className="flex flex-wrap items-center gap-2 text-xs" data-testid="run-detail">
                <Badge variant="outline" className="text-[10px]">
                  {live.data.status}
                </Badge>
                <span className="text-zinc-500">
                  {live.data.total_tokens} tokens · ${Number(live.data.total_cost_usd).toFixed(4)}
                  {live.data.error_code && ` · ${live.data.error_code}`}
                </span>
                {live.data.trace_id && (
                  <span className="font-mono text-[10px] text-zinc-400">{live.data.trace_id}</span>
                )}
              </div>
            )}

            <div className="grid gap-4 lg:grid-cols-2">
              <div>
                <h4 className="mb-1.5 text-xs font-semibold text-zinc-700 dark:text-zinc-300">
                  Steps
                </h4>
                {steps.isPending && <LoadingState message="Loading steps…" className="py-4" />}
                {steps.error && (
                  <ErrorState
                    title="Could not load steps"
                    message={parseApiError(steps.error).message}
                    onRetry={() => void steps.refetch()}
                  />
                )}
                {!steps.isPending && !steps.error && (steps.data ?? []).length === 0 && (
                  <p className="text-xs text-zinc-400" data-testid="no-steps">
                    No steps recorded yet.
                  </p>
                )}
                {!steps.isPending && !steps.error && (steps.data ?? []).length > 0 && (
                  <ul className="flex flex-col gap-1" data-testid="steps-list">
                    {(steps.data ?? []).map((s) => (
                      <li
                        key={s.id}
                        className="flex items-center gap-2 rounded-md bg-zinc-50 px-2 py-1 text-[11px] dark:bg-zinc-900"
                        data-testid={`step-row-${s.seq}`}
                      >
                        <span className="font-mono text-zinc-400">#{s.seq}</span>
                        <span className="font-medium text-zinc-700 dark:text-zinc-200">{s.kind}</span>
                        <Badge variant="secondary" className="text-[10px]">
                          {s.status}
                        </Badge>
                        {s.error_code && (
                          <span className="text-red-600 dark:text-red-400">{s.error_code}</span>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div>
                <h4 className="mb-1.5 text-xs font-semibold text-zinc-700 dark:text-zinc-300">
                  Live events
                </h4>
                {events.length === 0 ? (
                  <p className="text-xs text-zinc-400" data-testid="no-events">
                    {live.data && isLive(live.data.status)
                      ? "Waiting for events…"
                      : "Events stream while a run is queued or running."}
                  </p>
                ) : (
                  <ul className="flex max-h-48 flex-col gap-1 overflow-y-auto" data-testid="events-list">
                    {events.map((e, i) => (
                      <li
                        key={`${i}-${e.event}`}
                        className="break-all rounded-md bg-zinc-50 px-2 py-1 font-mono text-[10px] text-zinc-600 dark:bg-zinc-900 dark:text-zinc-300"
                      >
                        {e.event} · {JSON.stringify(e.data).slice(0, 160)}
                      </li>
                    ))}
                  </ul>
                )}
                {(approvals.data ?? []).length > 0 && (
                  <p className="mt-2 text-xs text-amber-700 dark:text-amber-300" data-testid="run-pending-approvals">
                    {(approvals.data ?? []).length} approval
                    {(approvals.data ?? []).length === 1 ? "" : "s"} pending — decide in the inbox
                    below.
                  </p>
                )}
              </div>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
