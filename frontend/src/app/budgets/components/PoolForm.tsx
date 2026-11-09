"use client";

import { useState } from "react";
import { Loader2, Wallet } from "lucide-react";
import { BudgetBar } from "@/app/api-keys/components/BudgetBar";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Input,
  Select,
} from "@/components/ui";
import { budgetErrorMessage } from "@/services/budgets";
import type { BudgetPool } from "@/types/budgets";
import {
  POOL_SCOPES,
  POOL_WINDOWS,
  poolFormToCreate,
  validatePoolForm,
  type PoolCreatePayload,
  type PoolFormValues,
} from "./poolValidation";

interface PoolFormProps {
  mode: "create" | "edit";
  pool?: BudgetPool | null;
  /** Prefill for a new user-scoped pool (the signed-in user id). */
  defaultScopeId?: string | null;
  onCreate?: (values: PoolCreatePayload) => Promise<void>;
  onUpdate?: (id: string, values: { limit_usd: number; notify_at_pct: number }) => Promise<void>;
  onClose: () => void;
}

/** Create (full scope form) and edit (limits only) dialog for a budget pool. */
export function PoolForm({ mode, pool, defaultScopeId, onCreate, onUpdate, onClose }: PoolFormProps) {
  const editing = mode === "edit" && !!pool;
  const [values, setValues] = useState<PoolFormValues>({
    scopeType: (pool?.scope_type as PoolFormValues["scopeType"]) ?? "user",
    scopeId: pool?.scope_id ?? defaultScopeId ?? "",
    window: (pool?.window as PoolFormValues["window"]) ?? "rolling",
    limitUsd: pool ? String(pool.limit_usd) : "",
    notifyAtPct: pool ? String(pool.notify_at_pct) : "80",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function patch(part: Partial<PoolFormValues>) {
    setValues((prev) => ({ ...prev, ...part }));
  }

  async function submit() {
    const problem = validatePoolForm(values);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (editing && pool) {
        await onUpdate?.(pool.id, {
          limit_usd: Number(values.limitUsd),
          notify_at_pct: Number(values.notifyAtPct),
        });
      } else {
        await onCreate?.(poolFormToCreate(values));
      }
    } catch (e) {
      setError(budgetErrorMessage(e, "Could not save the pool."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next && !busy) onClose();
      }}
    >
      <DialogContent className="max-w-lg p-5" data-testid="pool-form-dialog">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          {editing ? "Edit budget pool" : "Create budget pool"}
        </DialogTitle>
        <DialogDescription asChild>
          <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
            {editing
              ? "Caps only — scope and window are fixed after creation."
              : "Caps only — enforcement reuses the existing key-policy path. Agent scopes arrive later."}
          </p>
        </DialogDescription>

        <div className="mt-4 space-y-4">
          {!editing && (
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="flex min-w-0 flex-col gap-1">
                <label
                  htmlFor="pool-scope-type"
                  className="text-[10px] font-medium uppercase tracking-wider text-zinc-400"
                >
                  Scope
                </label>
                <Select
                  id="pool-scope-type"
                  value={values.scopeType}
                  onChange={(event) =>
                    patch({ scopeType: event.target.value as PoolFormValues["scopeType"] })
                  }
                  disabled={busy}
                  data-testid="pool-scope-type"
                  aria-label="Scope type"
                >
                  {POOL_SCOPES.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="flex min-w-0 flex-col gap-1">
                <label
                  htmlFor="pool-window"
                  className="text-[10px] font-medium uppercase tracking-wider text-zinc-400"
                >
                  Window
                </label>
                <Select
                  id="pool-window"
                  value={values.window}
                  onChange={(event) =>
                    patch({ window: event.target.value as PoolFormValues["window"] })
                  }
                  disabled={busy}
                  data-testid="pool-window"
                  aria-label="Window"
                >
                  {POOL_WINDOWS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </Select>
              </div>
            </div>
          )}

          {!editing && (
            <div className="flex min-w-0 flex-col gap-1">
              <label
                htmlFor="pool-scope-id"
                className="text-[10px] font-medium uppercase tracking-wider text-zinc-400"
              >
                Scope ID (UUID)
              </label>
              <Input
                id="pool-scope-id"
                value={values.scopeId}
                onChange={(event) => patch({ scopeId: event.target.value })}
                placeholder="User, organization or key id"
                className="h-9 font-mono text-xs"
                data-testid="pool-scope-id"
              />
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="flex min-w-0 flex-col gap-1">
              <label
                htmlFor="pool-limit"
                className="text-[10px] font-medium uppercase tracking-wider text-zinc-400"
              >
                Limit (USD)
              </label>
              <Input
                id="pool-limit"
                type="number"
                inputMode="decimal"
                min={0}
                step={0.01}
                value={values.limitUsd}
                onChange={(event) => patch({ limitUsd: event.target.value })}
                placeholder="10.00"
                className="h-9 text-sm tabular-nums [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                data-testid="pool-limit"
              />
            </div>
            <div className="flex min-w-0 flex-col gap-1">
              <label
                htmlFor="pool-notify"
                className="text-[10px] font-medium uppercase tracking-wider text-zinc-400"
              >
                Notify at (%)
              </label>
              <Input
                id="pool-notify"
                type="number"
                inputMode="numeric"
                min={1}
                max={100}
                step={1}
                value={values.notifyAtPct}
                onChange={(event) => patch({ notifyAtPct: event.target.value })}
                placeholder="80"
                className="h-9 text-sm tabular-nums [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                data-testid="pool-notify"
              />
            </div>
          </div>

          {values.limitUsd.trim() !== "" && Number.isFinite(Number(values.limitUsd)) && Number(values.limitUsd) > 0 && (
            <div className="rounded-lg border border-zinc-200/80 bg-zinc-50/40 p-3 dark:border-zinc-800/80 dark:bg-zinc-900/30">
              <div className="mb-1 flex items-center gap-1.5 text-[10px] font-medium uppercase tracking-wider text-zinc-400">
                <Wallet className="size-3" />
                Preview
              </div>
              <BudgetBar cost={0} maxBudget={Number(values.limitUsd)} windowLabel={values.window} testId="pool-form-preview" />
            </div>
          )}

          {error && (
            <p
              className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300"
              data-testid="pool-form-error"
              role="alert"
            >
              {error}
            </p>
          )}
        </div>

        <div className="mt-5 flex justify-end gap-2 border-t border-zinc-200 pt-3 dark:border-zinc-800">
          <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button size="sm" onClick={() => void submit()} disabled={busy} data-testid="pool-form-submit">
            {busy && <Loader2 className="size-3.5 animate-spin" />}
            {editing ? "Save changes" : "Create pool"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
