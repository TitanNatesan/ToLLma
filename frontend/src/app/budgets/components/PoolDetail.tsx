"use client";

import { memo } from "react";
import { useQuery } from "@tanstack/react-query";
import { History, Pencil, Trash2, Wallet } from "lucide-react";
import { BudgetBar, fmtBudgetAmount } from "@/app/api-keys/components/BudgetBar";
import { fmtDateTime } from "@/app/api-keys/components/StatusPill";
import { Badge, Button, DetailPanel, EmptyState, ErrorState, LoadingState } from "@/components/ui";
import { budgetErrorMessage, listBudgetPoolEvents } from "@/services/budgets";
import type { BudgetPool, BudgetPoolEvent } from "@/types/budgets";

const KIND_LABEL: Record<string, string> = {
  threshold_exceeded: "Threshold exceeded",
  reset: "Window reset",
};

function Meta({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <p className="text-[10px] font-medium uppercase tracking-wider text-zinc-400">{label}</p>
      <p className="mt-0.5 truncate text-[11px] text-zinc-600 dark:text-zinc-300">{value}</p>
    </div>
  );
}

/** Usage meter for a pool: micro-USD spend against the Decimal cap. */
export function PoolUsageBar({ pool, testId = "pool-usage" }: { pool: BudgetPool; testId?: string }) {
  return (
    <BudgetBar
      cost={pool.spent_micros / 1_000_000}
      maxBudget={Number(pool.limit_usd)}
      windowLabel={pool.window === "calendar_month" ? "month" : "rolling"}
      size="md"
      testId={testId}
    />
  );
}

function EventsLedger({ poolId }: { poolId: string }) {
  const eventsQuery = useQuery({
    queryKey: ["budget-pool-events", poolId],
    queryFn: () => listBudgetPoolEvents(poolId),
    staleTime: 30_000,
  });

  if (eventsQuery.isPending) return <LoadingState message="Loading events…" />;
  if (eventsQuery.error) {
    return (
      <ErrorState
        title="Could not load events"
        message={budgetErrorMessage(eventsQuery.error)}
        onRetry={() => void eventsQuery.refetch()}
      />
    );
  }
  const events: BudgetPoolEvent[] = eventsQuery.data ?? [];
  if (events.length === 0) {
    return (
      <EmptyState
        icon={History}
        title="No events yet"
        description="Threshold breaches and window resets are recorded here."
        testId="pool-events-empty"
      />
    );
  }
  return (
    <ol className="space-y-1.5" data-testid="pool-events-list">
      {events.map((event) => (
        <li
          key={event.id}
          data-testid={`pool-event-${event.id}`}
          className="flex items-center justify-between gap-2 rounded-lg border border-zinc-200/80 px-2.5 py-1.5 text-[11px] dark:border-zinc-800/80"
        >
          <Badge variant={event.kind === "reset" ? "secondary" : "warning"} className="text-[10px]">
            {KIND_LABEL[event.kind] ?? event.kind}
          </Badge>
          <span className="truncate font-mono text-[10px] text-zinc-400" title={event.created_at}>
            {fmtDateTime(event.created_at)}
          </span>
        </li>
      ))}
    </ol>
  );
}

interface PoolDetailProps {
  pool: BudgetPool | null;
  open: boolean;
  onClose: () => void;
  onEdit: (pool: BudgetPool) => void;
  onDelete: (pool: BudgetPool) => void;
}

/** Read-only pool console: identity, usage meter and the append-only events ledger. */
export function PoolDetail({ pool, open, onClose, onEdit, onDelete }: PoolDetailProps) {
  if (!pool) return null;
  return (
    <PoolDetailContent key={pool.id} pool={pool} open={open} onClose={onClose} onEdit={onEdit} onDelete={onDelete} />
  );
}

const PoolDetailContent = memo(function PoolDetailContent({
  pool,
  open,
  onClose,
  onEdit,
  onDelete,
}: {
  pool: BudgetPool;
  open: boolean;
  onClose: () => void;
  onEdit: (p: BudgetPool) => void;
  onDelete: (p: BudgetPool) => void;
}) {
  return (
    <DetailPanel
      open={open}
      onClose={onClose}
      width="min(96vw, 640px)"
      title={
        <span className="flex items-center gap-2">
          <Wallet className="size-3.5 text-zinc-400" />
          {pool.scope_type} pool
        </span>
      }
      subtitle={<span className="font-mono">{fmtBudgetAmount(Number(pool.limit_usd))} · {pool.window}</span>}
      actions={
        <>
          <Button size="sm" variant="outline" onClick={() => onEdit(pool)} data-testid="pool-edit-button">
            <Pencil className="size-3.5" />
            Edit
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => onDelete(pool)}
            data-testid="pool-delete-button"
            className="text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
            aria-label="Delete pool"
          >
            <Trash2 className="size-3.5" />
          </Button>
        </>
      }
      testId="pool-details-panel"
      backdropTestId="pool-details-backdrop"
      label={`Details for ${pool.scope_type} pool`}
    >
      <div className="space-y-4">
        <div className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-800">
          <p className="text-[10px] font-medium uppercase tracking-wider text-zinc-400">Usage</p>
          <div className="mt-2">
            <PoolUsageBar pool={pool} />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 rounded-xl border border-zinc-200 p-3 dark:border-zinc-800 sm:grid-cols-2">
          <Meta label="Scope" value={<span className="font-mono">{pool.scope_type} · {pool.scope_id}</span>} />
          <Meta label="Window" value={pool.window} />
          <Meta label="Limit" value={fmtBudgetAmount(Number(pool.limit_usd))} />
          <Meta label="Notify at" value={`${pool.notify_at_pct}%`} />
          <Meta label="Created" value={fmtDateTime(pool.created_at)} />
          <Meta label="Updated" value={fmtDateTime(pool.updated_at)} />
        </div>

        <div className="space-y-2">
          <h3 className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
            Events ledger
          </h3>
          <EventsLedger poolId={pool.id} />
        </div>
      </div>
    </DetailPanel>
  );
});
