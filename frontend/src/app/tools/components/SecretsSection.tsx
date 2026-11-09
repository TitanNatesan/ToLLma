"use client";

import { useState } from "react";
import { KeyRound, Plus } from "lucide-react";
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
import { useSecretAccessEvents, useSecretMutations, useSecrets } from "@/hooks/useAgents";
import { isAgentUnavailable, type SecretMeta } from "@/services/agents";

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
const dateTimeFormat = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

/**
 * Secrets console. Write-only material: create/rotate collect it in password
 * inputs, send it once, then clear it. Reads and this entire component only
 * ever handle metadata — material (and any hint suffix derived from it) is
 * never rendered, logged, or kept in state after submit. The Hint column is
 * a neutral "stored" marker, not key material.
 */
export function SecretsSection({ ownerOrgId }: { ownerOrgId: string | null }) {
  const mut = useSecretMutations();
  const list = useSecrets(ownerOrgId);
  const [createOpen, setCreateOpen] = useState(false);
  const [rotateTarget, setRotateTarget] = useState<SecretMeta | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<SecretMeta | null>(null);
  const [eventsTarget, setEventsTarget] = useState<SecretMeta | null>(null);
  const [renameTarget, setRenameTarget] = useState<SecretMeta | null>(null);

  return (
    <Card data-testid="secrets-section">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <KeyRound className="size-4" aria-hidden="true" />
          Secrets
          <Button
            size="sm"
            variant="outline"
            className="ml-auto h-7 text-[11px]"
            onClick={() => setCreateOpen(true)}
            data-testid="secret-new"
          >
            <Plus className="size-3.5" aria-hidden="true" />
            New secret
          </Button>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        <p className="text-[11px] leading-relaxed text-zinc-400">
          Write-only material: values are sent once over TLS and never returned. This console
          shows metadata and a masked hint only.
        </p>
        {list.isPending && <LoadingState message="Loading secrets…" className="py-4" />}
        {list.error && isAgentUnavailable(list.error) && (
          <EmptyState
            icon={KeyRound}
            title="Secrets aren't available yet"
            description="The secrets service is still rolling out."
            testId="secrets-unavailable"
          />
        )}
        {list.error && !isAgentUnavailable(list.error) && (
          <ErrorState
            title="Could not load secrets"
            message={parseApiError(list.error).message}
            onRetry={() => void list.refetch()}
          />
        )}
        {!list.isPending && !list.error && (list.data?.items ?? []).length === 0 && (
          <EmptyState
            icon={KeyRound}
            title="No secrets yet"
            description="Store provider, tool, MCP, or integration credentials."
            testId="no-secrets"
          />
        )}
        {!list.isPending && !list.error && (list.data?.items ?? []).length > 0 && (
          <DataTable<SecretMeta>
            testId="secrets-table"
            rows={list.data?.items ?? []}
            rowKey={(r) => r.id}
            rowTestId={(r) => `secret-row-${r.id}`}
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
                    <Badge variant="outline" className="text-[10px]">
                      v{r.current_version_no}
                    </Badge>
                  </span>
                ),
              },
              {
                key: "hint",
                header: "Hint",
                render: (r) => (
                  <Badge variant="secondary" className="text-[10px]" data-testid={`secret-hint-${r.id}`}>
                    stored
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
                  <span className="flex justify-end gap-1">
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px]"
                      onClick={() => setEventsTarget(r)}
                      data-testid={`secret-events-${r.id}`}
                    >
                      Access
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px]"
                      onClick={() => setRenameTarget(r)}
                      data-testid={`secret-rename-${r.id}`}
                    >
                      Rename
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 text-[11px]"
                      onClick={() => setRotateTarget(r)}
                      data-testid={`secret-rotate-${r.id}`}
                    >
                      Rotate
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                      onClick={() => setDeleteTarget(r)}
                      data-testid={`secret-delete-${r.id}`}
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

      {createOpen && <SecretFormDialog open={createOpen} ownerOrgId={ownerOrgId} onClose={() => setCreateOpen(false)} />}
      {rotateTarget && (
        <RotateDialog secret={rotateTarget} onClose={() => setRotateTarget(null)} />
      )}
      {renameTarget && (
        <RenameDialog secret={renameTarget} onClose={() => setRenameTarget(null)} />
      )}
      {eventsTarget && (
        <AccessEventsDialog secret={eventsTarget} onClose={() => setEventsTarget(null)} />
      )}
      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title={`Delete “${deleteTarget?.name ?? ""}”?`}
        description="Referenced or audited secrets cannot be deleted (the backend rejects it). This cannot be undone."
        confirmLabel="Delete secret"
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await mut.remove.mutateAsync(deleteTarget.id);
            toast.success(`Secret "${deleteTarget.name}" deleted.`);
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

function SecretFormDialog({
  open,
  ownerOrgId,
  onClose,
}: {
  open: boolean;
  ownerOrgId: string | null;
  onClose: () => void;
}) {
  const mut = useSecretMutations();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"provider" | "tool" | "mcp" | "integration">("provider");
  const [material, setMaterial] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!name.trim() || !material || busy) return;
    setBusy(true);
    setError(null);
    try {
      // Material is sent once and dropped: never stored beyond this call.
      const payload = { name: name.trim(), kind, material, owner_org_id: ownerOrgId };
      setMaterial("");
      await mut.create.mutateAsync(payload);
      toast.success(`Secret "${name.trim()}" created.`);
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="secret-form-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold">New secret</DialogTitle>
        <DialogDescription>
          The value is write-only: it is sent once and can never be read back.
        </DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Name</span>
            <Input value={name} onChange={(e) => setName(e.target.value)} data-testid="secret-name" />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Kind</span>
            <Select
              value={kind}
              onChange={(e) => setKind(e.target.value as typeof kind)}
              aria-label="Kind"
              data-testid="secret-kind"
            >
              <option value="provider">Provider</option>
              <option value="tool">Tool</option>
              <option value="mcp">MCP</option>
              <option value="integration">Integration</option>
            </Select>
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Value (sent once, never shown again)</span>
            <Input
              type="password"
              value={material}
              onChange={(e) => setMaterial(e.target.value)}
              autoComplete="new-password"
              data-testid="secret-material"
            />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="secret-form-error">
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
              disabled={!name.trim() || !material || busy}
              data-testid="secret-form-submit"
            >
              {busy ? "Creating…" : "Create"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function RotateDialog({ secret, onClose }: { secret: SecretMeta; onClose: () => void }) {
  const mut = useSecretMutations();
  const [material, setMaterial] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!material || busy) return;
    setBusy(true);
    setError(null);
    try {
      const value = material;
      setMaterial("");
      await mut.rotate.mutateAsync({ id: secret.id, material: value });
      toast.success(`Secret "${secret.name}" rotated to a new version.`);
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="secret-rotate-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold">Rotate · {secret.name}</DialogTitle>
        <DialogDescription>
          The old version is retained for audit. The new value is write-only.
        </DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">New value</span>
            <Input
              type="password"
              value={material}
              onChange={(e) => setMaterial(e.target.value)}
              autoComplete="new-password"
              data-testid="secret-rotate-material"
            />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="secret-rotate-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!material || busy} data-testid="secret-rotate-submit">
              {busy ? "Rotating…" : "Rotate"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function RenameDialog({ secret, onClose }: { secret: SecretMeta; onClose: () => void }) {
  const mut = useSecretMutations();
  const [name, setName] = useState(secret.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!name.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await mut.patch.mutateAsync({ id: secret.id, body: { name: name.trim() } });
      toast.success("Secret renamed.");
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="secret-rename-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold">Rename · {secret.name}</DialogTitle>
        <DialogDescription>Metadata only — the value never changes here.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Name</span>
            <Input value={name} onChange={(e) => setName(e.target.value)} data-testid="secret-rename-name" />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="secret-rename-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!name.trim() || busy} data-testid="secret-rename-submit">
              {busy ? "Saving…" : "Save"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function AccessEventsDialog({ secret, onClose }: { secret: SecretMeta; onClose: () => void }) {
  const events = useSecretAccessEvents(secret.id);

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="secret-events-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold">Access events · {secret.name}</DialogTitle>
        <DialogDescription>
          Executor resolutions only — purposes, never values.
        </DialogDescription>
        <div className="mt-3">
          {events.isPending && <LoadingState message="Loading events…" className="py-4" />}
          {events.error && (
            <ErrorState
              title="Could not load events"
              message={parseApiError(events.error).message}
              onRetry={() => void events.refetch()}
            />
          )}
          {!events.isPending && !events.error && (events.data?.items ?? []).length === 0 && (
            <p className="text-xs text-zinc-400" data-testid="no-access-events">
              No recorded resolutions yet.
            </p>
          )}
          {!events.isPending && !events.error && (events.data?.items ?? []).length > 0 && (
            <ul className="flex max-h-64 flex-col gap-1.5 overflow-y-auto" data-testid="access-events-list">
              {(events.data?.items ?? []).map((e) => (
                <li
                  key={e.id}
                  className="rounded-md bg-zinc-50 px-2 py-1.5 text-xs dark:bg-zinc-900"
                  data-testid={`access-event-${e.id}`}
                >
                  <div className="text-zinc-500">{dateTimeFormat.format(new Date(e.created_at))}</div>
                  <div className="font-mono text-[11px] text-zinc-600 dark:text-zinc-300">
                    {JSON.stringify(e.purpose).slice(0, 200)}
                  </div>
                </li>
              ))}
            </ul>
          )}
          <div className="mt-3 flex justify-end">
            <Button variant="outline" size="sm" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
