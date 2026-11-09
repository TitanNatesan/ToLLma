"use client";

import { Suspense, useCallback, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "@/lib/notify";
import { Plus, RefreshCw, ShieldAlert, Wallet } from "lucide-react";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import {
  Badge,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  LoadingState,
  PageContainer,
  PageHeader,
} from "@/components/ui";
import { cn } from "@/lib/utils";
import {
  budgetErrorMessage,
  createBudgetPool,
  deleteBudgetPool,
  isBudgetStatus,
  listBudgetPools,
  patchBudgetPool,
} from "@/services/budgets";
import type { BudgetPool } from "@/types/budgets";
import { useAuthStore } from "@/store/auth";
import { PoolDetail, PoolUsageBar } from "./components/PoolDetail";
import { PoolForm } from "./components/PoolForm";

/** Budget pools console: caps per scope+window with usage and an events ledger. */
function BudgetsPageInner() {
  const qc = useQueryClient();
  const [createOpen, setCreateOpen] = useState(false);
  const [editPool, setEditPool] = useState<BudgetPool | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<BudgetPool | null>(null);
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const userId = useAuthStore((s) => s.user?.id ?? null);

  const poolsQuery = useQuery({
    queryKey: ["budget-pools"],
    queryFn: listBudgetPools,
    refetchOnWindowFocus: true,
  });
  const pools = useMemo(() => poolsQuery.data ?? [], [poolsQuery.data]);

  // Deep link (?pool=): row clicks open the detail without navigating away.
  const poolParam = searchParams.get("pool");
  const detailsPool = pools.find((p) => p.id === poolParam) ?? null;

  const openDetails = useCallback(
    (pool: BudgetPool) => {
      const params = new URLSearchParams(searchParams.toString());
      params.set("pool", pool.id);
      router.replace(`${pathname}?${params.toString()}`, { scroll: false });
    },
    [searchParams, pathname, router],
  );
  const closeDetails = useCallback(() => {
    const params = new URLSearchParams(searchParams.toString());
    params.delete("pool");
    router.replace(`${pathname}?${params.toString()}`, { scroll: false });
  }, [searchParams, pathname, router]);

  const handleRefresh = useCallback(() => {
    void qc.invalidateQueries({ queryKey: ["budget-pools"] });
    void qc.invalidateQueries({ queryKey: ["budget-pool-events"] });
  }, [qc]);

  async function handleDelete() {
    if (!deleteTarget) return;
    try {
      await deleteBudgetPool(deleteTarget.id);
      await qc.invalidateQueries({ queryKey: ["budget-pools"] });
      if (poolParam === deleteTarget.id) closeDetails();
      setDeleteTarget(null);
      toast.success("Budget pool deleted");
    } catch (e) {
      toast.error("Could not delete the pool", { description: budgetErrorMessage(e) });
    }
  }

  return (
    <>
      <PageContainer
        header={
          <PageHeader
            title="Budgets"
            subtitle="Spend caps per scope and window — usage plus the threshold/reset ledger."
            badges={
              pools.length > 0 ? (
                <Badge variant="secondary" className="text-[10px]">
                  {pools.length}
                </Badge>
              ) : undefined
            }
            actions={
              <>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={handleRefresh}
                  disabled={poolsQuery.isFetching}
                >
                  <RefreshCw
                    className={cn("size-3.5", poolsQuery.isFetching && "animate-spin")}
                  />
                  Refresh
                </Button>
                <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="create-pool-button">
                  <Plus className="size-3.5" />
                  Create pool
                </Button>
              </>
            }
          />
        }
        testId="budgets-page"
      >
        {poolsQuery.isPending && <LoadingState message="Loading budget pools…" className="py-16" />}

        {!poolsQuery.isPending && poolsQuery.error && isBudgetStatus(poolsQuery.error, 403) && (
          <EmptyState
            icon={ShieldAlert}
            title="Budgets unavailable"
            description="Your account does not have permission to view budget pools."
            className="py-16"
            testId="pools-forbidden"
          />
        )}
        {!poolsQuery.isPending &&
          poolsQuery.error &&
          !isBudgetStatus(poolsQuery.error, 403) && (
            <ErrorState
              title="Could not load budget pools"
              message={budgetErrorMessage(poolsQuery.error)}
              onRetry={() => void poolsQuery.refetch()}
            />
          )}

        {!poolsQuery.isPending && !poolsQuery.error && pools.length === 0 && (
          <EmptyState
            icon={Wallet}
            title="No budget pools yet"
            description="Create a cap for a user, organization or key scope to start tracking spend against it."
            action={
              <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="create-pool-empty">
                <Plus className="size-3.5" />
                Create pool
              </Button>
            }
            className="py-16"
            testId="pools-empty"
          />
        )}

        {!poolsQuery.isPending && !poolsQuery.error && pools.length > 0 && (
          <DataTable
            columns={[
              {
                key: "scope",
                header: "Scope",
                render: (pool) => (
                  <span className="font-mono">
                    {pool.scope_type}
                    <span className="ml-1 text-zinc-400">· {pool.scope_id.slice(0, 8)}…</span>
                  </span>
                ),
              },
              {
                key: "window",
                header: "Window",
                render: (pool) => <span>{pool.window}</span>,
              },
              {
                key: "usage",
                header: "Usage",
                render: (pool) => <PoolUsageBar pool={pool} testId={`pool-usage-${pool.id}`} />,
              },
              {
                key: "notify",
                header: "Notify",
                align: "right",
                render: (pool) => <span className="tabular-nums">{pool.notify_at_pct}%</span>,
              },
            ]}
            rows={pools}
            rowKey={(pool) => pool.id}
            onRowClick={openDetails}
            rowTestId={(pool) => `pool-row-${pool.id}`}
            testId="pools-table"
          />
        )}
      </PageContainer>

      {createOpen && (
        <PoolForm
          mode="create"
          defaultScopeId={userId}
          onClose={() => setCreateOpen(false)}
          onCreate={async (values) => {
            await createBudgetPool(values);
            await qc.invalidateQueries({ queryKey: ["budget-pools"] });
            setCreateOpen(false);
            toast.success("Budget pool created");
          }}
        />
      )}

      {editPool && (
        <PoolForm
          mode="edit"
          pool={editPool}
          onClose={() => setEditPool(null)}
          onUpdate={async (id, values) => {
            await patchBudgetPool(id, values);
            await qc.invalidateQueries({ queryKey: ["budget-pools"] });
            setEditPool(null);
            toast.success("Budget pool updated");
          }}
        />
      )}

      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title="Delete this budget pool?"
        description="The cap is removed immediately. Settled spend history lives on in the ledgers — only the cap and its events go away."
        confirmLabel="Delete pool"
        onConfirm={handleDelete}
        onClose={() => setDeleteTarget(null)}
      />

      <PoolDetail
        pool={detailsPool}
        open={!!detailsPool}
        onClose={closeDetails}
        onEdit={(pool) => setEditPool(pool)}
        onDelete={setDeleteTarget}
      />
    </>
  );
}

export default function BudgetsPage() {
  // useSearchParams (?pool= deep link) needs a Suspense boundary or the
  // production build fails — same pattern as the api-keys page.
  return (
    <Suspense fallback={<LoadingState message="Loading budget pools…" className="py-16" />}>
      <BudgetsPageInner />
    </Suspense>
  );
}
