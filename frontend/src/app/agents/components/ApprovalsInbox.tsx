"use client";

import { useMemo, useState } from "react";
import { useQueries } from "@tanstack/react-query";
import { Inbox } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  ErrorState,
  LoadingState,
  Textarea,
} from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useAgentMutations, useAgentRuns } from "@/hooks/useAgents";
import { isAgentRunUnavailable, listRunApprovals } from "@/services/agentRuns";

/**
 * Approvals inbox. The backend exposes approvals per run only, so the inbox
 * aggregates pending approvals across this agent's `awaiting_approval` runs.
 * The reason comment rides along on every decision and the backend persists
 * it as `decision_note`; decided rows keep the note below (and render the
 * backend one whenever the list includes decided rows).
 */
export function ApprovalsInbox({ agentId }: { agentId: string }) {
  const mut = useAgentMutations();
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [decided, setDecided] = useState<
    Array<{ id: string; runId: string; status: "approved" | "rejected"; note: string | null }>
  >([]);

  const parked = useAgentRuns(agentId, { status: "awaiting_approval", refetchInterval: 5000 });

  const parkedIds = useMemo(() => (parked.data?.items ?? []).map((r) => r.id), [parked.data]);
  const approvalQueries = useQueries({
    queries: parkedIds.map((runId) => ({
      queryKey: ["agent-runs", "approvals", runId],
      queryFn: () => listRunApprovals(runId),
      refetchInterval: 5000,
    })),
  });

  const all = useMemo(
    () => approvalQueries.flatMap((q) => q.data ?? []),
    [approvalQueries],
  );
  // Locally decided rows drop out of pending at once (backend refetch lags).
  const pending = useMemo(
    () => all.filter((a) => a.status === "pending" && !decided.some((d) => d.id === a.id)),
    [all, decided],
  );
  const decidedFromBackend = useMemo(
    () => all.filter((a) => a.status !== "pending"),
    [all],
  );
  const loading = parked.isPending || approvalQueries.some((q) => q.isPending);
  const failed = approvalQueries.find((q) => q.error);

  async function decide(id: string, decision: "approve" | "reject") {
    setBusyId(id);
    try {
      const comment = reasons[id]?.trim() || null;
      const runId = pending.find((a) => a.id === id)?.run_id ?? "";
      if (decision === "approve") {
        await mut.approve.mutateAsync({ id, comment });
        toast.success("Approved — the run resumes.");
        setDecided((prev) => [...prev, { id, runId, status: "approved", note: comment }]);
      } else {
        await mut.reject.mutateAsync({ id, comment });
        toast.success("Rejected — the run is parked terminal.");
        setDecided((prev) => [...prev, { id, runId, status: "rejected", note: comment }]);
      }
      setReasons((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
    } catch (e) {
      toastApiError(e, { title: "Decision failed" });
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Card data-testid="approvals-inbox">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <Inbox className="size-4" aria-hidden />
          Approvals inbox
          {pending.length > 0 && (
            <Badge variant="warning" className="text-[10px]">
              {pending.length} pending
            </Badge>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {loading && <LoadingState message="Loading approvals…" className="py-4" />}
        {!loading && parked.error && !isAgentRunUnavailable(parked.error) && (
          <ErrorState
            title="Could not load approvals"
            message={parseApiError(parked.error).message}
            onRetry={() => void parked.refetch()}
          />
        )}
        {!loading && !parked.error && failed?.error && (
          <ErrorState
            title="Could not load approvals"
            message={parseApiError(failed.error).message}
            onRetry={() => void failed.refetch()}
          />
        )}
        {!loading &&
          !parked.error &&
          !failed?.error &&
          pending.length === 0 &&
          decidedFromBackend.length === 0 &&
          decided.length === 0 && (
          <EmptyState
            icon={Inbox}
            title="No pending approvals"
            description="Parked tool calls awaiting a human decision appear here."
            testId="no-approvals"
          />
        )}
        {!loading &&
          pending.map((a) => (
            <div
              key={a.id}
              className="flex flex-col gap-2 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800"
              data-testid={`approval-${a.id}`}
            >
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Badge variant="warning" className="font-mono text-[10px]">
                  {a.id.slice(0, 8)}
                </Badge>
                <span className="text-zinc-500">run {a.run_id.slice(0, 8)}</span>
                {a.expires_at && (
                  <span className="text-zinc-400">
                    expires {new Date(a.expires_at).toLocaleString("en-US")}
                  </span>
                )}
                {a.decision_note && (
                  <span className="text-zinc-500" data-testid={`approval-note-${a.id}`}>
                    note: {a.decision_note}
                  </span>
                )}
              </div>
              <Textarea
                value={reasons[a.id] ?? ""}
                onChange={(e) => setReasons((prev) => ({ ...prev, [a.id]: e.target.value }))}
                placeholder="Reason (recorded with your decision)…"
                data-testid={`approval-reason-${a.id}`}
              />
              <div className="flex justify-end gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busyId === a.id}
                  onClick={() => void decide(a.id, "reject")}
                  data-testid={`approval-reject-${a.id}`}
                >
                  Reject
                </Button>
                <Button
                  size="sm"
                  disabled={busyId === a.id}
                  onClick={() => void decide(a.id, "approve")}
                  data-testid={`approval-approve-${a.id}`}
                >
                  {busyId === a.id ? "Deciding…" : "Approve & resume"}
                </Button>
              </div>
            </div>
          ))}
        {(
          [
            ...decidedFromBackend
              .filter((a) => !pending.some((p) => p.id === a.id))
              .map((a) => ({
                id: a.id,
                runId: a.run_id,
                status: a.status,
                note: a.decision_note,
              })),
            ...decided
              .filter((d) => !decidedFromBackend.some((a) => a.id === d.id))
              .map((d) => ({ id: d.id, runId: d.runId, status: d.status, note: d.note })),
          ] as Array<{ id: string; runId: string; status: string; note: string | null }>
        ).map((a) => (
            <div
              key={`decided-${a.id}`}
              className="flex flex-col gap-1 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800"
              data-testid={`approval-decided-${a.id}`}
            >
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Badge variant="secondary" className="font-mono text-[10px]">
                  {a.id.slice(0, 8)}
                </Badge>
                <Badge
                  variant={a.status === "approved" ? "success" : "destructive"}
                  className="text-[10px]"
                >
                  {a.status}
                </Badge>
                {a.runId && <span className="text-zinc-500">run {a.runId.slice(0, 8)}</span>}
              </div>
              {a.note && (
                <p className="text-xs text-zinc-600 dark:text-zinc-300" data-testid={`approval-note-${a.id}`}>
                  {a.note}
                </p>
              )}
            </div>
          ))}
        <p className="text-[11px] text-zinc-400">
          Reasons are persisted with the decision; the backend resumes (approve) or parks (reject)
          the run.
        </p>
      </CardContent>
    </Card>
  );
}
