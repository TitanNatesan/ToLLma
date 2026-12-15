"use client";

import { useState } from "react";
import { ArrowLeftRight } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  ErrorState,
  Input,
  LoadingState,
} from "@/components/ui";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useEmbeddingMigration, useKbMutations } from "@/hooks/useKnowledge";
import { isKbUnavailable, isUuid, migrationProgress } from "@/services/knowledge";

type PendingAction = "cutover" | "rollback" | "retire";

const ACTION_COPY: Record<PendingAction, { title: string; description: string; confirm: string }> = {
  cutover: {
    title: "Cut over to the new embeddings?",
    description:
      "Flips the read pin to the new collection in one update. Runs only after validation passes.",
    confirm: "Cut over",
  },
  rollback: {
    title: "Roll back to the old embeddings?",
    description: "Flips the pin back. Old rows stay stale but queryable.",
    confirm: "Roll back",
  },
  retire: {
    title: "Retire the old collection?",
    description:
      "Drops the old collection offline after the retention window. Terminal — the old embeddings are gone.",
    confirm: "Retire",
  },
};

/** Embedding-model migration card: start a dual-write/backfill to a new
 *  model, then cut over (flip the read pin), roll back, or retire the old
 *  collection. This panel gates only on a UUID-shaped target and a
 *  pending mutation; state/validation gating (e.g. cutover only after
 *  validation passes) is enforced by the server and surfaces as toasts. */
export function MigrationPanel({ kbId }: { kbId: string }) {
  const mig = useEmbeddingMigration(kbId);
  const mut = useKbMutations();
  const [toModel, setToModel] = useState("");
  const [pending, setPending] = useState<PendingAction | null>(null);
  const toModelInvalid = toModel.trim() !== "" && !isUuid(toModel);

  async function run(action: PendingAction) {
    try {
      if (action === "cutover") await mut.cutover.mutateAsync(kbId);
      if (action === "rollback") await mut.rollback.mutateAsync(kbId);
      if (action === "retire") await mut.retire.mutateAsync(kbId);
      toast.success(`${ACTION_COPY[action].confirm} done.`);
      setPending(null);
    } catch (e) {
      toastApiError(e, { title: `${ACTION_COPY[action].confirm} failed` });
      throw e;
    }
  }

  const busy = mut.cutover.isPending || mut.rollback.isPending || mut.retire.isPending;

  return (
    <Card data-testid="migration-card">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <ArrowLeftRight className="size-4" /> Embedding migration
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {mig.isPending ? (
          <LoadingState message="Loading migration state…" />
        ) : mig.error ? (
          isKbUnavailable(mig.error) ? (
            <EmptyState
              title="No migration state"
              description="The knowledge service is still rolling out."
              testId="migration-unavailable"
            />
          ) : (
            <ErrorState
              title="Could not load migration state"
              message={parseApiError(mig.error).message}
              onRetry={() => void mig.refetch()}
            />
          )
        ) : (
          <>
            <MigrationStateView
              state={mig.data!.state}
              toModel={mig.data!.to_model_id}
              total={mig.data!.total_chunks}
              indexed={mig.data!.indexed_chunks}
              validation={mig.data!.validation ?? null}
            />
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex min-w-52 flex-1 flex-col gap-1 text-xs" htmlFor="migration-to-model">
                <span className="font-medium">New model (to_model_id, UUID)</span>
                <Input
                  id="migration-to-model"
                  value={toModel}
                  onChange={(e) => setToModel(e.target.value)}
                  placeholder="e.g. 123e4567-e89b-12d3-a845-426614174000"
                  aria-invalid={toModelInvalid}
                  data-testid="migration-to-model"
                />
                <span className="text-[11px] text-zinc-500">
                  UUID of a registered embedding model — text keys are rejected by the server.
                </span>
              </label>
              {toModelInvalid && (
                <p className="text-xs text-red-600 dark:text-red-400" data-testid="migration-to-model-error">
                  Must be a UUID.
                </p>
              )}
              <Button
                size="sm"
                variant="outline"
                disabled={!isUuid(toModel) || mut.startMigration.isPending}
                onClick={() => {
                  void (async () => {
                    try {
                      await mut.startMigration.mutateAsync({ kbId, to_model_id: toModel.trim() });
                      toast.success("Migration started — dual-write + backfill running.");
                      setToModel("");
                    } catch (e) {
                      toastApiError(e, { title: "Migration start failed" });
                    }
                  })();
                }}
                data-testid="migration-start"
              >
                {mut.startMigration.isPending ? "Starting…" : "Start migration"}
              </Button>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => setPending("cutover")}
                data-testid="migration-cutover"
              >
                Cut over
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => setPending("rollback")}
                data-testid="migration-rollback"
              >
                Roll back
              </Button>
              <Button
                size="sm"
                variant="ghost"
                className="text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                disabled={busy}
                onClick={() => setPending("retire")}
                data-testid="migration-retire"
              >
                Retire old
              </Button>
            </div>
            {mut.startMigration.isError && (
              <p className="text-xs text-red-600 dark:text-red-400" data-testid="migration-start-error">
                {parseApiError(mut.startMigration.error).message}
              </p>
            )}
          </>
        )}
      </CardContent>
      <ConfirmDialog
        open={pending !== null}
        destructive={pending === "retire"}
        title={pending ? ACTION_COPY[pending].title : ""}
        description={pending ? ACTION_COPY[pending].description : ""}
        confirmLabel={pending ? ACTION_COPY[pending].confirm : ""}
        onConfirm={() => (pending ? run(pending) : Promise.resolve())}
        onClose={() => setPending(null)}
      />
    </Card>
  );
}

function MigrationStateView({
  state,
  toModel,
  total,
  indexed,
  validation,
}: {
  state: string;
  toModel: string | null;
  total: number;
  indexed: number;
  validation: { passed: boolean; detail?: string | null } | null;
}) {
  const progress = migrationProgress({ state, total_chunks: total, indexed_chunks: indexed });
  return (
    <div className="flex flex-col gap-2" data-testid="migration-state">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={state === "cut_over" ? "success" : state === "retired" ? "secondary" : "outline"} className="text-[11px] capitalize">
          {state.replace(/_/g, " ")}
        </Badge>
        {toModel && (
          <span className="font-mono text-[11px] text-zinc-500" data-testid="migration-target">
            → {toModel}
          </span>
        )}
        {validation && (
          <Badge variant={validation.passed ? "success" : "destructive"} className="text-[10px]" data-testid="migration-validation">
            validation {validation.passed ? "passed" : "failed"}
          </Badge>
        )}
      </div>
      {progress !== null && (
        <div
          className="h-1.5 overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800"
          role="progressbar"
          aria-valuenow={Math.round(progress * 100)}
          aria-valuemin={0}
          aria-valuemax={100}
          data-testid="migration-progress"
        >
          <div className="h-full bg-tollma-600 transition-all dark:bg-tollma-500" style={{ width: `${Math.round(progress * 100)}%` }} />
        </div>
      )}
      <p className="text-[11px] text-zinc-500">
        {indexed} / {total} chunks indexed
        {validation?.detail ? ` · ${validation.detail}` : ""}
      </p>
    </div>
  );
}
