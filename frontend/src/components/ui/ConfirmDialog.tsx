"use client";

import { useState } from "react";
import { AlertTriangle, Loader2 } from "lucide-react";
import { parseApiError } from "@/lib/errors";
import { Button, Dialog, DialogContent, DialogDescription, DialogTitle } from "./primitives";

export interface SharedConfirmDialogProps {
  open: boolean;
  title: string;
  description: React.ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  destructive?: boolean;
  /** External busy (e.g. a mutation pending outside the dialog). */
  busy?: boolean;
  onConfirm: () => Promise<void> | void;
  onClose: () => void;
  testId?: string;
  confirmTestId?: string;
  titleClassName?: string;
  /** Maps a confirm failure to the inline error text. */
  errorMessage?: (error: unknown) => string;
}

/**
 * Single shared danger/confirm dialog. Never a browser alert.
 *
 * Superset of the two page-level duplicates it replaces: inline error +
 * busy state, destructive guard icon, close blocked while working, and
 * auto-close on successful confirm (callers that already close themselves
 * in `onConfirm` are unaffected — the extra `onClose` is idempotent).
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  cancelLabel = "Cancel",
  destructive = false,
  busy: busyProp = false,
  onConfirm,
  onClose,
  testId = "confirm-dialog",
  confirmTestId,
  titleClassName = "text-sm font-semibold text-zinc-900 dark:text-zinc-100",
  errorMessage = (e: unknown) => parseApiError(e).message,
}: SharedConfirmDialogProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      await onConfirm();
      onClose();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const working = busy || busyProp;
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !working) {
          setError(null);
          onClose();
        }
      }}
    >
      <DialogContent className="max-w-md p-4" data-testid={testId}>
        <div className="flex items-start gap-3">
          {destructive && (
            <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg bg-red-100 text-red-600 dark:bg-red-950/60 dark:text-red-400">
              <AlertTriangle className="size-4" aria-hidden />
            </span>
          )}
          <div className="min-w-0 flex-1">
            <DialogTitle className={titleClassName}>{title}</DialogTitle>
            <DialogDescription asChild>
              <div className="mt-1.5 text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">
                {description}
              </div>
            </DialogDescription>
            {error && (
              <div className="mt-3">
                <p className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300">
                  {error}
                </p>
              </div>
            )}
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="outline" size="sm" onClick={onClose} disabled={working}>
                {cancelLabel}
              </Button>
              <Button
                variant={destructive ? "destructive" : "default"}
                size="sm"
                onClick={() => void confirm()}
                disabled={working}
                data-testid={confirmTestId ?? `${testId}-action`}
              >
                {working && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
                {confirmLabel}
              </Button>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
