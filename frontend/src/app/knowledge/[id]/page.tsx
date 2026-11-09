"use client";

import { use, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, Database } from "lucide-react";
import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  LoadingState,
  PageContainer,
  PageHeader,
} from "@/components/ui";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useKb, useKbMutations } from "@/hooks/useKnowledge";
import { isKbUnavailable } from "@/services/knowledge";
import { DocumentsPanel } from "./components/DocumentsPanel";
import { MigrationPanel } from "./components/MigrationPanel";
import { RetrievalConfigEditor } from "./components/RetrievalConfigEditor";
import { RetrievePlayground } from "./components/RetrievePlayground";

export default function KbDetailPage({ params }: { params: Promise<{ id: string }> }) {
  // Next 16 passes params as a promise; `use` unwraps it in Client Components.
  const { id } = use(params);
  const router = useRouter();
  const mut = useKbMutations();
  const detail = useKb(id);

  const [deleteOpen, setDeleteOpen] = useState(false);

  return (
    <PageContainer testId="kb-detail-page">
      <PageHeader
        title={
          <span className="flex min-w-0 items-center gap-2">
            <Link
              href="/knowledge"
              aria-label="Back to knowledge bases"
              data-testid="kb-back"
              className="flex size-7 shrink-0 items-center justify-center rounded-md text-zinc-500 transition-colors hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
            >
              <ArrowLeft className="size-4" />
            </Link>
            <span className="truncate">{detail.data?.name ?? "Knowledge base"}</span>
          </span>
        }
        actions={
          detail.data ? (
            <Button
              size="sm"
              variant="ghost"
              className="text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
              onClick={() => setDeleteOpen(true)}
              disabled={mut.remove.isPending}
              data-testid="kb-delete"
            >
              Delete
            </Button>
          ) : undefined
        }
      />

      <div className="flex flex-col gap-4 px-4">
        {detail.isPending ? (
          <LoadingState message="Loading knowledge base…" className="py-12" />
        ) : detail.error || !detail.data ? (
          isKbUnavailable(detail.error) ? (
            <EmptyState
              icon={Database}
              title="Knowledge base not found"
              description="It may have been deleted, or the knowledge service isn't available yet."
              testId="kb-not-found"
              action={
                <Button size="sm" variant="outline" onClick={() => router.push("/knowledge")}>
                  Back to knowledge
                </Button>
              }
            />
          ) : (
            <ErrorState
              title="Could not load knowledge base"
              message={detail.error ? parseApiError(detail.error).message : "Knowledge base not found."}
              onRetry={() => void detail.refetch()}
            />
          )
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2" data-testid="kb-meta">
              <Badge variant="secondary" className="text-[11px]">
                {detail.data.owner_org_id ? "Organization" : "Personal"}
              </Badge>
              {detail.data.embedding_model_id && (
                <Badge variant="outline" className="font-mono text-[11px]" data-testid="kb-model">
                  {detail.data.embedding_model_id}
                </Badge>
              )}
            </div>

            <DocumentsPanel kbId={id} />
            <RetrievalConfigEditor key={id} kbId={id} stored={detail.data.retrieval_config} />
            <MigrationPanel kbId={id} />
            <RetrievePlayground kbId={id} />
          </>
        )}
      </div>

      <ConfirmDialog
        open={deleteOpen}
        destructive
        title={`Delete “${detail.data?.name ?? ""}”?`}
        description="The base, its documents, and indexed chunks are soft-deleted. Retrieval stops immediately. This cannot be undone."
        confirmLabel="Delete knowledge base"
        onConfirm={async () => {
          try {
            await mut.remove.mutateAsync(id);
            toast.success("Knowledge base deleted.");
            router.push("/knowledge");
          } catch (e) {
            toastApiError(e, { title: "Delete failed" });
            throw e;
          }
        }}
        onClose={() => setDeleteOpen(false)}
      />
    </PageContainer>
  );
}
