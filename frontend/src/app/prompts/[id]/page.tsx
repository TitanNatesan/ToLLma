"use client";

import { use, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, FileText } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  DataTable,
  EmptyState,
  ErrorState,
  Input,
  LoadingState,
  PageContainer,
  PageHeader,
  Textarea,
} from "@/components/ui";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { usePrompt, usePromptMutations, usePromptVersions } from "@/hooks/usePrompts";
import { isPromptUnavailable, type PromptVersion } from "@/services/prompts";
import { Playground } from "../components/Playground";

export default function PromptDetailPage({ params }: { params: Promise<{ id: string }> }) {
  // Next 16 passes params as a promise; `use` unwraps it in Client Components.
  const { id } = use(params);
  const router = useRouter();
  const mut = usePromptMutations();
  const detail = usePrompt(id);
  const versionsQuery = usePromptVersions(id);

  const [formOpen, setFormOpen] = useState(false);
  const [archiveTarget, setArchiveTarget] = useState<boolean | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [publishTarget, setPublishTarget] = useState<PromptVersion | null>(null);
  const [busy, setBusy] = useState(false);

  const versions = useMemo(
    () => [...(versionsQuery.data?.items ?? [])].sort((a, b) => b.version_no - a.version_no),
    [versionsQuery.data],
  );
  const currentNo = detail.data?.current_version_no ?? null;

  async function runPublish(v: PromptVersion) {
    setBusy(true);
    try {
      await mut.publish.mutateAsync({ id, version_no: v.version_no });
      toast.success(
        currentNo != null && v.version_no < currentNo
          ? `Rolled back to v${v.version_no}.`
          : `Published v${v.version_no}.`,
      );
      setPublishTarget(null);
    } catch (e) {
      toastApiError(e, { title: "Publish failed" });
    } finally {
      setBusy(false);
    }
  }

  async function runArchive(toArchived: boolean) {
    setBusy(true);
    try {
      await mut.update.mutateAsync({ id, body: { is_archived: toArchived } });
      toast.success(toArchived ? "Prompt archived." : "Prompt unarchived.");
      setArchiveTarget(null);
    } catch (e) {
      toastApiError(e, { title: "Archive failed" });
    } finally {
      setBusy(false);
    }
  }

  const loading = detail.isPending || versionsQuery.isPending;
  const error = detail.error ?? versionsQuery.error;

  return (
    <PageContainer testId="prompt-detail-page">
      <PageHeader
        title={
          <span className="flex min-w-0 items-center gap-2">
            <Link
              href="/prompts"
              aria-label="Back to prompts"
              data-testid="prompt-back"
              className="flex size-7 shrink-0 items-center justify-center rounded-md text-zinc-500 transition-colors hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
            >
              <ArrowLeft className="size-4" />
            </Link>
            <span className="truncate">{detail.data?.name ?? "Prompt"}</span>
          </span>
        }
        subtitle={detail.data?.description || undefined}
        actions={
          detail.data ? (
            <span className="flex flex-wrap gap-2" onClick={(e) => e.stopPropagation()}>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setArchiveTarget(!detail.data!.is_archived)}
                disabled={busy}
                data-testid="prompt-archive"
              >
                {detail.data.is_archived ? "Unarchive" : "Archive"}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                className="text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                onClick={() => setDeleteOpen(true)}
                disabled={busy}
                data-testid="prompt-delete"
              >
                Delete
              </Button>
            </span>
          ) : undefined
        }
      />

      <div className="flex flex-col gap-4 px-4">
        {loading ? (
          <LoadingState message="Loading prompt…" className="py-12" />
        ) : error || !detail.data ? (
          isPromptUnavailable(error) ? (
            <EmptyState
              icon={FileText}
              title="Prompt not found"
              description="It may have been deleted, or the prompts service isn't available yet."
              testId="prompt-not-found"
              action={
                <Button size="sm" variant="outline" onClick={() => router.push("/prompts")}>
                  Back to prompts
                </Button>
              }
            />
          ) : (
            <ErrorState
              title="Could not load prompt"
              message={error ? parseApiError(error).message : "Prompt not found."}
              onRetry={() => {
                void detail.refetch();
                void versionsQuery.refetch();
              }}
            />
          )
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2" data-testid="prompt-meta">
              <Badge variant="secondary" className="text-[11px]">
                {detail.data.owner_org_id ? "Organization" : "Personal"}
              </Badge>
              {detail.data.is_archived ? (
                <Badge variant="secondary" className="text-[11px]">
                  Archived
                </Badge>
              ) : currentNo != null ? (
                <Badge variant="outline" className="text-[11px]">
                  Current: v{currentNo}
                </Badge>
              ) : (
                <Badge variant="outline" className="text-[11px]">
                  No published version
                </Badge>
              )}
            </div>

            <Card data-testid="versions-card">
              <CardHeader>
                <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  Versions
                  {!detail.data.is_archived && (
                    <Button size="sm" onClick={() => setFormOpen((v) => !v)} data-testid="version-new">
                      {formOpen ? "Close" : "New version"}
                    </Button>
                  )}
                </CardTitle>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                {detail.data.is_archived && (
                  <p className="text-xs text-amber-600 dark:text-amber-400" data-testid="prompt-archived-note">
                    Archive is terminal — versions are read-only. Unarchive to draft again.
                  </p>
                )}
                {formOpen && !detail.data.is_archived && (
                  <NewVersionForm
                    templateId={id}
                    onDone={() => setFormOpen(false)}
                  />
                )}
                {versionsQuery.error ? (
                  <ErrorState
                    title="Could not load versions"
                    message={parseApiError(versionsQuery.error).message}
                    onRetry={() => void versionsQuery.refetch()}
                  />
                ) : versions.length === 0 ? (
                  <EmptyState
                    icon={FileText}
                    title="No versions yet"
                    description="Draft the first version — versions are immutable once created."
                    testId="no-versions"
                  />
                ) : (
                  <DataTable<PromptVersion>
                    testId="versions-table"
                    rows={versions}
                    rowKey={(r) => r.id}
                    rowTestId={(r) => `version-row-${r.version_no}`}
                    columns={[
                      {
                        key: "version",
                        header: "Version",
                        render: (r) => (
                          <span className="flex items-center gap-2">
                            <span className="font-mono font-medium text-zinc-900 dark:text-zinc-100">
                              v{r.version_no}
                            </span>
                            {currentNo === r.version_no && (
                              <Badge variant="default" className="text-[10px]">
                                Current
                              </Badge>
                            )}
                            {r.status ? (
                              <Badge
                                variant="outline"
                                className="text-[10px] capitalize"
                                title={
                                  r.published_at
                                    ? `Published ${new Date(r.published_at).toLocaleString()}`
                                    : undefined
                                }
                              >
                                {r.status}
                              </Badge>
                            ) : null}
                          </span>
                        ),
                      },
                      {
                        key: "sha",
                        header: "SHA",
                        render: (r) => (
                          <span className="font-mono text-zinc-500" title={r.sha256}>
                            {r.sha256.slice(0, 12)}
                          </span>
                        ),
                      },
                      {
                        key: "created",
                        header: "Created",
                        render: (r) => (
                          <span className="text-zinc-500">{new Date(r.created_at).toLocaleString()}</span>
                        ),
                      },
                      {
                        key: "actions",
                        header: "Actions",
                        align: "right",
                        render: (r) =>
                          currentNo === r.version_no ? (
                            <span className="text-[11px] text-zinc-400">Live</span>
                          ) : (
                            <Button
                              size="sm"
                              variant="outline"
                              className="h-7 text-[11px]"
                              onClick={() => setPublishTarget(r)}
                              disabled={busy || detail.data!.is_archived}
                              data-testid={`version-publish-${r.version_no}`}
                            >
                              {currentNo != null && r.version_no < currentNo ? "Rollback" : "Publish"}
                            </Button>
                          ),
                      },
                    ]}
                  />
                )}
              </CardContent>
            </Card>

            <Playground templateId={id} versions={versions} />
          </>
        )}
      </div>

      <ConfirmDialog
        open={archiveTarget !== null}
        title={archiveTarget ? "Archive this prompt?" : "Unarchive this prompt?"}
        description={
          archiveTarget
            ? "Archive is terminal for editing — versions stay readable, new drafts stop. Published history is kept."
            : "The prompt becomes editable again."
        }
        confirmLabel={archiveTarget ? "Archive" : "Unarchive"}
        onConfirm={() => runArchive(archiveTarget === true)}
        onClose={() => setArchiveTarget(null)}
      />
      <ConfirmDialog
        open={!!publishTarget}
        title={
          publishTarget && currentNo != null && publishTarget.version_no < currentNo
            ? `Roll back to v${publishTarget.version_no}?`
            : `Publish v${publishTarget?.version_no}?`
        }
        description="The current-version pointer moves immediately. Unpinned renders resolve to the new pointer."
        confirmLabel={publishTarget && currentNo != null && publishTarget.version_no < currentNo ? "Roll back" : "Publish"}
        onConfirm={() => (publishTarget ? runPublish(publishTarget) : Promise.resolve())}
        onClose={() => setPublishTarget(null)}
      />
      <ConfirmDialog
        open={deleteOpen}
        destructive
        title={`Delete “${detail.data?.name ?? ""}”?`}
        description="Published versions are retained for history. This cannot be undone."
        confirmLabel="Delete prompt"
        onConfirm={async () => {
          try {
            await mut.remove.mutateAsync(id);
            toast.success("Prompt deleted.");
            router.push("/prompts");
          } catch (e) {
            toastApiError(e, { title: "Delete failed" });
            throw e;
          }
        }}
        onClose={() => setDeleteOpen(false)}
      />
    </PageContainer>
  );
}

function NewVersionForm({ templateId, onDone }: { templateId: string; onDone: () => void }) {
  const mut = usePromptMutations();
  const [systemText, setSystemText] = useState("");
  const [userTemplate, setUserTemplate] = useState("");
  const [slot, setSlot] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!userTemplate.trim() || mut.version.isPending) return;
    setError(null);
    try {
      await mut.version.mutateAsync({
        id: templateId,
        body: {
          system_text: systemText.trim() || null,
          user_template: userTemplate,
          slot: slot.trim() || null,
        },
      });
      toast.success("Draft version created.");
      onDone();
    } catch (e) {
      const parsed = parseApiError(e);
      // Same-content re-submit is a 409, not a new version — say so plainly.
      setError(parsed.code === "CONFLICT" ? "Identical content already exists as a version." : parsed.message);
    }
  }

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800" data-testid="version-form">
      <label className="flex flex-col gap-1 text-xs">
        <span className="font-medium">System text (optional)</span>
        <Textarea
          value={systemText}
          onChange={(e) => setSystemText(e.target.value)}
          placeholder="You are a helpful assistant…"
          data-testid="version-system"
        />
      </label>
      <label className="flex flex-col gap-1 text-xs">
        <span className="font-medium">User template (use {"{{variable}}"} placeholders)</span>
        <Textarea
          value={userTemplate}
          onChange={(e) => setUserTemplate(e.target.value)}
          placeholder="Summarize this ticket: {{ticket}}"
          data-testid="version-template"
        />
      </label>
      <label className="flex flex-col gap-1 text-xs">
        <span className="font-medium">Slot (optional)</span>
        <Input
          value={slot}
          onChange={(e) => setSlot(e.target.value)}
          placeholder="e.g. support-macros"
          data-testid="version-slot"
        />
      </label>
      {error && (
        <p className="text-xs text-red-600 dark:text-red-400" data-testid="version-form-error">
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button variant="outline" size="sm" onClick={onDone}>
          Cancel
        </Button>
        <Button
          size="sm"
          onClick={() => void submit()}
          disabled={!userTemplate.trim() || mut.version.isPending}
          data-testid="version-submit"
        >
          {mut.version.isPending ? "Creating…" : "Create version"}
        </Button>
      </div>
    </div>
  );
}
