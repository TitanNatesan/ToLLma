"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, Bot, Link2, Plus, ShieldCheck, Trash2 } from "lucide-react";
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
  LoadingState,
  PageContainer,
  PageHeader,
} from "@/components/ui";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import {
  useAgent,
  useAgentGrants,
  useAgentMutations,
  useAgentVersions,
} from "@/hooks/useAgents";
import { isAgentUnavailable, type AgentVersion } from "@/services/agents";
import { CreateVersionDialog, GrantDialog } from "@/app/agents/components/AgentDialogs";
import { TestInvokePanel } from "@/app/agents/components/TestInvokePanel";
import { RunInspector } from "@/app/agents/components/RunInspector";
import { ApprovalsInbox } from "@/app/agents/components/ApprovalsInbox";

export default function AgentDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const router = useRouter();
  const mut = useAgentMutations();
  const [versionOpen, setVersionOpen] = useState(false);
  const [grantOpen, setGrantOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [confirmAction, setConfirmAction] = useState<{
    title: string;
    description: string;
    label: string;
    run: () => Promise<void>;
  } | null>(null);

  const agent = useAgent(id);
  const versions = useAgentVersions(id);
  const grants = useAgentGrants(id);

  const active = useMemo(() => {
    const items = versions.data?.items ?? [];
    return items.find((v) => v.id === agent.data?.active_version_id) ?? null;
  }, [versions.data, agent.data]);

  async function runConfirm(fn: () => Promise<void>, success: string) {
    try {
      await fn();
      toast.success(success);
      setConfirmAction(null);
    } catch (e) {
      toastApiError(e, { title: "Action failed" });
      throw e;
    }
  }

  function confirmVersion(
    title: string,
    description: string,
    label: string,
    versionNo: number,
    fn: (no: number) => Promise<unknown>,
  ) {
    setConfirmAction({
      title,
      description,
      label,
      run: () => runConfirm(() => fn(versionNo).then(() => {}), `Version ${versionNo}: ${label.toLowerCase()} done.`),
    });
  }

  return (
    <>
      <PageContainer
        header={
          <PageHeader
            title={
              <span className="flex items-center gap-2">
                <Link
                  href="/agents"
                  aria-label="Back to agents"
                  data-testid="agent-back"
                  className="flex size-7 items-center justify-center rounded-md text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
                >
                  <ArrowLeft className="size-4" />
                </Link>
                {agent.data?.name ?? "Agent"}
              </span>
            }
            subtitle={agent.data?.description || "Agent detail — versions, runs, and approvals."}
            badges={
              agent.data ? (
                <>
                  <Badge variant="secondary" className="text-[10px]">
                    {agent.data.visibility}
                  </Badge>
                  {agent.data.active_version_no != null && (
                    <Badge variant="outline" className="text-[10px]">
                      v{agent.data.active_version_no} active
                    </Badge>
                  )}
                </>
              ) : undefined
            }
            actions={
              agent.data ? (
                <Button
                  size="sm"
                  variant="ghost"
                  className="text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                  onClick={() => setDeleteOpen(true)}
                  data-testid="agent-delete"
                >
                  <Trash2 className="size-3.5" />
                  Delete
                </Button>
              ) : undefined
            }
          />
        }
        testId="agent-detail-page"
      >
        {agent.isPending && <LoadingState message="Loading agent…" className="py-12" />}
        {agent.error && isAgentUnavailable(agent.error) && (
          <EmptyState
            icon={Bot}
            title="Agent not found"
            description="It may have been deleted, or your access was revoked."
            testId="agent-not-found"
            action={
              <Button size="sm" variant="outline" onClick={() => router.push("/agents")}>
                Back to agents
              </Button>
            }
          />
        )}
        {agent.error && !isAgentUnavailable(agent.error) && (
          <ErrorState
            title="Could not load agent"
            message={parseApiError(agent.error).message}
            onRetry={() => void agent.refetch()}
          />
        )}
        {!agent.isPending && !agent.error && agent.data && (
          <div className="flex flex-col gap-4">
            <VersionsCard
              agentId={id}
              activeVersionId={agent.data?.active_version_id ?? null}
              versions={versions.data?.items ?? []}
              pending={versions.isPending}
              error={versions.error ?? null}
              onRetry={() => void versions.refetch()}
              onCreate={() => setVersionOpen(true)}
              onPublish={(v) =>
                confirmVersion(
                  `Publish version ${v.version_no}?`,
                  "The active pointer moves here. Drafts become published; re-publishing an older row is a rollback.",
                  "Publish",
                  v.version_no,
                  (no) => mut.publish.mutateAsync({ id, version_no: no }),
                )
              }
              onRollback={(v) =>
                confirmVersion(
                  `Roll back to version ${v.version_no}?`,
                  "The active pointer moves to this older published row. History is untouched.",
                  "Roll back",
                  v.version_no,
                  (no) => mut.rollback.mutateAsync({ id, version_no: no }),
                )
              }
              onArchive={(v) =>
                confirmVersion(
                  `Archive version ${v.version_no}?`,
                  "Terminal: archived rows can never be published again. The pointer clears if it points here.",
                  "Archive",
                  v.version_no,
                  (no) => mut.archive.mutateAsync({ id, version_no: no }),
                )
              }
            />

            {active && <BindingsNote version={active} />}

            <TestInvokePanel agentId={id} />
            <RunInspector agentId={id} />
            <ApprovalsInbox agentId={id} />

            <Card data-testid="grants-card">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-sm">
                  <ShieldCheck className="size-4" aria-hidden />
                  Grants
                  <Button
                    size="sm"
                    variant="outline"
                    className="ml-auto h-7 text-[11px]"
                    onClick={() => setGrantOpen(true)}
                    data-testid="grant-new"
                  >
                    <Plus className="size-3.5" />
                    Add grant
                  </Button>
                </CardTitle>
              </CardHeader>
              <CardContent>
                {grants.isPending && <LoadingState message="Loading grants…" className="py-4" />}
                {grants.error && (
                  <ErrorState
                    title="Could not load grants"
                    message={parseApiError(grants.error).message}
                    onRetry={() => void grants.refetch()}
                  />
                )}
                {!grants.isPending && !grants.error && (grants.data ?? []).length === 0 && (
                  <p className="text-xs text-zinc-400" data-testid="no-grants">
                    No grants — the owner and org members can access this agent.
                  </p>
                )}
                {!grants.isPending && !grants.error && (grants.data ?? []).length > 0 && (
                  <ul className="flex flex-col gap-1.5" data-testid="grants-list">
                    {(grants.data ?? []).map((g) => (
                      <li
                        key={g.id}
                        className="flex flex-wrap items-center gap-2 rounded-md bg-zinc-50 px-2 py-1.5 text-xs dark:bg-zinc-900"
                        data-testid={`grant-${g.id}`}
                      >
                        <Badge variant="secondary" className="text-[10px]">
                          {g.role}
                        </Badge>
                        <span className="font-mono text-[11px] text-zinc-500">
                          {g.grantee_user_id ?? g.grantee_team_id}
                        </span>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="ml-auto h-6 px-2 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                          onClick={() =>
                            void runConfirm(
                              () => mut.ungrant.mutateAsync({ id, grantId: g.id }),
                              "Grant removed.",
                            ).catch(() => {})
                          }
                          data-testid={`grant-remove-${g.id}`}
                        >
                          Remove
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          </div>
        )}
      </PageContainer>

      {versionOpen && (
        <CreateVersionDialog open={versionOpen} agentId={id} onClose={() => setVersionOpen(false)} />
      )}
      {grantOpen && <GrantDialog open={grantOpen} agentId={id} onClose={() => setGrantOpen(false)} />}
      <ConfirmDialog
        open={!!confirmAction}
        title={confirmAction?.title ?? ""}
        description={confirmAction?.description ?? ""}
        confirmLabel={confirmAction?.label ?? "Confirm"}
        onConfirm={() => confirmAction?.run()}
        onClose={() => setConfirmAction(null)}
      />
      <ConfirmDialog
        open={deleteOpen}
        destructive
        title={`Delete “${agent.data?.name ?? ""}”?`}
        description="Versions and runs are retained for history. This cannot be undone."
        confirmLabel="Delete agent"
        onConfirm={async () => {
          try {
            await mut.remove.mutateAsync(id);
            toast.success("Agent deleted.");
            setDeleteOpen(false);
            router.push("/agents");
          } catch (e) {
            toastApiError(e, { title: "Delete failed" });
            throw e;
          }
        }}
        onClose={() => setDeleteOpen(false)}
      />
    </>
  );
}

function VersionsCard({
  agentId,
  activeVersionId,
  versions,
  pending,
  error,
  onRetry,
  onCreate,
  onPublish,
  onRollback,
  onArchive,
}: {
  agentId: string;
  activeVersionId: string | null;
  versions: AgentVersion[];
  pending: boolean;
  error: Error | null;
  onRetry: () => void;
  onCreate: () => void;
  onPublish: (v: AgentVersion) => void;
  onRollback: (v: AgentVersion) => void;
  onArchive: (v: AgentVersion) => void;
}) {
  return (
    <Card data-testid="versions-card">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          Versions
          <Button
            size="sm"
            variant="outline"
            className="ml-auto h-7 text-[11px]"
            onClick={onCreate}
            data-testid="version-new"
          >
            <Plus className="size-3.5" />
            New version
          </Button>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {pending && <LoadingState message="Loading versions…" className="py-4" />}
        {error && (
          <ErrorState
            title="Could not load versions"
            message={parseApiError(error).message}
            onRetry={onRetry}
          />
        )}
        {!pending && !error && versions.length === 0 && (
          <EmptyState
            icon={Bot}
            title="No versions yet"
            description="Draft the first version with instructions and limits."
            testId="no-versions"
          />
        )}
        {!pending && !error && versions.length > 0 && (
          <DataTable<AgentVersion>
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
                    <span className="font-mono font-medium">v{r.version_no}</span>
                    <Badge variant={r.status === "published" ? "success" : "secondary"} className="text-[10px]">
                      {r.status}
                      {r.id === activeVersionId && ` · current`}
                    </Badge>
                  </span>
                ),
              },
              {
                key: "instructions",
                header: "Instructions",
                render: (r) => (
                  <span className="block max-w-64 truncate text-zinc-600 dark:text-zinc-300">
                    {r.instructions}
                  </span>
                ),
              },
              {
                key: "created",
                header: "Created",
                render: (r) => (
                  <span className="text-zinc-500">{new Date(r.created_at).toLocaleString("en-US")}</span>
                ),
              },
              {
                key: "actions",
                header: "Actions",
                align: "right",
                render: (r) => (
                  <span className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
                    {r.status === "draft" && (
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-[11px]"
                        onClick={() => onPublish(r)}
                        data-testid={`version-publish-${r.version_no}`}
                      >
                        Publish
                      </Button>
                    )}
                    {r.status === "published" && (
                      <>
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-7 text-[11px]"
                          onClick={() => onRollback(r)}
                          data-testid={`version-rollback-${r.version_no}`}
                        >
                          Roll back
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-7 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                          onClick={() => onArchive(r)}
                          data-testid={`version-archive-${r.version_no}`}
                        >
                          Archive
                        </Button>
                      </>
                    )}
                  </span>
                ),
              },
            ]}
          />
        )}
        <span className="hidden" data-testid={`agent-id-${agentId}`} />
      </CardContent>
    </Card>
  );
}

/** Same-scope binding rule, surfaced next to the live pointer's bindings. */
function BindingsNote({ version }: { version: AgentVersion }) {
  const groups: Array<{ label: string; ids: string[] }> = [
    { label: "Tools", ids: version.tool_ids },
    { label: "Knowledge bases", ids: version.kb_ids },
    { label: "Guardrail policies", ids: version.policy_ids },
  ];
  return (
    <Card data-testid="bindings-note">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <Link2 className="size-4" aria-hidden />
          Active bindings · v{version.version_no}
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        <div className="flex flex-col gap-1.5">
          {groups.map((g) => (
            <div key={g.label} className="flex flex-wrap items-center gap-2 text-xs">
              <span className="w-32 shrink-0 font-medium text-zinc-700 dark:text-zinc-300">
                {g.label}
              </span>
              {g.ids.length === 0 ? (
                <span className="text-zinc-400">none</span>
              ) : (
                g.ids.map((id) => (
                  <Badge key={id} variant="secondary" className="font-mono text-[10px]">
                    {id.slice(0, 8)}
                  </Badge>
                ))
              )}
            </div>
          ))}
        </div>
        <p className="text-[11px] leading-relaxed text-zinc-400">
          Same-scope rule: personal agents bind personal tools, bases, and policies; organization
          agents bind resources from the same org. Cross-scope bindings are rejected, unknown ids
          read as missing.
        </p>
      </CardContent>
    </Card>
  );
}
