"use client";

import { useMemo, useState } from "react";
import { Brain } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Checkbox,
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
import { useAuthStore } from "@/store/auth";
import { useMemoryFacts, useMemoryMutations } from "@/hooks/useMemory";
import {
  MEMORY_SCOPES,
  MEMORY_STATUSES,
  isMemoryUnavailable,
  type MemoryFact,
  type RecallHit,
} from "@/services/memory";

function useDefaultScope(): { scopeType: string; scopeId: string } {
  const context = useOrgStore((s) => s.context);
  const userId = useAuthStore((s) => s.user?.id ?? "");
  if (context.type === "org") return { scopeType: "org", scopeId: context.orgId };
  return { scopeType: "user", scopeId: userId };
}

const importanceFormat = new Intl.NumberFormat(undefined, {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const scoreFormat = new Intl.NumberFormat(undefined, {
  minimumFractionDigits: 3,
  maximumFractionDigits: 3,
});
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

function statusVariant(status: string): "secondary" | "outline" | "destructive" | "success" {
  if (status === "active") return "success";
  if (status === "corrected") return "secondary";
  if (status === "deleted") return "destructive";
  return "outline";
}

export default function MemoryPage() {
  const defaults = useDefaultScope();
  const context = useOrgStore((s) => s.context);
  const isOrg = context.type === "org";
  const mut = useMemoryMutations();

  const [scopeType, setScopeType] = useState(defaults.scopeType);
  const [scopeId, setScopeId] = useState(defaults.scopeId);
  const [status, setStatus] = useState("all");
  const [q, setQ] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [correctTarget, setCorrectTarget] = useState<MemoryFact | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<MemoryFact | null>(null);

  const params = useMemo(
    () => ({
      scope_type: scopeType,
      scope_id: scopeId,
      limit: 50,
      status: status === "all" ? undefined : status,
    }),
    [scopeType, scopeId, status],
  );
  const list = useMemoryFacts(params, { enabled: scopeId.trim() !== "" });

  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const items = list.data?.items ?? [];
    if (!needle) return items;
    return items.filter((f) => (f.content ?? "").toLowerCase().includes(needle));
  }, [list.data, q]);

  return (
    <>
      <PageContainer
        header={
          <PageHeader
            title="Memory"
            subtitle={
              isOrg
                ? `Organization facts · ${context.orgName}`
                : "Personal facts — corrections mint new versions, deletes tombstone"
            }
            actions={
              <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="memory-new">
                New fact
              </Button>
            }
          />
        }
        testId="memory-page"
      >
        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={scopeType}
            onChange={(e) => setScopeType(e.target.value)}
            aria-label="Scope type"
            data-testid="memory-scope-type"
            className="w-28"
          >
            {MEMORY_SCOPES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
          <Input
            value={scopeId}
            onChange={(e) => setScopeId(e.target.value)}
            placeholder="Scope ID"
            aria-label="Scope ID"
            data-testid="memory-scope-id"
            className="w-64"
          />
          <Select
            value={status}
            onChange={(e) => setStatus(e.target.value)}
            aria-label="Status"
            data-testid="memory-status"
            className="w-32"
          >
            <option value="all">all statuses</option>
            {MEMORY_STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
          <div className="min-w-48 flex-1">
            <SearchInput
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onClear={() => setQ("")}
              placeholder="Filter facts…"
              data-testid="memory-search"
            />
          </div>
        </div>

        {scopeId.trim() === "" ? (
          <EmptyState
            icon={Brain}
            title="Pick a scope"
            description="Enter a scope ID (user, organization, or agent) to list its facts."
            testId="memory-no-scope"
          />
        ) : list.isPending ? (
          <LoadingState message="Loading facts…" className="py-12" />
        ) : list.error && isMemoryUnavailable(list.error) ? (
          <EmptyState
            icon={Brain}
            title="Memory isn't available yet"
            description="The memory service is still rolling out. Your existing workflows keep working."
            testId="memory-unavailable"
            action={
              <Button size="sm" variant="outline" onClick={() => void list.refetch()}>
                Retry
              </Button>
            }
          />
        ) : list.error ? (
          <ErrorState
            title="Could not load facts"
            message={parseApiError(list.error).message}
            onRetry={() => void list.refetch()}
          />
        ) : rows.length === 0 ? (
          <EmptyState
            icon={Brain}
            title={(list.data?.items.length ?? 0) === 0 ? "No facts yet" : "No matching facts"}
            description={
              (list.data?.items.length ?? 0) === 0
                ? "Save a fact, then preview recall before wiring it into an agent."
                : "Adjust the search."
            }
            testId="no-facts"
            action={
              (list.data?.items.length ?? 0) === 0 ? (
                <Button size="sm" onClick={() => setCreateOpen(true)} data-testid="memory-new-empty">
                  New fact
                </Button>
              ) : undefined
            }
          />
        ) : (
          <DataTable<MemoryFact>
            testId="memory-table"
            rows={rows}
            rowKey={(r) => r.id}
            rowTestId={(r) => `memory-row-${r.id}`}
            columns={[
              {
                key: "content",
                header: "Fact",
                render: (r) => (
                  <span className="block max-w-md truncate" title={r.content ?? ""}>
                    {r.content ?? <span className="text-zinc-400">Restricted</span>}
                  </span>
                ),
              },
              {
                key: "importance",
                header: "Importance",
                render: (r) => (
                  <span className="text-zinc-500">
                    {r.importance != null ? importanceFormat.format(r.importance) : "—"}
                  </span>
                ),
              },
              {
                key: "status",
                header: "Status",
                render: (r) => (
                  <Badge variant={statusVariant(r.status)} className="text-[10px]">
                    {r.status}
                  </Badge>
                ),
              },
              {
                key: "expires",
                header: "Expires",
                render: (r) => (
                  <span className="text-zinc-500">
                    {r.expires_at ? dateFormat.format(new Date(r.expires_at)) : "never"}
                  </span>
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
                      onClick={() => setCorrectTarget(r)}
                      disabled={r.status === "deleted"}
                      data-testid={`memory-correct-${r.id}`}
                    >
                      Correct
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                      onClick={() => setDeleteTarget(r)}
                      disabled={r.status === "deleted"}
                      data-testid={`memory-delete-${r.id}`}
                    >
                      Delete
                    </Button>
                  </span>
                ),
              },
            ]}
          />
        )}

        <RecallPreviewPanel scopeType={scopeType} scopeId={scopeId} />
      </PageContainer>

      {createOpen && (
        <CreateFactDialog
          open={createOpen}
          scopeType={scopeType}
          scopeId={scopeId}
          onClose={() => setCreateOpen(false)}
        />
      )}
      {correctTarget && (
        <CorrectFactDialog fact={correctTarget} onClose={() => setCorrectTarget(null)} />
      )}
      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title="Delete this fact?"
        description="The row is kept as a tombstone and the vector point is removed. Retrieval stops immediately. This cannot be undone."
        confirmLabel="Delete fact"
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await mut.remove.mutateAsync(deleteTarget.id);
            toast.success("Fact deleted (tombstoned).");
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

function CreateFactDialog({
  open,
  scopeType,
  scopeId,
  onClose,
}: {
  open: boolean;
  scopeType: string;
  scopeId: string;
  onClose: () => void;
}) {
  const mut = useMemoryMutations();
  const [content, setContent] = useState("");
  const [importance, setImportance] = useState("");
  const [expiresAt, setExpiresAt] = useState("");
  const [sensitive, setSensitive] = useState(false);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!content.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      // Backend MemoryCreate clamps importance to 0..1 (422 outside).
      const importanceNum = importance.trim() === "" ? null : Number(importance);
      if (
        importance.trim() !== "" &&
        (!Number.isFinite(importanceNum) || importanceNum! < 0 || importanceNum! > 1)
      ) {
        setError("Importance must be a number between 0 and 1.");
        return;
      }
      // Backend 422s on sensitive&&!consent — fail fast in the UI too.
      if (sensitive && !consent) {
        setError("Sensitive facts require explicit consent.");
        return;
      }
      await mut.create.mutateAsync({
        scope_type: scopeType,
        scope_id: scopeId,
        content: content.trim(),
        // Omit when blank so the server default (0.5) applies; explicit null 422s.
        ...(importance.trim() === "" ? {} : { importance: importanceNum }),
        expires_at: expiresAt.trim() || null,
        // Agent-scoped facts ride their agent id; the backend validates it.
        agent_id: scopeType === "agent" ? scopeId : null,
        sensitive,
        consent: sensitive ? consent : false,
      });
      toast.success("Fact saved.");
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="memory-create-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          New fact
        </DialogTitle>
        <DialogDescription>
          Saved under {scopeType} scope. Expiry is optional — facts without one persist until corrected or deleted.
        </DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Content</span>
            <Textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="The user prefers concise summaries…"
              data-testid="memory-content"
            />
          </label>
          <div className="flex gap-2">
            <label className="flex flex-1 flex-col gap-1 text-sm">
              <span className="font-medium">Importance (optional)</span>
              <Input
                value={importance}
                onChange={(e) => setImportance(e.target.value)}
                placeholder="0.5 (0–1)"
                inputMode="decimal"
                data-testid="memory-importance"
              />
            </label>
            <label className="flex flex-1 flex-col gap-1 text-sm">
              <span className="font-medium">Expires (optional)</span>
              <Input
                type="date"
                value={expiresAt}
                onChange={(e) => setExpiresAt(e.target.value)}
                data-testid="memory-expires"
              />
            </label>
          </div>
          <Checkbox
            id="memory-sensitive"
            checked={sensitive}
            onChange={(e) => setSensitive(e.target.checked)}
            label="Contains sensitive personal data"
            data-testid="memory-sensitive"
          />
          {sensitive && (
            <Checkbox
              id="memory-consent"
              checked={consent}
              onChange={(e) => setConsent(e.target.checked)}
              label="I confirm I have consent to store this sensitive fact."
              data-testid="memory-consent"
            />
          )}
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="memory-create-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!content.trim() || busy || (sensitive && !consent)} data-testid="memory-create-submit">
              {busy ? "Saving…" : "Save"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function CorrectFactDialog({ fact, onClose }: { fact: MemoryFact; onClose: () => void }) {
  const mut = useMemoryMutations();
  const [content, setContent] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!content.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await mut.correct.mutateAsync({ id: fact.id, content: content.trim() });
      toast.success("Correction saved as a new version.");
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="memory-correct-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          Correct fact
        </DialogTitle>
        <DialogDescription>
          Corrections mint a new fact row — the old version is kept with status corrected. Never edited in place.
        </DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <div className="rounded-md bg-zinc-100 px-3 py-2 text-xs text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400">
            {fact.content ?? "Restricted"}
          </div>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Corrected content</span>
            <Textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="The corrected fact…"
              data-testid="memory-correct-content"
            />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="memory-correct-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!content.trim() || busy} data-testid="memory-correct-submit">
              {busy ? "Saving…" : "Save correction"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function RecallPreviewPanel({ scopeType, scopeId }: { scopeType: string; scopeId: string }) {
  const mut = useMemoryMutations();
  const [query, setQuery] = useState("");
  const [includeSensitive, setIncludeSensitive] = useState(false);
  const [consent, setConsent] = useState(false);
  const [hits, setHits] = useState<RecallHit[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    if (!query.trim() || mut.preview.isPending) return;
    setError(null);
    try {
      // Sensitive facts stay hidden unless both flags are set (backend default).
      const result = await mut.preview.mutateAsync({
        scope_type: scopeType,
        scope_id: scopeId,
        query: query.trim(),
        top_k: 5,
        include_sensitive: includeSensitive,
        consent: includeSensitive ? consent : false,
      });
      setHits(result);
    } catch (e) {
      setError(parseApiError(e).message);
    }
  }

  return (
    <Card data-testid="recall-preview">
      <CardHeader>
        <CardTitle className="text-sm">Recall preview</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <p className="text-xs text-zinc-500">
          Read-only preview for the agent builder — same tenant-first filter as runtime recall. Nothing is stored.
        </p>
        <label htmlFor="recall-query" className="text-xs font-medium text-zinc-700 dark:text-zinc-300">
          Query
        </label>
        <div className="flex gap-2">
          <Input
            id="recall-query"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void run();
            }}
            placeholder="What does the user prefer?"
            data-testid="recall-query"
            className="flex-1"
          />
          <Button
            size="sm"
            onClick={() => void run()}
            disabled={!query.trim() || mut.preview.isPending || scopeId.trim() === ""}
            data-testid="recall-run"
          >
            {mut.preview.isPending ? "Searching…" : "Preview"}
          </Button>
        </div>
        <Checkbox
          id="recall-include-sensitive"
          checked={includeSensitive}
          onChange={(e) => setIncludeSensitive(e.target.checked)}
          label="Include sensitive facts"
          data-testid="recall-include-sensitive"
        />
        {includeSensitive && (
          <Checkbox
            id="recall-consent"
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
            label="I confirm consent to surface sensitive facts."
            data-testid="recall-consent"
          />
        )}
        {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
        {hits && (
          <div className="flex flex-col gap-2" data-testid="recall-hits">
            {hits.length === 0 ? (
              <p className="text-xs text-zinc-500">No hits for this query in scope.</p>
            ) : (
              hits.map((h) => (
                <div
                  key={h.fact_id}
                  data-testid={`recall-hit-${h.fact_id}`}
                  className="flex items-start justify-between gap-3 rounded-md border border-zinc-200 px-3 py-2 text-xs dark:border-zinc-800"
                >
                  <span className="min-w-0 flex-1 truncate text-zinc-700 dark:text-zinc-300" title={h.content ?? ""}>
                    {h.content ?? "Restricted"}
                  </span>
                  <span className="flex shrink-0 items-center gap-2">
                    {h.importance != null && (
                      <Badge variant="secondary" className="text-[10px]">
                        imp {importanceFormat.format(h.importance)}
                      </Badge>
                    )}
                    <Badge variant="outline" className="text-[10px]">
                      {scoreFormat.format(h.score)}
                    </Badge>
                  </span>
                </div>
              ))
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
