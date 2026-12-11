import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

/**
 * FE-09: chat-route bundle guard. BenchmarksDrawer must stay deep-imported
 * (ChatHeader -> ./chat/BenchmarksDrawer, never via a barrel) and the
 * production chart lib (`recharts`) must not enter the chat-route import
 * closure — the drawer renders hand-rolled SVG charts
 * (@/components/charts/*) instead.
 *
 * Static import-chain test (node fs, no DOM): parse `from "..."` +
 * dynamic `import("...")` specifiers starting at the chat route entry,
 * resolve `@/` + relative specifiers, and collect bare package names.
 * Type-only imports are excluded (erased at build, cannot bloat the bundle).
 * Anti-vacuity: the closure must contain the known chat modules; a broken
 * resolver fails the suite instead of passing silently.
 */
const SRC = resolve(__dirname, "..", "..", "..");
const ENTRY = join(SRC, "app", "page.tsx");

function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|[^:"'])\/\/.*$/gm, "$1");
}

function specifiersOf(file: string): { value: string[]; typeOnly: string[] } {
  const text = stripComments(readFileSync(file, "utf8"));
  const lines = text.split("\n");
  const value: string[] = [];
  const typeOnly: string[] = [];
  let inTypeImport = false;
  const push = (spec: string) => (inTypeImport ? typeOnly : value).push(spec);
  const fromRe = /\bfrom\s*['"]([^'"]+)['"]/g;
  const dynRe = /\bimport\s*\(\s*['"]([^'"]+)['"]\s*\)/g;
  for (const line of lines) {
    if (/^\s*import\s+type\b/.test(line)) inTypeImport = true;
    let m: RegExpExecArray | null;
    fromRe.lastIndex = 0;
    while ((m = fromRe.exec(line)) !== null) push(m[1]);
    dynRe.lastIndex = 0;
    while ((m = dynRe.exec(line)) !== null) push(m[1]);
    if (inTypeImport && /from\s*['"]/.test(line)) inTypeImport = false;
  }
  return { value, typeOnly };
}

function resolveLocal(importer: string, spec: string): string | null {
  let base: string;
  if (spec.startsWith("@/")) base = join(SRC, spec.slice(2));
  else if (spec.startsWith("./") || spec.startsWith("../")) base = join(dirname(importer), spec);
  else return null;
  const isFile = (c: string) => existsSync(c) && statSync(c).isFile();
  const candidates = [`${base}.tsx`, `${base}.ts`, join(base, "index.tsx"), join(base, "index.ts")];
  return candidates.find(isFile) ?? null;
}

function closurePackages(entry: string): { packages: Set<string>; files: Set<string> } {
  const packages = new Set<string>();
  const files = new Set<string>();
  const queue = [entry];
  while (queue.length > 0) {
    const file = queue.pop()!;
    if (files.has(file)) continue;
    files.add(file);
    const { value, typeOnly } = specifiersOf(file);
    for (const spec of value) {
      const local = resolveLocal(file, spec);
      if (local) queue.push(local);
      else if (!spec.startsWith(".") && !spec.startsWith("@/")) packages.add(spec);
    }
    for (const spec of typeOnly) {
      const local = resolveLocal(file, spec);
      if (local) queue.push(local);
      // Type-only bare imports are erased at build: never bundle-relevant.
    }
  }
  return { packages, files };
}

const chatHeader = readFileSync(join(SRC, "app", "components", "ChatHeader.tsx"), "utf8");
const drawer = readFileSync(join(SRC, "app", "components", "chat", "BenchmarksDrawer.tsx"), "utf8");

describe("chat-route bundle guard (FE-09)", () => {
  it("deep-imports BenchmarksDrawer, never via a barrel", () => {
    expect(chatHeader).toContain('"./chat/BenchmarksDrawer"');
    expect(chatHeader).not.toContain('from "@/app/components/chat"');
  });

  it("BenchmarksDrawer renders hand-rolled charts, not a chart barrel", () => {
    expect(drawer).toContain('"@/components/charts/BarChart"');
    expect(drawer).not.toMatch(/from ["']@\/components\/charts["']/);
  });

  it("keeps recharts out of the chat-route import closure", () => {
    const { packages, files } = closurePackages(ENTRY);
    // Anti-vacuity: the resolver must have walked the real chat tree.
    const names = [...files].map((f) => f.replace(SRC, ""));
    for (const expected of [
      "app/components/ChatWorkspace.tsx",
      "app/components/ChatHeader.tsx",
      "app/components/chat/BenchmarksDrawer.tsx",
      "components/charts/BarChart.tsx",
    ]) {
      expect(names.some((n) => n.endsWith(expected)), expected).toBe(true);
    }
    expect([...packages]).not.toContain("recharts");
  });

  it("has no recharts specifier in the drawer or the charts it uses", () => {
    expect(drawer).not.toContain("recharts");
    const barChart = readFileSync(join(SRC, "components", "charts", "BarChart.tsx"), "utf8");
    expect(barChart).not.toContain("recharts");
  });
});
