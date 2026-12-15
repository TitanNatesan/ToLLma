"use client";

import { useState } from "react";
import { SlidersHorizontal } from "lucide-react";
import { Button, Card, CardContent, CardHeader, CardTitle, Textarea } from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError } from "@/lib/errors";
import { useKbMutations } from "@/hooks/useKnowledge";
import {
  defaultRetrievalConfig,
  parseRetrievalConfig,
  type RetrievalConfig,
} from "@/services/knowledge";

/** Retrieval-config editor (raw JSON). The text is parsed/validated by
 *  parseRetrievalConfig before saving — invalid JSON never reaches the
 *  mutation. Chunking changes apply to future documents only; existing
 *  chunks are untouched until a document is reindexed. */
export function RetrievalConfigEditor({
  kbId,
  stored,
}: {
  kbId: string;
  stored: RetrievalConfig | null;
}) {
  const mut = useKbMutations();
  // The parent keys this component by KB id, so state initializes fresh per base.
  const [raw, setRaw] = useState(() => JSON.stringify(stored ?? defaultRetrievalConfig(), null, 2));
  const [error, setError] = useState<string | null>(null);

  async function save() {
    const { config, error: parseError } = parseRetrievalConfig(raw);
    setError(parseError);
    if (parseError) return;
    try {
      await mut.update.mutateAsync({ id: kbId, body: { retrieval_config: config } });
      toast.success("Retrieval config saved.");
    } catch (e) {
      toast.error(parseApiError(e).message);
    }
  }

  return (
    <Card data-testid="retrieval-config-card">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <SlidersHorizontal className="size-4" /> Retrieval config
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        <Textarea
          value={raw}
          onChange={(e) => setRaw(e.target.value)}
          rows={5}
          spellCheck={false}
          className="font-mono text-xs"
          aria-label="Retrieval config JSON"
          data-testid="retrieval-config-input"
        />
        {(error || mut.update.isError) && (
          <p className="text-xs text-red-600 dark:text-red-400" data-testid="retrieval-config-error">
            {error ?? (mut.update.isError ? parseApiError(mut.update.error).message : "")}
          </p>
        )}
        <div className="flex justify-end">
          <Button size="sm" onClick={() => void save()} disabled={mut.update.isPending} data-testid="retrieval-config-save">
            {mut.update.isPending ? "Saving…" : "Save config"}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
