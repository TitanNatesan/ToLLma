"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { FileText } from "lucide-react";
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
import { useOrgs } from "@/hooks/useOrgs";
import { useOrgStore } from "@/store/org";
import { usePromptMutations, usePrompts } from "@/hooks/usePrompts";
import { isPromptUnavailable, type PromptTemplate } from "@/services/prompts";

/** Resolve org read access. Write buttons stay visible; the server owns
 *  authz (404-oracle) and denials surface as toasts — never frontend gates. */
function usePromptScope() {
  const context = useOrgStore((st) => st.context);
  const isOrg = context.type === "org";
  const orgId = isOrg ? context.orgId : undefined;
  const orgs = useOrgs();
  const orgEntry = orgId ? (orgs.data ?? []).find((o) => o.id === orgId) : undefined;
  const canRead =
    !isOrg || !!orgEntry?.is_root || (orgEntry?.permissions ?? []).includes("Prompts.Read");
  return { isOrg, orgId, orgName: orgEntry?.name ?? null, orgsPending: orgs.isPending, canRead };
}

export default function PromptsPage() {
  const { isOrg, orgId, orgName, orgsPending, canRead } = usePromptScope();
  const router = useRouter();
  const mut = usePromptMutations();
  const [q, setQ] = useState("");
  const [archived, setArchived] = useState<"active" | "archived" | "all">("active");
  const [createOpen, setCreateOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<PromptTemplate | null>(null);

  const list = usePrompts(
    {
      owner_org_id: orgId ?? null,
      archived: archived === "all" ? undefined : archived === "archived",
    },
    { enabled: canRead },
  );

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const items = list.data?.items ?? [];
    if (!needle) return items;
    return items.filter(
      (t) =>
        t.name.toLowerCase().includes(needle) ||
        (t.description ?? "").toLowerCase().includes(needle),
    );
  }, [list.data, q]);

  if (isOrg && !orgsPending && !canRead) {
    return (
      <PageContainer testId="prompts-page">
        <EmptyState
          icon={FileText}
          title="Prompts"
          description="You need the Prompts.Read permission to view organization prompts."
          testId="prompts-denied"
        />
      </PageContainer>
    );
  }

  return (
    <PageContainer testId="prompts-page">
      <PageHeader
        title="Prompts"
        subtitle={isOrg ? `Organization templates · ${orgName ?? ""}` : "Personal templates"}
        actions={
          <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="prompt-new">
            New prompt
          </Button>
        }
      />
      <div className="flex flex-wrap items-center gap-2 px-4 pt-4">
        <div className="min-w-48 flex-1">
          <SearchInput
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onClear={() => setQ("")}
            placeholder="Search prompts…"
            data-testid="prompt-search"
          />
        </div>
        <Select
          value={archived}
          onChange={(e) => setArchived(e.target.value as typeof archived)}
          aria-label="Archive filter"
          data-testid="prompt-archived-filter"
        >
          <option value="active">Active</option>
          <option value="archived">Archived</option>
          <option value="all">All</option>
        </Select>
      </div>

      <div className="px-4">
        {list.isPending ? (
          <LoadingState message="Loading prompts…" className="py-12" />
        ) : list.error ? (
          isPromptUnavailable(list.error) ? (
            <EmptyState
              icon={FileText}
              title="Prompts aren't available yet"
              description="The prompts service is still rolling out. Your existing workflows keep working."
              testId="prompts-unavailable"
              action={
                <Button size="sm" variant="outline" onClick={() => void list.refetch()}>
                  Retry
                </Button>
              }
            />
          ) : (
            <ErrorState
              title="Could not load prompts"
              message={parseApiError(list.error).message}
              onRetry={() => void list.refetch()}
            />
          )
        ) : rows.length === 0 ? (
          <EmptyState
            icon={FileText}
            title={(list.data?.items.length ?? 0) === 0 ? "No prompts yet" : "No matching prompts"}
            description={
              (list.data?.items.length ?? 0) === 0
                ? "Create a template, iterate on drafts, then publish a version."
                : "Adjust the search or archive filter."
            }
            testId="no-prompts"
            action={
              (list.data?.items.length ?? 0) === 0 ? (
                <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="prompt-new-empty">
                  New prompt
                </Button>
              ) : undefined
            }
          />
        ) : (
          <DataTable<PromptTemplate>
            testId="prompts-table"
            rows={rows}
            rowKey={(r) => r.id}
            onRowClick={(r) => router.push(`/prompts/${r.id}`)}
            rowTestId={(r) => `prompt-row-${r.id}`}
            columns={[
              {
                key: "name",
                header: "Name",
                render: (r) => (
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-zinc-900 dark:text-zinc-100">{r.name}</span>
                    {r.is_archived && (
                      <Badge variant="secondary" className="text-[10px]">
                        Archived
                      </Badge>
                    )}
                    {isOrg ? (
                      <Badge variant="secondary" className="text-[10px]">
                        {orgName ?? "Organization"}
                      </Badge>
                    ) : (
                      <Badge variant="secondary" className="text-[10px]">
                        Personal
                      </Badge>
                    )}
                  </span>
                ),
              },
              {
                key: "version",
                header: "Current",
                render: (r) =>
                  r.current_version_no != null ? (
                    <Badge variant="outline" className="text-[10px]">
                      v{r.current_version_no}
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
                      onClick={() => router.push(`/prompts/${r.id}`)}
                      data-testid={`prompt-open-${r.id}`}
                    >
                      Open
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                      onClick={() => setDeleteTarget(r)}
                      data-testid={`prompt-delete-${r.id}`}
                    >
                      Delete
                    </Button>
                  </span>
                ),
              },
            ]}
          />
        )}
      </div>

      {createOpen && (
        <CreatePromptDialog
          open={createOpen}
          ownerOrgId={orgId ?? null}
          onClose={() => setCreateOpen(false)}
        />
      )}
      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title={`Delete “${deleteTarget?.name ?? ""}”?`}
        description="Published versions are retained for history. This cannot be undone."
        confirmLabel="Delete prompt"
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await mut.remove.mutateAsync(deleteTarget.id);
            toast.success(`Prompt "${deleteTarget.name}" deleted.`);
            setDeleteTarget(null);
          } catch (e) {
            toastApiError(e, { title: "Delete failed" });
            throw e;
          }
        }}
        onClose={() => setDeleteTarget(null)}
      />
    </PageContainer>
  );
}

function CreatePromptDialog({
  open,
  ownerOrgId,
  onClose,
}: {
  open: boolean;
  ownerOrgId: string | null;
  onClose: () => void;
}) {
  const mut = usePromptMutations();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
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
        owner_org_id: ownerOrgId,
      });
      toast.success(`Prompt "${name.trim()}" created.`);
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="prompt-create-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          New prompt
        </DialogTitle>
        <DialogDescription>Templates start empty — add a draft version next.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Name</span>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="summarize-ticket"
              data-testid="prompt-name"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Description (optional)</span>
            <Textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What this prompt is for…"
              data-testid="prompt-description"
            />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="prompt-create-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!name.trim() || busy} data-testid="prompt-create-submit">
              {busy ? "Creating…" : "Create"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
