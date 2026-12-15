"use client";

import { useState } from "react";
import { Network, Plus } from "lucide-react";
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
} from "@/components/ui";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useToolMutations, useMcpServers } from "@/hooks/useTools";
import { isToolUnavailable, type DiscoveredTool, type McpServer } from "@/services/tools";
import { useSecrets } from "@/hooks/useAgents";

/** MCP server connections for the current scope (`ownerOrgId` null = personal).
 *  The optional secret is referenced by id only — material lives in the Secrets
 *  console. Discover lists the tools a server exposes; it registers and binds
 *  nothing (tools are registered in RegistrySection). */
export function McpSection({ ownerOrgId }: { ownerOrgId: string | null }) {
  const mut = useToolMutations();
  const list = useMcpServers(ownerOrgId);
  const [createOpen, setCreateOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<McpServer | null>(null);
  const [discovered, setDiscovered] = useState<{ server: McpServer; tools: DiscoveredTool[] } | null>(null);
  const [discoveringId, setDiscoveringId] = useState<string | null>(null);

  async function discover(server: McpServer) {
    setDiscoveringId(server.id);
    try {
      const tools = await mut.discover.mutateAsync(server.id);
      setDiscovered({ server, tools });
    } catch (e) {
      toastApiError(e, { title: "Discovery failed" });
    } finally {
      setDiscoveringId(null);
    }
  }

  return (
    <Card data-testid="mcp-servers">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <Network className="size-4" aria-hidden />
          MCP servers
          <Button
            size="sm"
            variant="outline"
            className="ml-auto h-7 text-[11px]"
            onClick={() => setCreateOpen(true)}
            data-testid="mcp-new"
          >
            <Plus className="size-3.5" />
            New server
          </Button>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {list.isPending && <LoadingState message="Loading MCP servers…" className="py-4" />}
        {list.error && isToolUnavailable(list.error) && (
          <EmptyState
            icon={Network}
            title="MCP servers aren't available yet"
            description="The tools service is still rolling out."
            testId="mcp-unavailable"
          />
        )}
        {list.error && !isToolUnavailable(list.error) && (
          <ErrorState
            title="Could not load MCP servers"
            message={parseApiError(list.error).message}
            onRetry={() => void list.refetch()}
          />
        )}
        {!list.isPending && !list.error && (list.data?.items ?? []).length === 0 && (
          <EmptyState
            icon={Network}
            title="No MCP servers yet"
            description="Connect a streamable-HTTP or SSE server to discover tools."
            testId="no-mcp"
          />
        )}
        {!list.isPending && !list.error && (list.data?.items ?? []).length > 0 && (
          <DataTable<McpServer>
            testId="mcp-table"
            rows={list.data?.items ?? []}
            rowKey={(r) => r.id}
            rowTestId={(r) => `mcp-row-${r.id}`}
            columns={[
              {
                key: "name",
                header: "Name",
                render: (r) => (
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-zinc-900 dark:text-zinc-100">{r.name}</span>
                    <Badge variant="secondary" className="text-[10px]">
                      {r.transport}
                    </Badge>
                    {r.has_secret && (
                      <Badge variant="outline" className="text-[10px]">
                        secret
                      </Badge>
                    )}
                  </span>
                ),
              },
              {
                key: "url",
                header: "Base URL",
                render: (r) => (
                  <span className="block max-w-56 truncate font-mono text-[11px] text-zinc-500">
                    {r.base_url}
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
                      disabled={discoveringId === r.id}
                      onClick={() => void discover(r)}
                      data-testid={`mcp-discover-${r.id}`}
                    >
                      {discoveringId === r.id ? "Discovering…" : "Discover"}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                      onClick={() => setDeleteTarget(r)}
                      data-testid={`mcp-delete-${r.id}`}
                    >
                      Delete
                    </Button>
                  </span>
                ),
              },
            ]}
          />
        )}
        {discovered && (
          <div className="mt-3 rounded-md bg-zinc-50 p-3 dark:bg-zinc-900" data-testid="mcp-discovered">
            <p className="text-xs font-medium text-zinc-700 dark:text-zinc-200">
              {discovered.tools.length} tool{discovered.tools.length === 1 ? "" : "s"} on{" "}
              {discovered.server.name}
            </p>
            {discovered.tools.length === 0 ? (
              <p className="mt-1 text-xs text-zinc-400">Nothing discovered.</p>
            ) : (
              <ul className="mt-1.5 flex flex-col gap-1">
                {discovered.tools.map((t) => (
                  <li key={t.tool_id} className="flex items-center gap-2 text-xs">
                    <Badge variant="secondary" className="font-mono text-[10px]">
                      {t.tool_id.slice(0, 8)}
                    </Badge>
                    <span className="text-zinc-600 dark:text-zinc-300">{t.name}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </CardContent>

      {createOpen && (
        <McpFormDialog open={createOpen} ownerOrgId={ownerOrgId} onClose={() => setCreateOpen(false)} />
      )}
      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title={`Delete “${deleteTarget?.name ?? ""}”?`}
        description="Tools bound to this server stop resolving. This cannot be undone."
        confirmLabel="Delete server"
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await mut.removeServer.mutateAsync(deleteTarget.id);
            toast.success(`Server "${deleteTarget.name}" deleted.`);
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

function McpFormDialog({
  open,
  ownerOrgId,
  onClose,
}: {
  open: boolean;
  ownerOrgId: string | null;
  onClose: () => void;
}) {
  const mut = useToolMutations();
  const secrets = useSecrets(ownerOrgId);
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [transport, setTransport] = useState<"sse" | "streamable-http">("streamable-http");
  const [secretId, setSecretId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!name.trim() || !baseUrl.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await mut.createServer.mutateAsync({
        name: name.trim(),
        base_url: baseUrl.trim(),
        transport,
        secret_id: secretId.trim() || null,
        owner_org_id: ownerOrgId,
      });
      toast.success(`Server "${name.trim()}" created.`);
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="mcp-form-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold">New MCP server</DialogTitle>
        <DialogDescription>Discovery lists the tools it exposes.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Name</span>
            <Input value={name} onChange={(e) => setName(e.target.value)} data-testid="mcp-name" />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Base URL</span>
            <Input
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="https://mcp.example.com"
              data-testid="mcp-url"
            />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Transport</span>
              <Select
                value={transport}
                onChange={(e) => setTransport(e.target.value as typeof transport)}
                aria-label="Transport"
                data-testid="mcp-transport"
              >
                <option value="streamable-http">streamable-http</option>
                <option value="sse">sse</option>
              </Select>
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Secret (optional)</span>
              <Input
                value={secretId}
                onChange={(e) => setSecretId(e.target.value)}
                placeholder="secret id"
                list="mcp-secret-ids"
                data-testid="mcp-secret"
              />
              <datalist id="mcp-secret-ids">
                {(secrets.data?.items ?? []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </datalist>
            </label>
          </div>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="mcp-form-error">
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
              disabled={!name.trim() || !baseUrl.trim() || busy}
              data-testid="mcp-form-submit"
            >
              {busy ? "Creating…" : "Create"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
