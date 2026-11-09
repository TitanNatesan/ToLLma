"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Activity } from "lucide-react";
import {
  Badge,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  Input,
  LoadingState,
  PageContainer,
  PageHeader,
  Select,
} from "@/components/ui";
import { parseApiError } from "@/lib/errors";
import { useOrgStore } from "@/store/org";
import { useAuthStore } from "@/store/auth";
import { useTraces } from "@/hooks/useTraces";
import { TRACE_SCOPES, isTraceUnavailable, type TraceSummary } from "@/services/traces";

export const TRACE_STATUSES = ["running", "succeeded", "failed"] as const;

const dateTimeFormat = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

export default function TracesPage() {
  const context = useOrgStore((s) => s.context);
  const isOrg = context.type === "org";
  const userId = useAuthStore((s) => s.user?.id ?? "");
  const router = useRouter();

  const [scopeType, setScopeType] = useState(isOrg ? "org" : "user");
  const [scopeId, setScopeId] = useState(isOrg ? context.orgId : userId);
  const [status, setStatus] = useState("");

  const params = useMemo(
    () => ({
      scope_type: scopeType,
      scope_id: scopeId.trim() || undefined,
      status: status || undefined,
      limit: 50,
    }),
    [scopeType, scopeId, status],
  );
  const list = useTraces(params);

  function openTrace(trace: TraceSummary) {
    const q = new URLSearchParams({ scope_type: trace.scope_type || scopeType });
    const sid = trace.scope_id || scopeId.trim();
    if (sid) q.set("scope_id", sid);
    router.push(`/traces/${encodeURIComponent(trace.trace_id)}?${q.toString()}`);
  }

  return (
    <PageContainer
      header={
        <PageHeader
          title="Traces"
          subtitle={
            isOrg
              ? `Organization traces · ${context.orgName}`
              : "Personal traces — runs, steps, and spans with usage, cost, and latency"
          }
        />
      }
      testId="traces-page"
    >
      <div className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col gap-1 text-xs font-medium text-zinc-700 dark:text-zinc-300">
          Scope
          <Select
            value={scopeType}
            onChange={(e) => setScopeType(e.target.value)}
            aria-label="Scope type"
            data-testid="traces-scope-type"
            className="w-28"
          >
            {TRACE_SCOPES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-zinc-700 dark:text-zinc-300">
          Scope ID
          <Input
            value={scopeId}
            onChange={(e) => setScopeId(e.target.value)}
            placeholder="Scope ID (optional)"
            aria-label="Scope ID"
            data-testid="traces-scope-id"
            className="w-64"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-zinc-700 dark:text-zinc-300">
          Status
          <Select
            value={status}
            onChange={(e) => setStatus(e.target.value)}
            aria-label="Status filter"
            data-testid="traces-status"
            className="w-48"
          >
            <option value="">all statuses</option>
            {TRACE_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
        </label>
      </div>
      <p className="px-4 text-[11px] text-zinc-400">
        Refs only — spans link usage, cost, and latency to pointer refs (trace, prompt-log, session). Message bodies are never shown here.
      </p>

      {list.isPending ? (
        <LoadingState message="Loading traces…" className="py-12" />
      ) : list.error && isTraceUnavailable(list.error) ? (
        <EmptyState
          icon={Activity}
          title="Traces aren't available yet"
          description="The traces service is still rolling out. Your existing workflows keep working."
          testId="traces-unavailable"
          action={
            <Button size="sm" variant="outline" onClick={() => void list.refetch()}>
              Retry
            </Button>
          }
        />
      ) : list.error ? (
        <ErrorState
          title="Could not load traces"
          message={parseApiError(list.error).message}
          onRetry={() => void list.refetch()}
        />
      ) : (list.data?.items.length ?? 0) === 0 ? (
        <EmptyState
          icon={Activity}
          title="No traces yet"
          description="Traces appear once agents or gateway generations run under this scope."
          testId="no-traces"
        />
      ) : (
        <DataTable<TraceSummary>
          testId="traces-table"
          rows={list.data?.items ?? []}
          rowKey={(r) => r.trace_id}
          onRowClick={openTrace}
          rowTestId={(r) => `trace-row-${r.trace_id}`}
          columns={[
            {
              key: "trace",
              header: "Trace",
              render: (r) => (
                <span className="font-mono text-[11px]">{r.trace_id.slice(0, 8)}</span>
              ),
            },
            {
              key: "kind",
              header: "Root kind",
              render: (r) => (
                <span className="text-zinc-500">{r.root_kind || "—"}</span>
              ),
            },
            {
              key: "status",
              header: "Status",
              render: (r) => (
                <Badge variant="outline" className="text-[10px]">
                  {r.status}
                </Badge>
              ),
            },
            {
              key: "started",
              header: "Started",
              render: (r) => (
                <span className="text-zinc-500">
                  {r.started_at ? dateTimeFormat.format(new Date(r.started_at)) : "—"}
                </span>
              ),
            },
          ]}
        />
      )}
    </PageContainer>
  );
}
