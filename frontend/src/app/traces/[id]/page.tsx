"use client";

import { Suspense, useMemo } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Activity, GitBranch } from "lucide-react";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  ErrorState,
  LoadingState,
  PageContainer,
  PageHeader,
} from "@/components/ui";
import { useOrgStore } from "@/store/org";
import { useAuthStore } from "@/store/auth";
import { parseApiError } from "@/lib/errors";
import { useTrace } from "@/hooks/useTraces";
import { buildSpanTree, isTraceUnavailable, type SpanNode } from "@/services/traces";

const usdFormat = new Intl.NumberFormat(undefined, {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 4,
  maximumFractionDigits: 4,
});
const dateTimeFormat = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

function formatCost(cost: string | number | null): string {
  if (cost === null) return "—";
  const n = typeof cost === "number" ? cost : Number(cost);
  if (!Number.isFinite(n)) return String(cost);
  return usdFormat.format(n);
}

function formatLatency(ms: number | null): string {
  if (ms === null) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${Math.round(ms)}ms`;
}

function TraceDetailInner() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const id = decodeURIComponent(params.id);
  const context = useOrgStore((s) => s.context);
  const userId = useAuthStore((s) => s.user?.id ?? "");

  // The detail read requires scope_type; it rides the URL from the list page
  // (falling back to the workspace scope when opened via deep link).
  const scopeType =
    searchParams.get("scope_type") || (context.type === "org" ? "org" : "user");
  const scopeId =
    searchParams.get("scope_id") || (context.type === "org" ? context.orgId : userId) || undefined;
  const scope = useMemo(
    () => ({ scope_type: scopeType, scope_id: scopeId }),
    [scopeType, scopeId],
  );
  const detail = useTrace(id, scope);

  const tree = useMemo(
    () => (detail.data ? buildSpanTree(detail.data.spans) : []),
    [detail.data],
  );

  return (
    <PageContainer
      header={
        <PageHeader
          title={
            <span className="flex items-center gap-2">
              <Link
                href="/traces"
                aria-label="Back to traces"
                data-testid="trace-back"
                className="flex size-7 items-center justify-center rounded-md text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
              >
                <GitBranch className="size-4 rotate-90" />
              </Link>
              <span className="font-mono text-sm">{id.slice(0, 12)}</span>
            </span>
          }
          subtitle="Trace detail — spans with usage, cost, and latency. Refs only, never content."
        />
      }
      testId="trace-detail-page"
    >
      {detail.isPending ? (
        <LoadingState message="Loading trace…" className="py-12" />
      ) : detail.error && isTraceUnavailable(detail.error) ? (
        <EmptyState
          icon={Activity}
          title="Trace not found"
          description="It may be purged by retention or hidden by scope."
          testId="trace-unavailable"
        />
      ) : detail.error ? (
        <ErrorState
          title="Could not load trace"
          message={parseApiError(detail.error).message}
          onRetry={() => void detail.refetch()}
        />
      ) : !detail.data ? (
        <EmptyState icon={Activity} title="Trace not found" testId="trace-missing" />
      ) : (
        <>
          <TraceSummaryCard
            traceId={detail.data.trace.trace_id}
            rootKind={detail.data.trace.root_kind}
            status={detail.data.trace.status}
            spanCount={detail.data.span_count ?? detail.data.spans.length}
            startedAt={detail.data.trace.started_at}
            finishedAt={detail.data.trace.finished_at}
          />
          <Card data-testid="trace-spans-card">
            <CardHeader>
              <CardTitle className="text-sm">
                Spans{" "}
                {detail.data.spans.length > 0 && (
                  <Badge variant="secondary" className="ml-1 text-[10px]">
                    {detail.data.spans.length}
                  </Badge>
                )}
              </CardTitle>
            </CardHeader>
            <CardContent>
              {detail.data.spans.length === 0 ? (
                <EmptyState
                  icon={Activity}
                  title="No spans recorded"
                  description="This trace has no spans yet."
                  testId="no-spans"
                />
              ) : (
                <div className="flex flex-col gap-1.5" data-testid="trace-spans">
                  {flatten(tree).map(({ node }) => (
                    <SpanRow key={node.span.span_id} node={node} />
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </PageContainer>
  );
}

export default function TraceDetailPage() {
  // useSearchParams requires a Suspense boundary for a passing production build.
  return (
    <Suspense fallback={<LoadingState message="Loading trace…" className="py-12" />}>
      <TraceDetailInner />
    </Suspense>
  );
}

/** Pre-order flatten preserving tree order (parents before children). */
function flatten(roots: SpanNode[]): { node: SpanNode }[] {
  const out: { node: SpanNode }[] = [];
  const walk = (nodes: SpanNode[]) => {
    for (const node of nodes) {
      out.push({ node });
      walk(node.children);
    }
  };
  walk(roots);
  return out;
}

function TraceSummaryCard({
  traceId,
  rootKind,
  status,
  spanCount,
  startedAt,
  finishedAt,
}: {
  traceId: string;
  rootKind: string;
  status: string;
  spanCount: number;
  startedAt: string;
  finishedAt: string | null;
}) {
  return (
    <Card data-testid="trace-summary">
      <CardContent className="flex flex-wrap items-center gap-2 py-3 text-xs">
        <Badge variant="outline" className="font-mono text-[10px]" data-testid="trace-id">
          {traceId}
        </Badge>
        {rootKind && (
          <Badge variant="secondary" className="text-[10px]">
            {rootKind}
          </Badge>
        )}
        <Badge variant="secondary" className="text-[10px]">
          {status}
        </Badge>
        <Badge variant="secondary" className="text-[10px]">
          {spanCount} spans
        </Badge>
        <span className="text-zinc-500">
          {startedAt ? dateTimeFormat.format(new Date(startedAt)) : ""}
          {finishedAt ? ` → ${dateTimeFormat.format(new Date(finishedAt))}` : ""}
        </span>
      </CardContent>
    </Card>
  );
}

function SpanRow({ node }: { node: SpanNode }) {
  const s = node.span;
  return (
    <div
      data-testid={`span-${s.span_id}`}
      className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-zinc-200 px-3 py-2 text-xs dark:border-zinc-800"
      style={{ marginLeft: Math.min(node.depth, 6) * 16 }}
    >
      <span className="min-w-0 flex-1 truncate font-medium text-zinc-900 dark:text-zinc-100" title={s.name}>
        {s.name}
        <span className="ml-2 font-mono text-[10px] font-normal text-zinc-500">
          {s.span_id.slice(0, 8)}
        </span>
      </span>
      <span className="flex flex-wrap items-center gap-1.5">
        {s.kind && (
          <Badge variant="secondary" className="text-[10px]">
            {s.kind}
          </Badge>
        )}
        <Badge variant="outline" className="text-[10px]">
          {s.status}
        </Badge>
        <span className="text-zinc-500">{formatLatency(s.latency_ms)}</span>
        <span className="text-zinc-500">{s.total_tokens?.toLocaleString() ?? "—"} tok</span>
        <span className="text-zinc-500">{formatCost(s.total_cost)}</span>
        {s.error_code && (
          <Badge variant="destructive" className="text-[10px]">
            {s.error_code}
          </Badge>
        )}
        {s.prompt_log_id && (
          <span className="font-mono text-[10px] text-zinc-500" title={`Prompt log ${s.prompt_log_id}`}>
            log {s.prompt_log_id.slice(0, 8)}
          </span>
        )}
        {s.session_key && (
          <span className="font-mono text-[10px] text-zinc-500" title={`Session ${s.session_key}`}>
            sess {s.session_key.slice(0, 8)}
          </span>
        )}
      </span>
    </div>
  );
}
