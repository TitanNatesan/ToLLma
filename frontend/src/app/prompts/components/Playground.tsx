"use client";

import { useMemo, useState } from "react";
import { FlaskConical } from "lucide-react";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Input, Select } from "@/components/ui";
import { toast } from "@/lib/notify";
import { parseApiError } from "@/lib/errors";
import { diffLines } from "@/lib/diff";
import { usePromptMutations } from "@/hooks/usePrompts";
import {
  extractVariables,
  type PromptCompareResult,
  type PromptRenderResult,
  type PromptTestResult,
  type PromptVersion,
} from "@/services/prompts";
import { cn } from "@/lib/utils";

/** Render/test/compare playground. Never touches provider credentials:
 *  only template variables + an optional model id cross the wire. */
export function Playground({
  templateId,
  versions,
}: {
  templateId: string;
  versions: PromptVersion[];
}) {
  const mut = usePromptMutations();
  const [renderVersion, setRenderVersion] = useState<string>("");
  const [aVersion, setAVersion] = useState<string>("");
  const [bVersion, setBVersion] = useState<string>("");
  const [modelId, setModelId] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [renderResult, setRenderResult] = useState<PromptRenderResult | null>(null);
  const [testResult, setTestResult] = useState<PromptTestResult | null>(null);
  const [compareResult, setCompareResult] = useState<PromptCompareResult | null>(null);

  const sorted = useMemo(() => [...versions].sort((x, y) => y.version_no - x.version_no), [versions]);
  // Variable inputs follow the render/test version pick; before one is made
  // they follow Compare A, so the fields always match a version on screen.
  const active = sorted.find((v) => String(v.version_no) === (renderVersion || aVersion)) ?? sorted[0];
  const placeholders = useMemo(
    () => extractVariables(active?.system_text, active?.user_template),
    [active],
  );
  const busy = mut.render.isPending || mut.test.isPending || mut.compare.isPending;

  function versionNo(value: string): number | undefined {
    const n = Number(value);
    return value !== "" && Number.isFinite(n) ? n : undefined;
  }

  async function runRender() {
    setRenderResult(null);
    try {
      const r = await mut.render.mutateAsync({
        id: templateId,
        version_no: versionNo(renderVersion),
        variables: values,
      });
      setRenderResult(r);
      if (r.missing.length > 0) {
        toast.error("Missing required variables", { description: r.missing.join(", ") });
      } else {
        toast.success("Rendered.");
      }
    } catch (e) {
      toast.error(parseApiError(e).message);
    }
  }

  async function runTest() {
    setTestResult(null);
    try {
      const r = await mut.test.mutateAsync({
        id: templateId,
        version_no: versionNo(renderVersion),
        variables: values,
        model_id: modelId.trim() || undefined,
      });
      setTestResult(r);
      toast.success("Test run finished.");
    } catch (e) {
      toast.error(parseApiError(e).message);
    }
  }

  async function runCompare() {
    setCompareResult(null);
    const a = versionNo(aVersion) ?? sorted[0]?.version_no;
    const b = versionNo(bVersion) ?? sorted[1]?.version_no ?? sorted[0]?.version_no;
    if (a == null || b == null) {
      toast.error("Need at least one version to compare.");
      return;
    }
    try {
      const r = await mut.compare.mutateAsync({
        id: templateId,
        a_version_no: a,
        b_version_no: b,
        variables: values,
        model_id: modelId.trim() || undefined,
      });
      setCompareResult(r);
      toast.success("Compare finished.");
    } catch (e) {
      toast.error(parseApiError(e).message);
    }
  }

  if (versions.length === 0) {
    return (
      <Card data-testid="playground-empty">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-sm">
            <FlaskConical className="size-4" /> Playground
          </CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-xs text-zinc-500">Create a first version above to render, test, or compare.</p>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card data-testid="playground">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-sm">
          <FlaskConical className="size-4" /> Playground
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="grid gap-3 md:grid-cols-3">
          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium">Render / test version</span>
            <Select
              value={renderVersion}
              onChange={(e) => setRenderVersion(e.target.value)}
              data-testid="playground-version"
              aria-label="Render version"
            >
              <option value="">Latest</option>
              {sorted.map((v) => (
                <option key={v.id} value={String(v.version_no)}>
                  v{v.version_no}
                </option>
              ))}
            </Select>
          </label>
          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium">Compare A</span>
            <Select value={aVersion} onChange={(e) => setAVersion(e.target.value)} data-testid="playground-a" aria-label="Compare version A">
              <option value="">Latest</option>
              {sorted.map((v) => (
                <option key={v.id} value={String(v.version_no)}>
                  v{v.version_no}
                </option>
              ))}
            </Select>
          </label>
          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium">Compare B</span>
            <Select value={bVersion} onChange={(e) => setBVersion(e.target.value)} data-testid="playground-b" aria-label="Compare version B">
              <option value="">Previous</option>
              {sorted.map((v) => (
                <option key={v.id} value={String(v.version_no)}>
                  v{v.version_no}
                </option>
              ))}
            </Select>
          </label>
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium">Model id (optional)</span>
            <Input
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
              placeholder="e.g. mock-gpt — billed to key policy"
              data-testid="playground-model"
            />
          </label>
        </div>

        <div className="flex flex-col gap-2">
          <span className="text-xs font-medium">Variables</span>
          {placeholders.length === 0 ? (
            <p className="text-xs text-zinc-500" data-testid="playground-no-vars">
              No {"{{placeholders}}"} in the selected version — nothing to fill in.
            </p>
          ) : (
            <div className="grid gap-2 md:grid-cols-2">
              {placeholders.map((name) => (
                <label key={name} className="flex flex-col gap-1 text-xs">
                  <span className="font-mono text-zinc-500">{name}</span>
                  <Input
                    value={values[name] ?? ""}
                    onChange={(e) => setValues((prev) => ({ ...prev, [name]: e.target.value }))}
                    data-testid={`playground-var-${name}`}
                  />
                </label>
              ))}
            </div>
          )}
        </div>

        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => void runRender()} disabled={busy} data-testid="playground-render">
            {mut.render.isPending ? "Rendering…" : "Render"}
          </Button>
          <Button size="sm" variant="outline" onClick={() => void runTest()} disabled={busy} data-testid="playground-test">
            {mut.test.isPending ? "Testing…" : "Test run"}
          </Button>
          <Button size="sm" onClick={() => void runCompare()} disabled={busy || sorted.length < 1} data-testid="playground-compare">
            {mut.compare.isPending ? "Comparing…" : "Compare A/B"}
          </Button>
        </div>

        {mut.render.isError && (
          <p className="text-xs text-red-600 dark:text-red-400" data-testid="playground-render-error">
            {parseApiError(mut.render.error).message}
          </p>
        )}
        {mut.test.isError && (
          <p className="text-xs text-red-600 dark:text-red-400" data-testid="playground-test-error">
            {parseApiError(mut.test.error).message}
          </p>
        )}
        {mut.compare.isError && (
          <p className="text-xs text-red-600 dark:text-red-400" data-testid="playground-compare-error">
            {parseApiError(mut.compare.error).message}
          </p>
        )}

        {renderResult && (
          <div className="flex flex-col gap-2 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800" data-testid="playground-render-result">
            <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400">Rendered</span>
            {renderResult.system_text && (
              <pre className="whitespace-pre-wrap rounded bg-zinc-50 p-2 font-mono text-xs dark:bg-zinc-900">
                {renderResult.system_text}
              </pre>
            )}
            <pre className="whitespace-pre-wrap rounded bg-zinc-50 p-2 font-mono text-xs dark:bg-zinc-900">
              {renderResult.user_text}
            </pre>
            {renderResult.missing.length > 0 && (
              <p className="text-xs text-amber-600 dark:text-amber-400">
                Missing: {renderResult.missing.join(", ")}
              </p>
            )}
          </div>
        )}

        {testResult && (
          <TestOutput label="Test output" result={testResult} testId="playground-test-result" />
        )}

        {compareResult && (
          <div className="flex flex-col gap-2" data-testid="playground-compare-result">
            <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Compare A vs B
            </span>
            <div className="grid gap-3 md:grid-cols-2">
              <TestOutput label="A" result={compareResult.a} testId="playground-compare-a" />
              <TestOutput label="B" result={compareResult.b} testId="playground-compare-b" />
            </div>
            <OutputDiff a={compareResult.a.output} b={compareResult.b.output} />
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function TestOutput({
  label,
  result,
  testId,
}: {
  label: string;
  result: PromptTestResult;
  testId: string;
}) {
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800" data-testid={testId}>
      <span className="flex flex-wrap items-center gap-2 text-xs font-semibold uppercase tracking-wider text-zinc-400">
        {label}
        <Badge variant="secondary" className="text-[10px] normal-case">
          in {result.tokens.in} · out {result.tokens.out} · ${result.cost_usd.toFixed(4)}
        </Badge>
      </span>
      <pre className="whitespace-pre-wrap text-xs">{result.output}</pre>
    </div>
  );
}

function OutputDiff({ a, b }: { a: string; b: string }) {
  const lines = useMemo(() => diffLines(a, b), [a, b]);
  if (a === b) {
    return (
      <p className="text-xs text-zinc-500" data-testid="playground-diff-same">
        Outputs are identical.
      </p>
    );
  }
  return (
    <div className="overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800" data-testid="playground-diff">
      <pre className="min-w-[320px] p-2 font-mono text-[11px] leading-relaxed">
        {lines.map((l, i) => (
          <div
            key={i}
            className={cn(
              "whitespace-pre-wrap",
              l.type === "add" && "bg-tollma-50 text-tollma-900 dark:bg-tollma-950/40 dark:text-tollma-200",
              l.type === "remove" && "bg-red-50 text-red-900 dark:bg-red-950/40 dark:text-red-200",
              l.type === "same" && "text-zinc-500",
            )}
          >
            {l.text}
          </div>
        ))}
      </pre>
    </div>
  );
}

