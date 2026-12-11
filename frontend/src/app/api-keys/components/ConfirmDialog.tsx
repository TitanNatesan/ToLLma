"use client";

import { ConfirmDialog as SharedConfirmDialog } from "@/components/ui/ConfirmDialog";
import { apiKeyErrorMessage } from "@/services/apiKeys";

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: React.ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  destructive?: boolean;
  onConfirm: () => Promise<void> | void;
  onClose: () => void;
}

/**
 * Small confirm modal with inline error + busy state; parent closes on success.
 *
 * Thin legacy wrapper: pins the historical `key-confirm-*` test ids and the
 * FastAPI `detail`-shape error mapper, delegating to the single shared
 * implementation in `@/components/ui/ConfirmDialog`.
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  cancelLabel = "Cancel",
  destructive = false,
  onConfirm,
  onClose,
}: ConfirmDialogProps) {
  return (
    <SharedConfirmDialog
      open={open}
      title={title}
      description={description}
      confirmLabel={confirmLabel}
      cancelLabel={cancelLabel}
      destructive={destructive}
      onConfirm={onConfirm}
      onClose={onClose}
      testId="key-confirm-dialog"
      confirmTestId="key-confirm-action"
      errorMessage={(e) => apiKeyErrorMessage(e, "The action could not be completed.")}
    />
  );
}
