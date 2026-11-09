"use client";

import { useState } from "react";
import { FlaskConical, Quote } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Input,
} from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError } from "@/lib/errors";
import { useKbMutations } from "@/hooks/useKnowledge";
import type { RetrieveTestResult } from "@/services/knowledge";

/** Retrieve-test playground. Citations only — no vectors on the wire; when
 *  refs_only the caller may not view content and every citation text is null. */
export function RetrievePlayground({ kbId }: { kbId: string }) {
  const mut = useKbMutations();
  const [query, setQuery] = useState("");
  const [topK, setTopK] = useState("5");
  const [threshold, setThreshold] = useState("");
  const [result, setResult] = useState<RetrieveTestResult | null>(null);

  async function run() {
    if (!query.trim() || mut.retrieve.isPending) return;
    setResult(null);
    const top_k = topK.trim() ? Number(topK) : undefined;
    const score_threshold = threshold.trim() ? Number(threshold) : undefined;
    if ((top_k !== undefined && !Number.isInteger(top_k)) || (score_threshold !== undefined && Number.isNaN(score_threshold))) {
      toast.error("top_k must be an integer; score_threshold a number.");
      return;
    }
    try {
      const r = await mut.retrieve.mutateAsync({ kbId, query: query.trim(), top_k, score_threshold });
      setResult(r);
      toast.success(r.citations.length > 0 ? `Retrieved ${r.citations.length} citation${r.citations.length === 1 ? "" : "s"}.` : "No citations.");
    } catch (e) {
      toast.error(parseApiError(e).message);
    }
  }

  return (
    <Card data-testid="retrieve-playground">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <FlaskConical className="size-4" /> Retrieve test
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="grid gap-2 md:grid-cols-[1fr_5rem_7rem_auto]">
          <label className="flex min-w-0 flex-col gap-1 text-xs" htmlFor="retrieve-query">
            <span className="font-medium">Query</span>
            <Input
              id="retrieve-query"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Ask against this knowledge base…"
              data-testid="retrieve-query"
              onKeyDown={(e) => {
                if (e.key === "Enter") void run();
              }}
            />
          </label>
          <label className="flex flex-col gap-1 text-xs" htmlFor="retrieve-top-k">
            <span className="font-medium">Top K</span>
            <Input
              id="retrieve-top-k"
              value={topK}
              onChange={(e) => setTopK(e.target.value)}
              placeholder="top_k"
              inputMode="numeric"
              data-testid="retrieve-top-k"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs" htmlFor="retrieve-threshold">
            <span className="font-medium">Threshold</span>
            <Input
              id="retrieve-threshold"
              value={threshold}
              onChange={(e) => setThreshold(e.target.value)}
              placeholder="threshold"
              inputMode="decimal"
              data-testid="retrieve-threshold"
            />
          </label>
          <span className="flex items-end">
            <Button size="sm" onClick={() => void run()} disabled={!query.trim() || mut.retrieve.isPending} data-testid="retrieve-run">
              {mut.retrieve.isPending ? "Retrieving…" : "Retrieve"}
            </Button>
          </span>
        </div>
        {mut.retrieve.isError && (
          <p className="text-xs text-red-600 dark:text-red-400" data-testid="retrieve-error">
            {parseApiError(mut.retrieve.error).message}
          </p>
        )}
        {result && (
          result.citations.length === 0 ? (
            <EmptyState
              title="No citations"
              description="Try a broader query or lower the score threshold."
              testId="retrieve-no-hits"
            />
          ) : (
            <div className="flex flex-col gap-2">
              <p className="text-[11px] text-zinc-500" data-testid="retrieve-meta">
                {result.citations.length} citation{result.citations.length === 1 ? "" : "s"} · {result.latency_ms.toFixed(0)} ms · {result.model_key}
                {result.refs_only ? " · references only (text redacted)" : ""}
              </p>
              <ol className="flex flex-col gap-2" data-testid="retrieve-hits">
                {result.citations.map((c, i) => (
                  <li
                    key={c.chunk_id}
                    data-testid={`retrieve-hit-${c.chunk_id}`}
                    className="flex gap-2.5 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800"
                  >
                    <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-tollma-100 font-mono text-[11px] font-semibold text-tollma-800 dark:bg-tollma-950/60 dark:text-tollma-200">
                      {i + 1}
                    </span>
                    <div className="flex min-w-0 flex-col gap-1.5">
                      <p className="flex items-start gap-1.5 text-xs text-zinc-600 dark:text-zinc-400">
                        <Quote className="mt-0.5 size-3 shrink-0 opacity-60" aria-hidden />
                        <span>
                          {c.chunk_no !== null && c.chunk_no !== undefined ? `chunk #${c.chunk_no} · ` : ""}
                          score {c.score.toFixed(3)}
                          {c.page_no !== null && c.page_no !== undefined ? ` · p. ${c.page_no}` : ""}
                          {c.section ? ` · ${c.section}` : ""}
                        </span>
                      </p>
                      {c.text && (
                        <p className="text-xs text-zinc-700 dark:text-zinc-300" data-testid={`retrieve-text-${c.chunk_id}`}>
                          {c.text}
                        </p>
                      )}
                      <p className="flex flex-wrap items-center gap-1.5">
                        <Badge variant="outline" className="font-mono text-[10px]" title={c.chunk_id}>
                          chunk {c.chunk_id.slice(0, 8)}
                        </Badge>
                        <Badge variant="secondary" className="font-mono text-[10px]" title={c.doc_id}>
                          doc {c.doc_id.slice(0, 8)}
                        </Badge>
                      </p>
                    </div>
                  </li>
                ))}
              </ol>
            </div>
          )
        )}
      </CardContent>
    </Card>
  );
}
