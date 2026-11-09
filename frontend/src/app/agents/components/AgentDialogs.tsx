"use client";

import { useState } from "react";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Input,
  Select,
  Textarea,
} from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError } from "@/lib/errors";
import { useAgentMutations } from "@/hooks/useAgents";

const DEFAULT_LIMITS = {
  max_iterations: 10,
  max_tool_calls: 20,
  max_cost_usd: 1,
  max_duration_s: 300,
};

const DEFAULT_MODEL = { mode: "explicit", model_id: "" };

/**
 * Parse a JSON-object field. Never throws: blanks fall back, malformed input
 * returns an inline error for the field instead of an uncaught exception.
 */
function parseJsonField(
  raw: string,
  fallback: Record<string, unknown>,
): { value: Record<string, unknown>; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) return { value: fallback, error: null };
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return { value: fallback, error: "Must be a JSON object." };
    }
    return { value: parsed as Record<string, unknown>, error: null };
  } catch {
    return { value: fallback, error: "Invalid JSON — fix this field to continue." };
  }
}

function splitIds(raw: string): string[] {
  return raw
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0);
}

export function CreateVersionDialog({
  open,
  agentId,
  onClose,
}: {
  open: boolean;
  agentId: string;
  onClose: () => void;
}) {
  const mut = useAgentMutations();
  const [instructions, setInstructions] = useState("");
  const [modelConfig, setModelConfig] = useState(JSON.stringify(DEFAULT_MODEL, null, 2));
  const [memoryConfig, setMemoryConfig] = useState("{}");
  const [limits, setLimits] = useState(JSON.stringify(DEFAULT_LIMITS, null, 2));
  const [toolIds, setToolIds] = useState("");
  const [kbIds, setKbIds] = useState("");
  const [policyIds, setPolicyIds] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [jsonErrors, setJsonErrors] = useState<{ model?: string; memory?: string; limits?: string }>(
    {},
  );

  async function submit() {
    if (!instructions.trim() || busy) return;
    const model = parseJsonField(modelConfig, {});
    const memory = parseJsonField(memoryConfig, {});
    const exec = parseJsonField(limits, {});
    const fieldErrors = {
      ...(model.error ? { model: model.error } : {}),
      ...(memory.error ? { memory: memory.error } : {}),
      ...(exec.error ? { limits: exec.error } : {}),
    };
    setJsonErrors(fieldErrors);
    if (model.error || memory.error || exec.error) return;
    setBusy(true);
    setError(null);
    try {
      const version = await mut.version.mutateAsync({
        id: agentId,
        body: {
          instructions: instructions.trim(),
          model_config: model.value,
          memory_config: memory.value,
          execution_limits: exec.value,
          bindings: {
            tool_ids: splitIds(toolIds),
            kb_ids: splitIds(kbIds),
            policy_ids: splitIds(policyIds),
          },
        },
      });
      toast.success(`Version ${version.version_no} drafted.`);
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="agent-version-dialog" className="max-w-lg p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          New version
        </DialogTitle>
        <DialogDescription>
          Versions are immutable — publish moves the pointer, archive is terminal.
        </DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Instructions</span>
            <Textarea
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder="You are a helpful support copilot…"
              data-testid="agent-version-instructions"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Model config (JSON)</span>
            <Textarea
              value={modelConfig}
              onChange={(e) => setModelConfig(e.target.value)}
              data-testid="agent-version-model"
              className="font-mono text-xs"
            />
            {jsonErrors.model && (
              <p className="text-xs text-red-600 dark:text-red-400" data-testid="agent-version-model-error">
                {jsonErrors.model}
              </p>
            )}
          </label>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Memory config (JSON)</span>
              <Textarea
                value={memoryConfig}
                onChange={(e) => setMemoryConfig(e.target.value)}
                data-testid="agent-version-memory"
                className="font-mono text-xs"
              />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Execution limits (JSON)</span>
              <Textarea
                value={limits}
                onChange={(e) => setLimits(e.target.value)}
                data-testid="agent-version-limits"
                className="font-mono text-xs"
              />
            </label>
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Tool ids</span>
              <Input
                value={toolIds}
                onChange={(e) => setToolIds(e.target.value)}
                placeholder="comma-separated"
                data-testid="agent-version-tools"
              />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">KB ids</span>
              <Input
                value={kbIds}
                onChange={(e) => setKbIds(e.target.value)}
                placeholder="comma-separated"
                data-testid="agent-version-kb"
              />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Policy ids</span>
              <Input
                value={policyIds}
                onChange={(e) => setPolicyIds(e.target.value)}
                placeholder="comma-separated"
                data-testid="agent-version-policies"
              />
            </label>
          </div>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="agent-version-error">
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
              disabled={!instructions.trim() || busy}
              data-testid="agent-version-submit"
            >
              {busy ? "Creating…" : "Create version"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function GrantDialog({
  open,
  agentId,
  onClose,
}: {
  open: boolean;
  agentId: string;
  onClose: () => void;
}) {
  const mut = useAgentMutations();
  const [kind, setKind] = useState<"user" | "team">("user");
  const [granteeId, setGranteeId] = useState("");
  const [role, setRole] = useState<"viewer" | "editor" | "runner">("runner");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!granteeId.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await mut.grant.mutateAsync({
        id: agentId,
        body:
          kind === "user"
            ? { grantee_user_id: granteeId.trim(), role }
            : { grantee_team_id: granteeId.trim(), role },
      });
      toast.success("Grant added.");
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="agent-grant-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          Add grant
        </DialogTitle>
        <DialogDescription>Exactly one of user or team, plus a role.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Grantee</span>
              <Select
                value={kind}
                onChange={(e) => setKind(e.target.value as "user" | "team")}
                aria-label="Grantee kind"
                data-testid="agent-grant-kind"
              >
                <option value="user">User</option>
                <option value="team">Team</option>
              </Select>
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Role</span>
              <Select
                value={role}
                onChange={(e) => setRole(e.target.value as typeof role)}
                aria-label="Role"
                data-testid="agent-grant-role"
              >
                <option value="viewer">Viewer</option>
                <option value="editor">Editor</option>
                <option value="runner">Runner</option>
              </Select>
            </label>
          </div>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{kind === "user" ? "User id" : "Team id"}</span>
            <Input
              value={granteeId}
              onChange={(e) => setGranteeId(e.target.value)}
              placeholder="uuid"
              data-testid="agent-grant-id"
            />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="agent-grant-error">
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
              disabled={!granteeId.trim() || busy}
              data-testid="agent-grant-submit"
            >
              {busy ? "Adding…" : "Add grant"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
