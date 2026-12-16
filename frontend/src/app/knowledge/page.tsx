"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Database } from "lucide-react";
import {
  Badge,
  Button,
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
} from "@/components/ui";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useOrgs } from "@/hooks/useOrgs";
import { useOrgStore } from "@/store/org";
import { useKbMutations, useKbs } from "@/hooks/useKnowledge";
import { useEmbeddingDefault, useEmbeddingModels } from "@/hooks/useProviderCapabilities";
import { isKbUnavailable, type KnowledgeBase } from "@/services/knowledge";
import type { EmbeddingModel } from "@/services/providerCapabilities";

/** Resolve org scope. Write buttons stay visible; the server owns authz
 *  (404-oracle) and denials surface as toasts — never frontend gates. */
function useKbScope() {
  const context = useOrgStore((st) => st.context);
  const isOrg = context.type === "org";
  const orgId = isOrg ? context.orgId : undefined;
  const orgs = useOrgs();
  // The orgs list only returns active memberships, which is the backend KB
  // gate (there is no KB permission group); no client-side permission code.
  const orgEntry = orgId ? (orgs.data ?? []).find((o) => o.id === orgId) : undefined;
  const canRead = !isOrg || !!orgEntry;
  return { isOrg, orgId, orgName: orgEntry?.name ?? null, orgsPending: orgs.isPending, canRead };
}

export default function KnowledgePage() {
  const { isOrg, orgId, orgName, orgsPending, canRead } = useKbScope();
  const router = useRouter();
  const mut = useKbMutations();
  const [q, setQ] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<KnowledgeBase | null>(null);

  // Org scope is server-filtered via owner_org_id; without it the backend
  // returns personal + org rows, so the personal view filters client-side.
  const list = useKbs(orgId ? { owner_org_id: orgId } : {}, { enabled: canRead });

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const items = list.data?.items ?? [];
    const scoped = isOrg ? items : items.filter((kb) => kb.owner_org_id == null);
    if (!needle) return scoped;
    return scoped.filter((kb) => kb.name.toLowerCase().includes(needle));
  }, [list.data, q, isOrg]);

  if (isOrg && !orgsPending && !canRead) {
    return (
      <PageContainer testId="knowledge-page">
        <EmptyState
          icon={Database}
          title="Knowledge bases"
          description="You need an active membership in this organization to view its knowledge bases."
          testId="knowledge-denied"
        />
      </PageContainer>
    );
  }

  return (
    <PageContainer testId="knowledge-page">
      <PageHeader
        title="Knowledge"
        subtitle={isOrg ? `Organization bases · ${orgName ?? ""}` : "Personal knowledge bases"}
        actions={
          <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="kb-new">
            New knowledge base
          </Button>
        }
      />
      <div className="flex flex-wrap items-center gap-2 px-4 pt-4">
        <div className="min-w-48 flex-1">
          <SearchInput
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onClear={() => setQ("")}
            placeholder="Search knowledge bases…"
            data-testid="kb-search"
          />
        </div>
      </div>

      <div className="px-4">
        {list.isPending ? (
          <LoadingState message="Loading knowledge bases…" className="py-12" />
        ) : list.error ? (
          isKbUnavailable(list.error) ? (
            <EmptyState
              icon={Database}
              title="Knowledge bases aren't available yet"
              description="The knowledge service is still rolling out. Your existing workflows keep working."
              testId="kb-unavailable"
              action={
                <Button size="sm" variant="outline" onClick={() => void list.refetch()}>
                  Retry
                </Button>
              }
            />
          ) : (
            <ErrorState
              title="Could not load knowledge bases"
              message={parseApiError(list.error).message}
              onRetry={() => void list.refetch()}
            />
          )
        ) : rows.length === 0 ? (
          <EmptyState
            icon={Database}
            title={(list.data?.items.length ?? 0) === 0 ? "No knowledge bases yet" : "No matching bases"}
            description={
              (list.data?.items.length ?? 0) === 0
                ? "Create a base, upload documents, then tune retrieval."
                : "Adjust the search."
            }
            testId="no-kbs"
            action={
              (list.data?.items.length ?? 0) === 0 ? (
                <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="kb-new-empty">
                  New knowledge base
                </Button>
              ) : undefined
            }
          />
        ) : (
          <div className="flex flex-col gap-2 py-2" data-testid="kb-list">
            {rows.map((kb) => (
              <div
                key={kb.id}
                data-testid={`kb-row-${kb.id}`}
                className="flex items-center justify-between gap-3 rounded-lg border border-zinc-200 bg-white px-3 py-2.5 dark:border-zinc-800 dark:bg-zinc-950"
              >
                <span className="flex min-w-0 flex-wrap items-center gap-2">
                  <span className="truncate font-medium text-zinc-900 dark:text-zinc-100">
                    {kb.name}
                  </span>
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
                <span className="flex shrink-0 items-center gap-1">
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 text-[11px]"
                    onClick={() => router.push(`/knowledge/${kb.id}`)}
                    data-testid={`kb-open-${kb.id}`}
                  >
                    Open
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                    onClick={() => setDeleteTarget(kb)}
                    data-testid={`kb-delete-${kb.id}`}
                  >
                    Delete
                  </Button>
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {createOpen && (
        <CreateKbDialog
          open={createOpen}
          ownerOrgId={orgId ?? null}
          onClose={() => setCreateOpen(false)}
        />
      )}
      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title={`Delete “${deleteTarget?.name ?? ""}”?`}
        description="The base, its documents, and indexed chunks are soft-deleted. Retrieval stops immediately. This cannot be undone."
        confirmLabel="Delete knowledge base"
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await mut.remove.mutateAsync(deleteTarget.id);
            toast.success(`Knowledge base "${deleteTarget.name}" deleted.`);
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

/** Backend pin gate: active row whose dimensions were verified by the probe. */
function isServableEmbeddingModel(m: EmbeddingModel): boolean {
  return m.is_active === true && m.status === "active" && m.dimensions != null;
}

function unservableSuffix(m: EmbeddingModel): string {
  if (m.is_active !== true || m.status !== "active") return " · inactive";
  return " · unverified";
}

function CreateKbDialog({
  open,
  ownerOrgId,
  onClose,
}: {
  open: boolean;
  ownerOrgId: string | null;
  onClose: () => void;
}) {
  const mut = useKbMutations();
  const modelsQuery = useEmbeddingModels(true);
  const defaultQuery = useEmbeddingDefault(true);
  const [name, setName] = useState("");
  const [embeddingModelId, setEmbeddingModelId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const rows = modelsQuery.data ?? [];
  const servable = rows.filter(isServableEmbeddingModel);
  const registryLoading = Boolean(modelsQuery.isPending || defaultQuery.isPending);
  const registryError = modelsQuery.isError === true;
  const defaultModelId = (() => {
    const preferredId = defaultQuery.data?.id;
    const preferred = preferredId
      ? servable.find((m) => m.id === preferredId)
      : undefined;
    return (preferred ?? servable[0])?.id ?? "";
  })();
  const selectedModelId =
    embeddingModelId && servable.some((m) => m.id === embeddingModelId)
      ? embeddingModelId
      : defaultModelId;
  const registryEmpty = !registryLoading && !registryError && rows.length === 0;
  const registryUnservable =
    !registryLoading && !registryError && rows.length > 0 && servable.length === 0;
  const createDisabled =
    !name.trim() || !selectedModelId || registryLoading || registryError || busy;

  async function submit() {
    if (!name.trim() || !selectedModelId || registryLoading || registryError || busy) return;
    setBusy(true);
    setError(null);
    try {
      await mut.create.mutateAsync({
        name: name.trim(),
        embedding_model_id: selectedModelId,
        owner_org_id: ownerOrgId,
      });
      toast.success(`Knowledge base "${name.trim()}" created.`);
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="kb-create-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          New knowledge base
        </DialogTitle>
        <DialogDescription>Bases start empty — upload documents next.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Name</span>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="support-docs"
              data-testid="kb-name"
            />
          </label>
          {registryLoading ? (
            <p className="text-[11px] text-zinc-500" data-testid="kb-embedding-loading">
              Loading embedding models…
            </p>
          ) : registryError ? (
            <p
              className="rounded-md border border-red-500/30 bg-red-500/10 p-2 text-xs text-red-700 dark:text-red-300"
              data-testid="kb-embedding-error"
              role="alert"
            >
              Could not load embedding models. Try again.
            </p>
          ) : registryEmpty ? (
            <p
              className="rounded-md border border-amber-500/30 bg-amber-500/10 p-2 text-xs text-amber-700 dark:text-amber-300"
              data-testid="kb-embedding-empty"
              role="status"
            >
              No embedding models are registered yet. An administrator must register an embedding
              model (Providers → embeddings) before you can create a knowledge base.
            </p>
          ) : registryUnservable ? (
            <p
              className="rounded-md border border-amber-500/30 bg-amber-500/10 p-2 text-xs text-amber-700 dark:text-amber-300"
              data-testid="kb-embedding-unservable"
              role="status"
            >
              No embedding model is active and verified. An administrator must activate and test an
              embedding model (Providers → embeddings) before you can create a knowledge base.
            </p>
          ) : (
            <label className="flex flex-col gap-1 text-sm" htmlFor="kb-embedding-model">
              <span className="font-medium">Embedding model</span>
              <Select
                id="kb-embedding-model"
                value={selectedModelId}
                onChange={(e) => setEmbeddingModelId(e.target.value)}
                aria-label="Embedding model"
                data-testid="kb-embedding-model"
              >
                {rows.map((m) => {
                  const available = isServableEmbeddingModel(m);
                  return (
                    <option key={m.id} value={m.id} disabled={!available}>
                      {m.model_key}
                      {m.provider ? ` · ${m.provider}` : ""}
                      {available ? "" : unservableSuffix(m)}
                    </option>
                  );
                })}
              </Select>
              <span className="text-[11px] text-zinc-500">
                Used to embed documents and queries for retrieval.
              </span>
            </label>
          )}
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="kb-create-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={() => void submit()}
              disabled={createDisabled}
              data-testid="kb-create-submit"
            >
              {busy ? "Creating…" : "Create"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
