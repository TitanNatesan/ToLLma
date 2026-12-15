"use client";

import { useRef, useState } from "react";
import { FileUp } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  DataTable,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui";
import { ConfirmDialog } from "@/app/api-keys/components/ConfirmDialog";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useKbDocuments, useKbMutations } from "@/hooks/useKnowledge";
import { isKbUnavailable, uploadKbDocument, validateKbFile, type KbDocument } from "@/services/knowledge";

function statusVariant(status: string): "secondary" | "outline" | "success" | "destructive" {
  if (status === "ready") return "success";
  if (status === "failed") return "destructive";
  if (status === "uploaded" || status === "extracting" || status === "chunking" || status === "embedding") {
    return "secondary";
  }
  return "outline";
}

/** Documents card for one knowledge base: upload (queues a server-side
 *  ingest job; the status badge then tracks uploaded → extracting →
 *  chunking → embedding → ready/failed), reindex, and delete. Client-side
 *  file validation (validateKbFile) is only a pre-check — the server
 *  re-validates on upload. */
export function DocumentsPanel({ kbId }: { kbId: string }) {
  const docs = useKbDocuments(kbId);
  const mut = useKbMutations();
  const fileRef = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<KbDocument | null>(null);

  async function onFile(file: File | undefined) {
    if (!file || uploading) return;
    const rejection = validateKbFile(file);
    if (rejection) {
      toast.error(rejection);
      if (fileRef.current) fileRef.current.value = "";
      return;
    }
    setUploading(true);
    try {
      const r = await uploadKbDocument(kbId, file);
      toast.success(`"${file.name}" uploaded — ingest job ${r.job_id.slice(0, 8)}… queued.`);
    } catch (e) {
      toastApiError(e, { title: "Upload failed" });
    } finally {
      setUploading(false);
      // Cleared so re-picking the same file fires onChange again.
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  return (
    <Card data-testid="documents-card">
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-sm">
          Documents
          <span>
            <input
              ref={fileRef}
              type="file"
              className="hidden"
              aria-label="Upload document"
              accept="text/plain,text/markdown,text/csv,text/html,application/pdf,.txt,.md,.markdown,.csv,.html,.htm,.pdf"
              data-testid="doc-file-input"
              onChange={(e) => void onFile(e.target.files?.[0])}
            />
            <Button
              size="sm"
              onClick={() => fileRef.current?.click()}
              disabled={uploading}
              data-testid="doc-upload"
            >
              <FileUp data-icon="inline-start" />
              {uploading ? "Uploading…" : "Upload"}
            </Button>
          </span>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {docs.isPending ? (
          <LoadingState message="Loading documents…" />
        ) : docs.error ? (
          isKbUnavailable(docs.error) ? (
            <EmptyState
              title="Documents aren't available yet"
              description="The knowledge service is still rolling out."
              testId="docs-unavailable"
            />
          ) : (
            <ErrorState
              title="Could not load documents"
              message={parseApiError(docs.error).message}
              onRetry={() => void docs.refetch()}
            />
          )
        ) : (docs.data?.items.length ?? 0) === 0 ? (
          <EmptyState
            title="No documents yet"
            description="Upload a file to start ingesting. Each upload creates a new version + ingest job."
            testId="no-docs"
          />
        ) : (
          <DataTable<KbDocument>
            testId="documents-table"
            rows={docs.data!.items}
            rowKey={(r) => r.id}
            rowTestId={(r) => `doc-row-${r.id}`}
            columns={[
              {
                key: "file",
                header: "File",
                render: (r) => (
                  <span className="flex flex-col gap-1">
                    <span className="font-medium text-zinc-900 dark:text-zinc-100">{r.filename}</span>
                    {r.error && (
                      <span className="text-[11px] text-red-600 dark:text-red-400" data-testid={`doc-error-${r.id}`}>
                        {r.error.slice(0, 160)}
                      </span>
                    )}
                  </span>
                ),
              },
              {
                key: "status",
                header: "Status",
                render: (r) => (
                  <span className="flex flex-wrap items-center gap-1.5">
                    <Badge variant={statusVariant(r.status)} className="text-[10px] capitalize">
                      {r.status}
                    </Badge>
                    <Badge variant="outline" className="text-[10px]">
                      v{r.version_no}
                    </Badge>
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
                      onClick={() => {
                        void (async () => {
                          try {
                            const j = await mut.reindex.mutateAsync({ kbId, docId: r.id });
                            toast.success(`Reindex queued (job ${j.job_id.slice(0, 8)}…). Old chunks retained.`);
                          } catch (e) {
                            toastApiError(e, { title: "Reindex failed" });
                          }
                        })();
                      }}
                      disabled={mut.reindex.isPending}
                      data-testid={`doc-reindex-${r.id}`}
                    >
                      Reindex
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-[11px] text-red-600 hover:bg-red-50 hover:text-red-700 dark:hover:bg-red-950/20"
                      onClick={() => setDeleteTarget(r)}
                      data-testid={`doc-delete-${r.id}`}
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
      <ConfirmDialog
        open={!!deleteTarget}
        destructive
        title={`Delete “${deleteTarget?.filename ?? ""}”?`}
        description="Chunks and Qdrant points are purged and the row is tombstoned. All versions go unless a version is pinned elsewhere."
        confirmLabel="Delete document"
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await mut.removeDocument.mutateAsync({ kbId, docId: deleteTarget.id });
            toast.success(`Document "${deleteTarget.filename}" deleted.`);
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
