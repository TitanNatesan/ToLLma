"use client";

import { useState } from "react";
import { Plus, Wrench } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  DataTable,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  EmptyState,
  ErrorState,
  Input,
  LoadingState,
  Select,
  Textarea,
} from "@/components/ui";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useSecrets } from "@/hooks/useAgents";
import { useToolMutations, useTools } from "@/hooks/useTools";
import { isToolUnavailable, type Tool, type ToolInvocation } from "@/services/tools";

function parseJson(raw: string, fallback: Record<string, unknown>): Record<string, unknown> {
  const t = raw.trim();
  if (!t) return fallback;
  return JSON.parse(t) as Record<string, unknown>;
}

/** Tool registry for the current scope (`ownerOrgId` null = personal): HTTP and
 *  MCP-backed tools that agents can bind. Kind and arguments schema are fixed
 *  at creation — editing patches name, risk, and approval only. Credential
 *  binding stores a secret id, never material. */
export function RegistrySection({ ownerOrgId }: { ownerOrgId: string | null }) {
  const mut = useToolMutations();
  const list = useTools(ownerOrgId);
  const [createOpen, setCreateOpen] = useState(false);
  const [editTool, setEditTool] = useState<Tool | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Tool | null>(null);
  const [invokeTool, setInvokeTool] = useState<Tool | null>(null);
  const [bindTool, setBindTool] = useState<Tool | null>(null);

  return (
    <Card data-testid="tools-registry">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <Wrench className="size-4" aria-hidden />
          Tool registry
          <Button
            size="sm"
            variant="outline"
            className="ml-auto h-7 text-[11px]"
            onClick={() => setCreateOpen(true)}
            data-testid="tool-new"
          >
            <Plus className="size-3.5" />
            New tool
          </Button>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {list.isPending && <LoadingState message="Loading tools…" className="py-4" />}
        {list.error && isToolUnavailable(list.error) && (
          <EmptyState
            icon={Wrench}
            title="Tools aren't available yet"
            description="The tools service is still rolling out."
            testId="tools-unavailable"
          />
        )}
        {list.error && !isToolUnavailable(list.error) && (
          <ErrorState
            title="Could not load tools"
            message={parseApiError(list.error).message}
            onRetry={() => void list.refetch()}
          />
        )}
        {!list.isPending && !list.error && (list.data?.items ?? []).length === 0 && (
          <EmptyState
            icon={Wrench}
            title="No tools yet"
            description="Register an HTTP endpoint or an MCP-backed tool."
            testId="no-tools"
          />
        )}
        {!list.isPending && !list.error && (list.data?.items ?? []).length > 0 && (
          <DataTable<Tool>
            testId="tools-table"
            rows={list.data?.items ?? []}
            rowKey={(r) => r.id}
            rowTestId={(r) => `tool-row-${r.id}`}
            columns={[
              {
                key: "name",
                header: "Name",
                render: (r) => (
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-zinc-900 dark:text-zinc-100">{r.name}</span>
                    <Badge variant="secondary" className="text-[10px]">
                      {r.kind}
                    </Badge>
                    <Badge variant={r.risk === "high" ? "warning" : "secondary"} className="text-[10px]">
                      {r.risk}
                    </Badge>
                    {r.approval_required && (
                      <Badge variant="outline" className="text-[10px]">
                        approval
                      </Badge>
                    )}
                  </span>
                ),
              },
              {
                key: "credential",
                header: "Credential",
                render: (r) => (
                  <span className="text-zinc-500">{r.has_credential ? "bound" : "none"}</span>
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
                      onClick={() => setInvokeTool(r)}
                      data-testid={`tool-invoke-${r.id}`}
                    >
                      Test
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px]"
                      onClick={() => setBindTool(r)}
                      data-testid={`tool-bind-${r.id}`}
                    >
                      Credential
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px]"
                      onClick={() => setEditTool(r)}
                      data-testid={`tool-edit-${r.id}`}
                    >
                      Edit
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                      onClick={() => setDeleteTarget(r)}
                      data-testid={`tool-delete-${r.id}`}
                    >
                      Delete
                    </Button>
                  </span>
                ),
              },
            ]}
          />
        )}
      </CardContent>

      {createOpen && (
        <ToolFormDialog
          open={createOpen}
          ownerOrgId={ownerOrgId}
          onClose={() => setCreateOpen(false)}
        />
      )}
      {editTool && (
        <ToolFormDialog
          open
          tool={editTool}
          ownerOrgId={ownerOrgId}
          onClose={() => setEditTool(null)}
        />
      )}
      {invokeTool && (
        <TestInvokeDialog tool={invokeTool} onClose={() => setInvokeTool(null)} />
      )}
      {bindTool && (
        <BindCredentialDialog
          tool={bindTool}
          ownerOrgId={ownerOrgId}
          onClose={() => setBindTool(null)}
        />
      )}
      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title={`Delete “${deleteTarget?.name ?? ""}”?`}
        description="Bindings referencing this tool will fail. This cannot be undone."
        confirmLabel="Delete tool"
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await mut.remove.mutateAsync(deleteTarget.id);
            toast.success(`Tool "${deleteTarget.name}" deleted.`);
            setDeleteTarget(null);
          } catch (e) {
            toastApiError(e, { title: "Delete failed" });
            throw e;
          }
        }}
        onClose={() => setDeleteTarget(null)}
      />
    </Card>
  );
}

function ToolFormDialog({
  open,
  tool,
  ownerOrgId,
  onClose,
}: {
  open: boolean;
  tool?: Tool;
  ownerOrgId: string | null;
  onClose: () => void;
}) {
  const mut = useToolMutations();
  const [name, setName] = useState(tool?.name ?? "");
  const [kind, setKind] = useState<"http" | "mcp">(tool?.kind === "mcp" ? "mcp" : "http");
  const [schema, setSchema] = useState(JSON.stringify(tool?.schema ?? { type: "object" }, null, 2));
  const [risk, setRisk] = useState<"low" | "high">(tool?.risk === "high" ? "high" : "low");
  const [approval, setApproval] = useState(tool?.approval_required ?? false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!name.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const parsed = parseJson(schema, { type: "object" });
      if (tool) {
        await mut.patch.mutateAsync({
          id: tool.id,
          body: { name: name.trim(), risk, approval_required: approval },
        });
        toast.success(`Tool "${name.trim()}" updated.`);
      } else {
        await mut.create.mutateAsync({
          name: name.trim(),
          kind,
          schema: parsed,
          risk,
          approval_required: approval,
          owner_org_id: ownerOrgId,
        });
        toast.success(`Tool "${name.trim()}" created.`);
      }
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="tool-form-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold">{tool ? "Edit tool" : "New tool"}</DialogTitle>
        <DialogDescription>Schema validates test-invoke arguments.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Name</span>
            <Input value={name} onChange={(e) => setName(e.target.value)} data-testid="tool-name" />
          </label>
          {!tool && (
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Kind</span>
              <Select
                value={kind}
                onChange={(e) => setKind(e.target.value as "http" | "mcp")}
                aria-label="Kind"
                data-testid="tool-kind"
              >
                <option value="http">HTTP</option>
                <option value="mcp">MCP</option>
              </Select>
            </label>
          )}
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Arguments schema (JSON)</span>
            <Textarea
              value={schema}
              onChange={(e) => setSchema(e.target.value)}
              className="font-mono text-xs"
              data-testid="tool-schema"
            />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Risk</span>
              <Select
                value={risk}
                onChange={(e) => setRisk(e.target.value as "low" | "high")}
                aria-label="Risk"
                data-testid="tool-risk"
              >
                <option value="low">Low</option>
                <option value="high">High</option>
              </Select>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={approval}
                onChange={(e) => setApproval(e.target.checked)}
                data-testid="tool-approval"
              />
              <span className="font-medium">Requires approval</span>
            </label>
          </div>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="tool-form-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!name.trim() || busy} data-testid="tool-form-submit">
              {busy ? "Saving…" : tool ? "Save" : "Create"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function TestInvokeDialog({ tool, onClose }: { tool: Tool; onClose: () => void }) {
  const mut = useToolMutations();
  const [args, setArgs] = useState("{}");
  const [endpoint, setEndpoint] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ToolInvocation | null>(null);

  async function submit() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const out = await mut.testInvoke.mutateAsync({
        id: tool.id,
        args: parseJson(args, {}),
        endpoint: endpoint.trim() || null,
      });
      setResult(out);
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  async function decide(approved: boolean) {
    if (!result?.approval_id) return;
    try {
      if (approved) {
        await mut.approve.mutateAsync({ id: result.approval_id });
        toast.success("Approved.");
      } else {
        await mut.reject.mutateAsync({ id: result.approval_id });
        toast.success("Rejected.");
      }
      setResult({ ...result, approval_id: null, status: approved ? "approved" : "rejected" });
    } catch (e) {
      toastApiError(e, { title: "Decision failed" });
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="tool-invoke-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold">Test invoke · {tool.name}</DialogTitle>
        <DialogDescription>Runs once against the tool. Approval-gated tools park for a decision.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Arguments (JSON)</span>
            <Textarea
              value={args}
              onChange={(e) => setArgs(e.target.value)}
              className="font-mono text-xs"
              data-testid="tool-invoke-args"
            />
          </label>
          {tool.kind === "http" && (
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Endpoint override (optional)</span>
              <Input
                value={endpoint}
                onChange={(e) => setEndpoint(e.target.value)}
                placeholder="/v1/run"
                data-testid="tool-invoke-endpoint"
              />
            </label>
          )}
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="tool-invoke-error">
              {error}
            </p>
          )}
          {result && (
            <div className="rounded-md bg-zinc-50 p-2 text-xs dark:bg-zinc-900" data-testid="tool-invoke-result">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline" className="text-[10px]">
                  {result.status}
                </Badge>
                {result.latency_ms != null && (
                  <span className="text-zinc-500">{result.latency_ms}ms</span>
                )}
                {result.error_code && <span className="text-red-600">{result.error_code}</span>}
              </div>
              {result.output && (
                <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap font-mono text-[11px]">
                  {result.output.slice(0, 2000)}
                </pre>
              )}
              {result.approval_id && (
                <div className="mt-2 flex gap-2">
                  <Button size="sm" onClick={() => void decide(true)} data-testid="tool-invoke-approve">
                    Approve
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => void decide(false)} data-testid="tool-invoke-reject">
                    Reject
                  </Button>
                </div>
              )}
            </div>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy} data-testid="tool-invoke-close">
              Close
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={busy} data-testid="tool-invoke-submit">
              {busy ? "Invoking…" : "Invoke"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function BindCredentialDialog({
  tool,
  ownerOrgId,
  onClose,
}: {
  tool: Tool;
  ownerOrgId: string | null;
  onClose: () => void;
}) {
  const mut = useToolMutations();
  const secrets = useSecrets(ownerOrgId);
  const [secretId, setSecretId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!secretId.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await mut.bindCredential.mutateAsync({ id: tool.id, secret_id: secretId.trim() });
      toast.success("Credential bound — only the secret id is stored.");
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="tool-bind-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold">Bind credential · {tool.name}</DialogTitle>
        <DialogDescription>
          Binds an existing secret by id. Material never crosses this dialog.
        </DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          {(secrets.data?.items ?? []).length > 0 ? (
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Secret</span>
              <Select
                value={secretId}
                onChange={(e) => setSecretId(e.target.value)}
                aria-label="Secret"
                data-testid="tool-bind-secret"
              >
                <option value="">Select a secret…</option>
                {(secrets.data?.items ?? []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} · {s.kind} · {s.masked_hint}
                  </option>
                ))}
              </Select>
            </label>
          ) : (
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Secret id</span>
              <Input
                value={secretId}
                onChange={(e) => setSecretId(e.target.value)}
                placeholder="uuid (create one in Secrets below)"
                data-testid="tool-bind-secret"
              />
            </label>
          )}
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="tool-bind-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!secretId.trim() || busy} data-testid="tool-bind-submit">
              {busy ? "Binding…" : "Bind"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
