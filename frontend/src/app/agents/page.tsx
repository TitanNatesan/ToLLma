"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Bot, Plus } from "lucide-react";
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
  Select,
  Textarea,
} from "@/components/ui";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useOrgStore } from "@/store/org";
import { useAgentMutations, useAgents } from "@/hooks/useAgents";
import { isAgentUnavailable, type Agent } from "@/services/agents";

export default function AgentsPage() {
  const context = useOrgStore((s) => s.context);
  const isOrg = context.type === "org";
  const orgId = isOrg ? context.orgId : null;
  const router = useRouter();
  const mut = useAgentMutations();
  const [q, setQ] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Agent | null>(null);

  // Org context scopes the list by owner_org_id; personal scope (null) sends no owner filter.
  const list = useAgents({ owner_org_id: orgId });

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const items = list.data?.items ?? [];
    if (!needle) return items;
    return items.filter(
      (a) =>
        a.name.toLowerCase().includes(needle) ||
        (a.description ?? "").toLowerCase().includes(needle),
    );
  }, [list.data, q]);

  return (
    <>
      <PageContainer
        header={
          <PageHeader
            title="Agents"
            subtitle={
              isOrg
                ? `Organization agents · ${context.orgName}`
                : "Personal agents — versions, runs, and approvals"
            }
            badges={
              rows.length > 0 ? (
                <Badge variant="secondary" className="text-[10px]">
                  {rows.length}
                </Badge>
              ) : undefined
            }
            actions={
              <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="agent-new">
                <Plus className="size-3.5" />
                New agent
              </Button>
            }
          />
        }
        testId="agents-page"
      >
        <div className="flex flex-wrap items-center gap-2">
          <div className="min-w-48 flex-1">
            <SearchInput
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onClear={() => setQ("")}
              placeholder="Search agents…"
              data-testid="agent-search"
            />
          </div>
        </div>

        {list.isPending && <LoadingState message="Loading agents…" className="py-12" />}
        {list.error && isAgentUnavailable(list.error) && (
          <EmptyState
            icon={Bot}
            title="Agents aren't available yet"
            description="The agents service is still rolling out. Your existing workflows keep working."
            testId="agents-unavailable"
            action={
              <Button size="sm" variant="outline" onClick={() => void list.refetch()}>
                Retry
              </Button>
            }
          />
        )}
        {list.error && !isAgentUnavailable(list.error) && (
          <ErrorState
            title="Could not load agents"
            message={parseApiError(list.error).message}
            onRetry={() => void list.refetch()}
          />
        )}
        {!list.isPending && !list.error && rows.length === 0 && (
          <EmptyState
            icon={Bot}
            title={(list.data?.items.length ?? 0) === 0 ? "No agents yet" : "No matching agents"}
            description={
              (list.data?.items.length ?? 0) === 0
                ? "Create an agent, add a version with instructions, then publish it."
                : "Adjust the search."
            }
            testId="no-agents"
            action={
              (list.data?.items.length ?? 0) === 0 ? (
                <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="agent-new-empty">
                  New agent
                </Button>
              ) : undefined
            }
          />
        )}
        {!list.isPending && !list.error && rows.length > 0 && (
          <DataTable<Agent>
            testId="agents-table"
            rows={rows}
            rowKey={(r) => r.id}
            onRowClick={(r) => router.push(`/agents/${r.id}`)}
            rowTestId={(r) => `agent-row-${r.id}`}
            columns={[
              {
                key: "name",
                header: "Name",
                render: (r) => (
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-zinc-900 dark:text-zinc-100">{r.name}</span>
                    <Badge variant="secondary" className="text-[10px]">
                      {r.visibility}
                    </Badge>
                  </span>
                ),
              },
              {
                key: "version",
                header: "Active",
                render: (r) =>
                  r.active_version_no != null ? (
                    <Badge variant="outline" className="text-[10px]">
                      v{r.active_version_no}
                    </Badge>
                  ) : (
                    <span className="text-zinc-400">No published version</span>
                  ),
              },
              {
                key: "updated",
                header: "Updated",
                render: (r) => (
                  <span className="text-zinc-500">{new Date(r.updated_at).toLocaleString()}</span>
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
                      onClick={() => router.push(`/agents/${r.id}`)}
                      data-testid={`agent-open-${r.id}`}
                    >
                      Open
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                      onClick={() => setDeleteTarget(r)}
                      data-testid={`agent-delete-${r.id}`}
                    >
                      Delete
                    </Button>
                  </span>
                ),
              },
            ]}
          />
        )}
      </PageContainer>

      {createOpen && (
        <CreateAgentDialog
          open={createOpen}
          ownerOrgId={orgId}
          onClose={() => setCreateOpen(false)}
        />
      )}
      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title={`Delete “${deleteTarget?.name ?? ""}”?`}
        description="Versions and runs are retained for history. This cannot be undone."
        confirmLabel="Delete agent"
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await mut.remove.mutateAsync(deleteTarget.id);
            toast.success(`Agent "${deleteTarget.name}" deleted.`);
            setDeleteTarget(null);
          } catch (e) {
            toastApiError(e, { title: "Delete failed" });
            throw e;
          }
        }}
        onClose={() => setDeleteTarget(null)}
      />
    </>
  );
}

function CreateAgentDialog({
  open,
  ownerOrgId,
  onClose,
}: {
  open: boolean;
  ownerOrgId: string | null;
  onClose: () => void;
}) {
  const mut = useAgentMutations();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [visibility, setVisibility] = useState<"private" | "org">("private");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!name.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await mut.create.mutateAsync({
        name: name.trim(),
        description: description.trim() || null,
        visibility,
        owner_org_id: ownerOrgId,
      });
      toast.success(`Agent "${name.trim()}" created.`);
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="agent-create-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          New agent
        </DialogTitle>
        <DialogDescription>Agents start empty — add a version with instructions next.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Name</span>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="support-copilot"
              data-testid="agent-name"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Description (optional)</span>
            <Textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What this agent does…"
              data-testid="agent-description"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Visibility</span>
            <Select
              value={visibility}
              onChange={(e) => setVisibility(e.target.value as "private" | "org")}
              aria-label="Visibility"
              data-testid="agent-visibility"
            >
              <option value="private">Private</option>
              <option value="org">Organization</option>
            </Select>
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="agent-create-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!name.trim() || busy} data-testid="agent-create-submit">
              {busy ? "Creating…" : "Create"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
