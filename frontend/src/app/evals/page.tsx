"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { FlaskConical } from "lucide-react";
import {
  Badge,
  Button,
  DataTable,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  EmptyState,
  ErrorState,
  Input,
  LoadingState,
  PageContainer,
  PageHeader,
  SearchInput,
} from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError } from "@/lib/errors";
import { useOrgStore } from "@/store/org";
import { useEvalDatasets, useEvalMutations } from "@/hooks/useEvals";
import { isEvalUnavailable, type EvalDataset } from "@/services/evals";

export default function EvalsPage() {
  const context = useOrgStore((s) => s.context);
  const isOrg = context.type === "org";
  const orgId = isOrg ? context.orgId : null;
  const router = useRouter();
  const mut = useEvalMutations();
  const [q, setQ] = useState("");
  const [createOpen, setCreateOpen] = useState(false);

  const list = useEvalDatasets();

  const rows = useMemo(() => {
    const items = list.data?.items ?? [];
    // Org scope is server-filtered via org_id when provided; without it the
    // backend returns personal + visible org rows, so the personal view
    // filters client-side (same pattern as the knowledge page).
    const scoped =
      context.type === "org" ? items : items.filter((d) => d.owner_org_id == null);
    const needle = q.trim().toLowerCase();
    if (!needle) return scoped;
    return scoped.filter((d) => d.name.toLowerCase().includes(needle));
  }, [list.data, q, context]);

  return (
    <>
      <PageContainer
        header={
          <PageHeader
            title="Evals"
            subtitle={
              isOrg
                ? `Organization datasets · ${context.orgName}`
                : "Personal datasets — items, runs, and failure analysis"
            }
            actions={
              <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="eval-new">
                New dataset
              </Button>
            }
          />
        }
        testId="evals-page"
      >
        <div className="flex flex-wrap items-center gap-2">
          <div className="min-w-48 flex-1">
            <SearchInput
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onClear={() => setQ("")}
              placeholder="Search datasets…"
              data-testid="eval-search"
            />
          </div>
        </div>

        {list.isPending ? (
          <LoadingState message="Loading datasets…" className="py-12" />
        ) : list.error && isEvalUnavailable(list.error) ? (
          <EmptyState
            icon={FlaskConical}
            title="Evals aren't available yet"
            description="The evals service is still rolling out. Your existing workflows keep working."
            testId="evals-unavailable"
            action={
              <Button size="sm" variant="outline" onClick={() => void list.refetch()}>
                Retry
              </Button>
            }
          />
        ) : list.error ? (
          <ErrorState
            title="Could not load datasets"
            message={parseApiError(list.error).message}
            onRetry={() => void list.refetch()}
          />
        ) : rows.length === 0 ? (
          <EmptyState
            icon={FlaskConical}
            title={(list.data?.items.length ?? 0) === 0 ? "No datasets yet" : "No matching datasets"}
            description={
              (list.data?.items.length ?? 0) === 0
                ? "Create a dataset, add items, then run it against a prompt or agent version."
                : "Adjust the search."
            }
            testId="no-datasets"
            action={
              (list.data?.items.length ?? 0) === 0 ? (
                <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="eval-new-empty">
                  New dataset
                </Button>
              ) : undefined
            }
          />
        ) : (
          <DataTable<EvalDataset>
            testId="evals-table"
            rows={rows}
            rowKey={(r) => r.id}
            onRowClick={(r) => router.push(`/evals/${r.id}`)}
            rowTestId={(r) => `eval-row-${r.id}`}
            columns={[
              {
                key: "name",
                header: "Dataset",
                render: (r) => (
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-zinc-900 dark:text-zinc-100">{r.name}</span>
                    {r.item_count != null && (
                      <Badge variant="secondary" className="text-[10px]">
                        {r.item_count} items
                      </Badge>
                    )}
                  </span>
                ),
              },
              {
                key: "owner",
                header: "Owner",
                render: (r) => (
                  <span className="text-zinc-500">
                    {r.owner_org_id ? "Organization" : "Personal"}
                  </span>
                ),
              },
              {
                key: "updated",
                header: "Updated",
                render: (r) => (
                  <span className="text-zinc-500">{r.updated_at ? new Date(r.updated_at).toLocaleString() : "—"}</span>
                ),
              },
              {
                key: "actions",
                header: "Actions",
                align: "right",
                render: (r) => (
                  <span className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 text-[11px]"
                      onClick={() => router.push(`/evals/${r.id}`)}
                      data-testid={`eval-open-${r.id}`}
                    >
                      Open
                    </Button>
                  </span>
                ),
              },
            ]}
          />
        )}
      </PageContainer>

      {createOpen && (
        <CreateDatasetDialog
          open={createOpen}
          ownerOrgId={orgId}
          onClose={() => setCreateOpen(false)}
        />
      )}
    </>
  );
}

function CreateDatasetDialog({
  open,
  ownerOrgId,
  onClose,
}: {
  open: boolean;
  ownerOrgId: string | null;
  onClose: () => void;
}) {
  const mut = useEvalMutations();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!name.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await mut.createDataset.mutateAsync({ name: name.trim(), owner_org_id: ownerOrgId });
      toast.success(`Dataset "${name.trim()}" created.`);
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="eval-create-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          New dataset
        </DialogTitle>
        <DialogDescription>Datasets start empty — add items next.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Name</span>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="support-regressions"
              data-testid="eval-name"
            />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="eval-create-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!name.trim() || busy} data-testid="eval-create-submit">
              {busy ? "Creating…" : "Create"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
