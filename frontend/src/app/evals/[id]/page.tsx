"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, FlaskConical } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  DataTable,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  EmptyState,
  ErrorState,
  Input,
  LoadingState,
  PageContainer,
  PageHeader,
  Select,
  Textarea,
} from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError, toastApiError } from "@/lib/errors";
import { useOrgStore } from "@/store/org";
import {
  useEvalCompare,
  useEvalDataset,
  useEvalItems,
  useEvalMutations,
  useEvalRun,
  useEvalRunFailures,
  useEvalRunResults,
  useEvalRuns,
} from "@/hooks/useEvals";
import {
  EVAL_TARGET_TYPES,
  isEvalRunTerminal,
  isEvalUnavailable,
  parseBulkItems,
  parseExpected,
  type CaseResult,
  type EvalItem,
  type EvalRun,
  type FailureAnalysis,
  type RunComparison,
} from "@/services/evals";

function runVariant(status: string): "secondary" | "outline" | "destructive" | "success" {
  if (status === "succeeded") return "success";
  if (status === "failed") return "destructive";
  if (status === "running" || status === "queued") return "secondary";
  return "outline";
}

/**
 * Dataset detail: items, runs, and the selected run's per-item results plus
 * failure analysis. Runs score asynchronously: the run query polls status
 * until terminal, but results/failures have no polling interval, so they can
 * lag behind run completion until a refetch or a run change. Selection falls
 * back to the first listed run whenever the selected id is absent from the
 * runs list. If any of the dataset/items/runs queries reports evals
 * unavailable, the whole page shows the unavailable empty state instead of
 * the cards.
 */
export default function EvalDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const context = useOrgStore((s) => s.context);
  const orgId = context.type === "org" ? context.orgId : null;
  const [itemOpen, setItemOpen] = useState(false);
  const [bulkOpen, setBulkOpen] = useState(false);
  const [runOpen, setRunOpen] = useState(false);
  const [compareOpen, setCompareOpen] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);

  const dataset = useEvalDataset(id, orgId);
  const items = useEvalItems(id, { org_id: orgId });
  const runs = useEvalRuns(id, { org_id: orgId });
  const runIds = useMemo(() => (runs.data?.items ?? []).map((r) => r.id), [runs.data]);
  const effectiveRunId =
    selectedRunId && runIds.includes(selectedRunId) ? selectedRunId : (runIds[0] ?? null);
  const run = useEvalRun(effectiveRunId, orgId);
  const results = useEvalRunResults(effectiveRunId, orgId);
  const failures = useEvalRunFailures(effectiveRunId, orgId);

  const unavailable = [dataset.error, items.error, runs.error].find((e) => e && isEvalUnavailable(e));

  return (
    <>
      <PageContainer
        header={
          <PageHeader
            title={
              <span className="flex items-center gap-2">
                <Link
                  href="/evals"
                  aria-label="Back to evals"
                  data-testid="eval-back"
                  className="flex size-7 items-center justify-center rounded-md text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
                >
                  <ArrowLeft className="size-4" />
                </Link>
                {dataset.data?.name ?? "Dataset"}
              </span>
            }
            subtitle="Items, runs, results comparison, and failure analysis."
            actions={
              <span className="flex flex-wrap gap-2">
                <Button size="sm" variant="outline" onClick={() => setBulkOpen(true)} data-testid="eval-bulk-open">
                  Bulk add
                </Button>
                <Button size="sm" variant="outline" onClick={() => setItemOpen(true)} data-testid="eval-item-open">
                  Add item
                </Button>
                <Button size="sm" variant="outline" onClick={() => setCompareOpen(true)} data-testid="eval-compare-open">
                  Compare runs
                </Button>
                <Button size="sm" onClick={() => setRunOpen(true)} data-testid="eval-run-open">
                  Start run
                </Button>
              </span>
            }
          />
        }
        testId="eval-detail-page"
      >
        {unavailable ? (
          <EmptyState
            icon={FlaskConical}
            title="Evals aren't available yet"
            description="The evals service is still rolling out. Your existing workflows keep working."
            testId="evals-unavailable"
          />
        ) : (
          <>
            <ItemsCard
              items={items.data?.items ?? []}
              isPending={items.isPending}
              error={items.error}
              onRetry={() => void items.refetch()}
            />
            <RunsCard
              runs={runs.data?.items ?? []}
              isPending={runs.isPending}
              error={runs.error}
              onRetry={() => void runs.refetch()}
              selectedId={effectiveRunId}
              onSelect={setSelectedRunId}
            />
            {effectiveRunId && (
              <RunResultCard
                run={run.data ?? null}
                isPending={run.isPending}
                error={run.error}
                onRetry={() => void run.refetch()}
                results={results.data ?? null}
                resultsPending={results.isPending}
                resultsError={results.error}
                onResultsRetry={() => void results.refetch()}
                failures={failures.data ?? null}
                failuresPending={failures.isPending}
                failuresError={failures.error}
                onFailuresRetry={() => void failures.refetch()}
              />
            )}
          </>
        )}
      </PageContainer>

      {itemOpen && <AddItemDialog datasetId={id} orgId={orgId} onClose={() => setItemOpen(false)} />}
      {bulkOpen && <BulkAddDialog datasetId={id} orgId={orgId} onClose={() => setBulkOpen(false)} />}
      {runOpen && <StartRunDialog datasetId={id} orgId={orgId} onClose={() => setRunOpen(false)} />}
      {compareOpen && (
        <CompareRunsDialog
          runIds={runIds}
          initialBase={effectiveRunId}
          orgId={orgId}
          onClose={() => setCompareOpen(false)}
        />
      )}
    </>
  );
}

function expectedPreview(expected: Record<string, unknown> | null): string {
  if (!expected) return "—";
  const text = JSON.stringify(expected);
  return text.length > 120 ? `${text.slice(0, 120)}…` : text;
}

function ItemsCard({
  items,
  isPending,
  error,
  onRetry,
}: {
  items: EvalItem[];
  isPending: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  return (
    <Card data-testid="eval-items-card">
      <CardHeader>
        <CardTitle className="text-sm">
          Items{" "}
          {items.length > 0 && (
            <Badge variant="secondary" className="ml-1 text-[10px]">
              {items.length}
            </Badge>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent>
        {isPending ? (
          <LoadingState message="Loading items…" />
        ) : error ? (
          <ErrorState title="Could not load items" message={parseApiError(error).message} onRetry={onRetry} />
        ) : items.length === 0 ? (
          <EmptyState
            icon={FlaskConical}
            title="No items yet"
            description="Add items singly (expected is a JSON object) or paste a JSON array (bulk, up to 500)."
            testId="no-items"
          />
        ) : (
          <DataTable<EvalItem>
            testId="eval-items-table"
            rows={items}
            rowKey={(r) => r.id}
            rowTestId={(r) => `eval-item-${r.id}`}
            columns={[
              {
                key: "input",
                header: "Input ref",
                render: (r) => <span className="font-mono text-[11px]">{r.input_ref}</span>,
              },
              {
                key: "expected",
                header: "Expected",
                render: (r) => (
                  <span className="block max-w-md truncate font-mono text-[11px]" title={expectedPreview(r.expected)}>
                    {expectedPreview(r.expected)}
                  </span>
                ),
              },
            ]}
          />
        )}
      </CardContent>
    </Card>
  );
}

function RunsCard({
  runs,
  isPending,
  error,
  onRetry,
  selectedId,
  onSelect,
}: {
  runs: EvalRun[];
  isPending: boolean;
  error: unknown;
  onRetry: () => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <Card data-testid="eval-runs-card">
      <CardHeader>
        <CardTitle className="text-sm">
          Runs{" "}
          {runs.length > 0 && (
            <Badge variant="secondary" className="ml-1 text-[10px]">
              {runs.length}
            </Badge>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent>
        {isPending ? (
          <LoadingState message="Loading runs…" />
        ) : error ? (
          <ErrorState title="Could not load runs" message={parseApiError(error).message} onRetry={onRetry} />
        ) : runs.length === 0 ? (
          <EmptyState
            icon={FlaskConical}
            title="No runs yet"
            description="Start a run against a prompt version, agent version, or retrieval config."
            testId="no-runs"
          />
        ) : (
          <DataTable<EvalRun>
            testId="eval-runs-table"
            rows={runs}
            rowKey={(r) => r.id}
            onRowClick={(r) => onSelect(r.id)}
            rowTestId={(r) => `eval-run-${r.id}`}
            columns={[
              {
                key: "id",
                header: "Run",
                render: (r) => (
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-[11px]">{r.id.slice(0, 8)}</span>
                    <Badge variant={runVariant(r.status)} className="text-[10px]">
                      {r.status}
                      {selectedId === r.id ? " · selected" : ""}
                    </Badge>
                  </span>
                ),
              },
              {
                key: "target",
                header: "Target",
                render: (r) => (
                  <span className="font-mono text-[11px]">
                    {r.target_type} · {r.target_id.slice(0, 8)}
                  </span>
                ),
              },
              {
                key: "aggregate",
                header: "Pass rate",
                render: (r) => (
                  <span className="text-zinc-500">
                    {r.aggregate?.pass_rate != null
                      ? `${(r.aggregate.pass_rate * 100).toFixed(1)}% (n=${r.aggregate.n})`
                      : "—"}
                  </span>
                ),
              },
            ]}
          />
        )}
      </CardContent>
    </Card>
  );
}

function RunResultCard({
  run,
  isPending,
  error,
  onRetry,
  results,
  resultsPending,
  resultsError,
  onResultsRetry,
  failures,
  failuresPending,
  failuresError,
  onFailuresRetry,
}: {
  run: EvalRun | null;
  isPending: boolean;
  error: unknown;
  onRetry: () => void;
  results: { items: CaseResult[]; aggregate: { pass_rate: number | null; avg_score: number | null; n: number } | null } | null;
  resultsPending: boolean;
  resultsError: unknown;
  onResultsRetry: () => void;
  failures: FailureAnalysis | null;
  failuresPending: boolean;
  failuresError: unknown;
  onFailuresRetry: () => void;
}) {
  const agg = run?.aggregate ?? results?.aggregate ?? null;
  return (
    <Card data-testid="eval-result-card">
      <CardHeader>
        <CardTitle className="text-sm">Result comparison</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {isPending ? (
          <LoadingState message="Loading run…" />
        ) : error ? (
          <ErrorState title="Could not load run" message={parseApiError(error).message} onRetry={onRetry} />
        ) : !run ? (
          <p className="text-xs text-zinc-500">Select a run above.</p>
        ) : (
          <div className="flex flex-wrap gap-2 text-xs" data-testid="eval-aggregate">
            <Badge variant={runVariant(run.status)} className="text-[10px]">
              {run.status}
              {!isEvalRunTerminal(run.status) ? " · live" : ""}
            </Badge>
            <Badge variant="secondary" className="text-[10px]">
              pass {agg?.pass_rate != null ? `${(agg.pass_rate * 100).toFixed(1)}%` : "—"}
            </Badge>
            <Badge variant="secondary" className="text-[10px]">
              avg {agg?.avg_score != null ? agg.avg_score.toFixed(3) : "—"}
            </Badge>
            <Badge variant="secondary" className="text-[10px]">
              n={agg?.n ?? 0}
            </Badge>
          </div>
        )}

        <div data-testid="eval-results">
          <h4 className="mb-2 text-xs font-semibold text-zinc-700 dark:text-zinc-300">
            Per-item results{" "}
            {results && results.items.length > 0 && (
              <span className="font-normal text-zinc-500">({results.items.length} cases)</span>
            )}
          </h4>
          {resultsPending ? (
            <LoadingState message="Loading results…" />
          ) : resultsError ? (
            <ErrorState
              title="Could not load results"
              message={parseApiError(resultsError).message}
              onRetry={onResultsRetry}
            />
          ) : !results || results.items.length === 0 ? (
            <p className="text-xs text-zinc-500">No per-item results yet — runs score asynchronously.</p>
          ) : (
            <DataTable<CaseResult & { key: string }>
              testId="eval-results-table"
              rows={results.items.map((c, i) => ({ ...c, key: c.item_id ?? `case-${i}` }))}
              rowKey={(r) => r.key}
              rowTestId={(r) => `eval-case-${r.key.slice(0, 8)}`}
              columns={[
                {
                  key: "item",
                  header: "Item",
                  render: (r) => (
                    <span className="font-mono text-[11px]">{r.item_id ? r.item_id.slice(0, 8) : "—"}</span>
                  ),
                },
                {
                  key: "verdict",
                  header: "Verdict",
                  render: (r) => (
                    <Badge variant={r.passed ? "success" : "destructive"} className="text-[10px]">
                      {r.passed ? "pass" : "fail"}
                    </Badge>
                  ),
                },
                {
                  key: "score",
                  header: "Score",
                  render: (r) => <span className="text-zinc-500">{r.score.toFixed(3)}</span>,
                },
                {
                  key: "error",
                  header: "Error",
                  render: (r) => (
                    <span className="text-zinc-500">{r.error_code ?? "—"}</span>
                  ),
                },
                {
                  key: "trace",
                  header: "Trace ref",
                  render: (r) => (
                    <span className="font-mono text-[11px] text-zinc-500">
                      {r.trace_id ? r.trace_id.slice(0, 8) : "—"}
                    </span>
                  ),
                },
              ]}
            />
          )}
        </div>

        <div data-testid="eval-failures">
          <h4 className="mb-2 text-xs font-semibold text-zinc-700 dark:text-zinc-300">Failure analysis</h4>
          {failuresPending ? (
            <LoadingState message="Loading failure analysis…" />
          ) : failuresError ? (
            <ErrorState
              title="Could not load failure analysis"
              message={parseApiError(failuresError).message}
              onRetry={onFailuresRetry}
            />
          ) : !failures || failures.total === 0 ? (
            <p className="text-xs text-zinc-500">No failures recorded for this run.</p>
          ) : (
            <div className="flex flex-col gap-2">
              <div className="flex flex-wrap gap-1.5" data-testid="eval-failure-codes">
                {Object.entries(failures.by_code).map(([code, count]) => (
                  <Badge key={code} variant="destructive" className="text-[10px]">
                    {code}: {count}
                  </Badge>
                ))}
              </div>
              {Object.entries(failures.examples).slice(0, 5).map(([code, examples]) => (
                <div key={code} className="text-xs">
                  <span className="font-mono text-[11px] text-zinc-500">{code}</span>
                  <ul className="mt-1 flex flex-col gap-1">
                    {examples.slice(0, 3).map((ex, i) => (
                      <li
                        key={`${code}-${i}`}
                        data-testid={`eval-failure-example-${code}-${i}`}
                        className="truncate rounded-md border border-red-200 px-3 py-1.5 text-xs dark:border-red-900"
                        title={ex ?? ""}
                      >
                        {ex ?? "—"}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

function CompareRunsDialog({
  runIds,
  initialBase,
  orgId,
  onClose,
}: {
  runIds: string[];
  initialBase: string | null;
  orgId: string | null;
  onClose: () => void;
}) {
  const [baseId, setBaseId] = useState(initialBase ?? runIds[0] ?? "");
  const [candidateId, setCandidateId] = useState(
    runIds.find((id) => id !== (initialBase ?? runIds[0])) ?? "",
  );
  const compare = useEvalCompare(baseId || null, candidateId || null, orgId);
  const data: RunComparison | undefined = compare.data;

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="eval-compare-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          Compare runs
        </DialogTitle>
        <DialogDescription>Base vs candidate: pass-rate and score deltas plus per-item flips.</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <div className="flex gap-2">
            <label className="flex flex-1 flex-col gap-1 text-sm">
              <span className="font-medium">Base</span>
              <Select
                value={baseId}
                onChange={(e) => setBaseId(e.target.value)}
                aria-label="Base run"
                data-testid="eval-compare-base"
              >
                {runIds.map((id) => (
                  <option key={id} value={id}>
                    {id.slice(0, 8)}
                  </option>
                ))}
              </Select>
            </label>
            <label className="flex flex-1 flex-col gap-1 text-sm">
              <span className="font-medium">Candidate</span>
              <Select
                value={candidateId}
                onChange={(e) => setCandidateId(e.target.value)}
                aria-label="Candidate run"
                data-testid="eval-compare-candidate"
              >
                {runIds.map((id) => (
                  <option key={id} value={id}>
                    {id.slice(0, 8)}
                  </option>
                ))}
              </Select>
            </label>
          </div>
          <div data-testid="eval-compare-result">
            {baseId === candidateId ? (
              <p className="text-xs text-zinc-500">Pick two different runs to compare.</p>
            ) : compare.isPending ? (
              <LoadingState message="Comparing…" />
            ) : compare.error ? (
              <ErrorState
                title="Comparison failed"
                message={parseApiError(compare.error).message}
                onRetry={() => void compare.refetch()}
              />
            ) : data ? (
              <div className="flex flex-col gap-2 text-xs">
                <div className="flex flex-wrap gap-1.5">
                  <Badge variant={data.delta_pass_rate >= 0 ? "success" : "destructive"} className="text-[10px]">
                    Δ pass {(data.delta_pass_rate * 100).toFixed(1)}pp
                  </Badge>
                  <Badge variant={data.delta_avg_score >= 0 ? "success" : "destructive"} className="text-[10px]">
                    Δ avg {data.delta_avg_score.toFixed(3)}
                  </Badge>
                  <Badge variant="secondary" className="text-[10px]">
                    {data.verdict || "no verdict"}
                  </Badge>
                  {data.n_flips != null && (
                    <Badge variant="secondary" className="text-[10px]">
                      {data.n_flips} flips
                    </Badge>
                  )}
                </div>
                {data.flips && data.flips.length > 0 && (
                  <p className="text-zinc-500" data-testid="eval-compare-flips">
                    {Math.min(data.flips.length, 5)} of {data.flips.length} flips shown — see run results for detail.
                  </p>
                )}
              </div>
            ) : null}
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function AddItemDialog({
  datasetId,
  orgId,
  onClose,
}: {
  datasetId: string;
  orgId: string | null;
  onClose: () => void;
}) {
  const mut = useEvalMutations(orgId);
  const [inputRef, setInputRef] = useState("");
  const [expected, setExpected] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!inputRef.trim() || busy) return;
    const parsed = parseExpected(expected);
    if (parsed.error || !parsed.expected) {
      setError(parsed.error ?? "Expected is required.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await mut.addItem.mutateAsync({ datasetId, body: { input_ref: inputRef.trim(), expected: parsed.expected } });
      toast.success("Item added.");
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="eval-item-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          Add item
        </DialogTitle>
        <DialogDescription>One input reference plus its expected output (a JSON object).</DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Input ref</span>
            <Input
              value={inputRef}
              onChange={(e) => setInputRef(e.target.value)}
              placeholder="prompt-log id, span ref, or inline prompt"
              data-testid="eval-input-ref"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Expected (JSON object)</span>
            <Textarea
              value={expected}
              onChange={(e) => setExpected(e.target.value)}
              placeholder='{"answer": "42"}'
              data-testid="eval-expected"
              className="font-mono text-[11px]"
            />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="eval-item-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!inputRef.trim() || busy} data-testid="eval-item-submit">
              {busy ? "Adding…" : "Add"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function BulkAddDialog({
  datasetId,
  orgId,
  onClose,
}: {
  datasetId: string;
  orgId: string | null;
  onClose: () => void;
}) {
  const mut = useEvalMutations(orgId);
  const [raw, setRaw] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (busy) return;
    const { items, error: parseError } = parseBulkItems(raw);
    if (parseError) {
      setError(parseError);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const created = await mut.addItemsBulk.mutateAsync({ datasetId, items });
      toast.success(`${created.length} items added.`);
      onClose();
    } catch (e) {
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="eval-bulk-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          Bulk add items
        </DialogTitle>
        <DialogDescription>
          A JSON array of {"{input_ref, expected}"} objects (each expected an object) — up to 500 per batch.
        </DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Items JSON</span>
            <Textarea
              value={raw}
              onChange={(e) => setRaw(e.target.value)}
              placeholder='[{"input_ref": "…", "expected": {"answer": "…"}}]'
              data-testid="eval-bulk-json"
              className="font-mono text-[11px]"
            />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="eval-bulk-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={busy} data-testid="eval-bulk-submit">
              {busy ? "Adding…" : "Add items"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function StartRunDialog({
  datasetId,
  orgId,
  onClose,
}: {
  datasetId: string;
  orgId: string | null;
  onClose: () => void;
}) {
  const mut = useEvalMutations(orgId);
  const [targetType, setTargetType] = useState<string>(EVAL_TARGET_TYPES[0]);
  const [targetId, setTargetId] = useState("");
  const [modelId, setModelId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!targetId.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await mut.startRun.mutateAsync({
        datasetId,
        body: {
          target_type: targetType,
          target_id: targetId.trim(),
          model_id: modelId.trim() || null,
        },
      });
      toast.success("Run queued.");
      onClose();
    } catch (e) {
      toastApiError(e, { title: "Start failed" });
      setError(parseApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent data-testid="eval-run-dialog" className="max-w-md p-4">
        <DialogTitle className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
          Start run
        </DialogTitle>
        <DialogDescription>
          Runs execute asynchronously — the run polls until it succeeds or fails.
        </DialogDescription>
        <div className="mt-3 flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Target type</span>
            <Select
              value={targetType}
              onChange={(e) => setTargetType(e.target.value)}
              aria-label="Target type"
              data-testid="eval-target-type"
            >
              {EVAL_TARGET_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </Select>
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Target ID</span>
            <Input
              value={targetId}
              onChange={(e) => setTargetId(e.target.value)}
              placeholder="Prompt/agent version or retrieval config ID"
              data-testid="eval-target-id"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">Model ID (optional)</span>
            <Input
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
              placeholder="Override model for this run"
              data-testid="eval-model-id"
            />
          </label>
          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" data-testid="eval-run-error">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" onClick={() => void submit()} disabled={!targetId.trim() || busy} data-testid="eval-run-submit">
              {busy ? "Queuing…" : "Queue run"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
