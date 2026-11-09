"use client";

import { useState } from "react";
import { FlaskConical } from "lucide-react";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Input, Textarea } from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useAgentMutations, useAgentRunOut } from "@/hooks/useAgents";
import { shouldPollRun } from "@/services/agents";

function activeRun(run: { status: string } | undefined | null): boolean {
  return !!run && shouldPollRun(run.status);
}

/** Session test-invoke: fires a run, polls it live, and supports cancel. */
export function TestInvokePanel({ agentId }: { agentId: string }) {
  const mut = useAgentMutations();
  const [input, setInput] = useState("");
  const [versionNo, setVersionNo] = useState("");
  const [runId, setRunId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = useAgentRunOut(runId, (data) => activeRun(data));
  const running = activeRun(run.data);

  async function submit() {
    if (!input.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const parsed = versionNo.trim() === "" ? null : Number(versionNo.trim());
      const out = await mut.testInvoke.mutateAsync({
        agent_id: agentId,
        input: input.trim(),
        version_no: parsed !== null && Number.isFinite(parsed) ? parsed : null,
      });
      setRunId(out.id);
      toast.success(out.replayed ? "Replayed previous run." : "Test run started.");
    } catch (e) {
      setError(parseApiError(e).message);
      setBusy(false);
    }
  }

  async function cancel() {
    if (!runId) return;
    try {
      await mut.cancelRun.mutateAsync(runId);
      toast.success("Run cancelled.");
    } catch (e) {
      toastApiError(e, { title: "Cancel failed" });
    }
  }

  return (
    <Card data-testid="test-invoke">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <FlaskConical className="size-4" aria-hidden />
          Test invoke
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium">Input</span>
          <Textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Summarize this ticket…"
            data-testid="test-invoke-input"
          />
        </label>
        <label className="flex max-w-48 flex-col gap-1 text-sm">
          <span className="font-medium">Version (optional)</span>
          <Input
            value={versionNo}
            onChange={(e) => setVersionNo(e.target.value)}
            placeholder="defaults to published"
            inputMode="numeric"
            data-testid="test-invoke-version"
          />
        </label>
        {error && (
          <p className="text-xs text-red-600 dark:text-red-400" data-testid="test-invoke-error">
            {error}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            onClick={() => void submit()}
            disabled={!input.trim() || busy || running}
            data-testid="test-invoke-submit"
          >
            {busy ? "Starting…" : running ? "Running…" : "Run test"}
          </Button>
          {runId && running && (
            <Button size="sm" variant="outline" onClick={() => void cancel()} data-testid="test-invoke-cancel">
              Cancel run
            </Button>
          )}
          {run.data && (
            <span className="flex items-center gap-2" data-testid="test-invoke-result">
              <Badge variant="secondary" className="font-mono text-[10px]">
                {run.data.id.slice(0, 8)}
              </Badge>
              <Badge variant="outline" className="text-[10px]">
                {run.data.status}
              </Badge>
              <span className="text-xs text-zinc-500">
                {run.data.total_tokens} tokens
                {run.error && ` · ${parseApiError(run.error).message}`}
              </span>
            </span>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
