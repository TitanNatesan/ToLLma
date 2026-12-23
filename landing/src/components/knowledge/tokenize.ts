import type { CodeLanguageId } from "./code-samples";

export type TokenKind =
  | "plain"
  | "comment"
  | "string"
  | "keyword"
  | "literal"
  | "number"
  | "function"
  | "property"
  | "flag"
  | "punctuation";

export interface CodeToken {
  kind: TokenKind;
  text: string;
}

type Classifier = "ident" | "string";

interface Rule {
  kind: TokenKind;
  source: string;
  classify?: Classifier;
}

interface LanguageSpec {
  lineComment?: "#" | "//";
  blockComment?: boolean;
  strings: readonly string[];
  keywords: readonly string[];
  literals?: readonly string[];
  commands?: readonly string[];
  attributes?: boolean;
  flags?: boolean;
  numbers?: boolean;
}

// Regex fragments (non-capturing only — each rule becomes one capture group).
const DQ = String.raw`"(?:\\.|[^"\\\n])*"`;
const SQ = String.raw`'(?:\\.|[^'\\\n])*'`;
const BT = '`(?:\\\\[\\s\\S]|[^`\\\\])*`';
const IDENT = String.raw`[A-Za-z_$][A-Za-z0-9_$]*`;
const NUMBER = String.raw`\b\d+(?:\.\d+)?\b`;
const PUNCT = String.raw`[{}()\[\],.;:+\-*/=<>!&|?\\]+`;
const HASH_COMMENT = String.raw`#[^\n]*`;
const SLASH_COMMENT = String.raw`\/\/[^\n]*`;
const BLOCK_COMMENT = String.raw`\/\*[\s\S]*?\*\/`;
const RUST_ATTRIBUTE = String.raw`#!?\[[^\]\n]*\]`;
const CLI_FLAG = String.raw`--?[A-Za-z][A-Za-z0-9-]*`;

const SPECS: Record<CodeLanguageId, LanguageSpec> = {
  curl: {
    lineComment: "#",
    strings: [DQ, SQ],
    keywords: ["GET", "POST", "PUT", "PATCH", "DELETE"],
    commands: ["curl"],
    flags: true,
    numbers: true,
  },
  python: {
    lineComment: "#",
    strings: [DQ, SQ],
    keywords: [
      "import", "from", "as", "def", "class", "return", "if", "else",
      "elif", "for", "while", "in", "is", "not", "and", "or", "with",
      "try", "except", "finally", "raise", "async", "await", "pass",
      "lambda", "yield", "break", "continue", "assert", "del", "global",
      "nonlocal",
    ],
    literals: ["True", "False", "None"],
    numbers: true,
  },
  javascript: {
    lineComment: "//",
    blockComment: true,
    strings: [DQ, SQ, BT],
    keywords: [
      "const", "let", "var", "async", "await", "function", "return", "if",
      "else", "for", "while", "new", "throw", "try", "catch", "finally",
      "of", "in", "typeof", "instanceof", "class", "import", "export",
      "default", "from", "as", "break", "continue", "switch", "case",
      "extends", "super", "this", "void", "delete", "yield",
    ],
    literals: ["true", "false", "null", "undefined", "NaN", "Infinity"],
    numbers: true,
  },
  rust: {
    lineComment: "//",
    strings: [DQ],
    keywords: [
      "use", "fn", "async", "await", "let", "mut", "pub", "mod", "struct",
      "enum", "impl", "trait", "dyn", "where", "for", "in", "if", "else",
      "match", "return", "loop", "while", "break", "continue", "move",
      "ref", "as", "const", "static", "type", "crate", "self", "Self",
      "super", "extern", "unsafe",
    ],
    literals: ["true", "false"],
    attributes: true,
    numbers: true,
  },
  go: {
    lineComment: "//",
    strings: [DQ, BT],
    keywords: [
      "package", "import", "func", "var", "const", "type", "struct",
      "interface", "map", "chan", "go", "defer", "select", "case",
      "default", "switch", "for", "range", "if", "else", "return", "break",
      "continue", "fallthrough", "goto", "string", "any",
    ],
    literals: ["true", "false", "nil", "iota"],
    numbers: true,
  },
};

function buildRules(spec: LanguageSpec): Rule[] {
  const rules: Rule[] = [];
  if (spec.blockComment) rules.push({ kind: "comment", source: BLOCK_COMMENT });
  if (spec.lineComment === "#") rules.push({ kind: "comment", source: HASH_COMMENT });
  if (spec.lineComment === "//") rules.push({ kind: "comment", source: SLASH_COMMENT });
  if (spec.attributes) rules.push({ kind: "keyword", source: RUST_ATTRIBUTE });
  for (const source of spec.strings) {
    rules.push({ kind: "string", source, classify: "string" });
  }
  if (spec.flags) rules.push({ kind: "flag", source: CLI_FLAG });
  if (spec.numbers) rules.push({ kind: "number", source: NUMBER });
  rules.push({ kind: "plain", source: IDENT, classify: "ident" });
  rules.push({ kind: "punctuation", source: PUNCT });
  return rules;
}

interface CompiledLanguage {
  spec: LanguageSpec;
  rules: readonly Rule[];
  regexSource: string;
}

const COMPILED = (Object.keys(SPECS) as CodeLanguageId[]).reduce(
  (acc, id) => {
    const spec = SPECS[id];
    const rules = buildRules(spec);
    acc[id] = {
      spec,
      rules,
      regexSource: rules.map((rule) => `(${rule.source})`).join("|"),
    };
    return acc;
  },
  {} as Record<CodeLanguageId, CompiledLanguage>
);

function skipSpace(source: string, index: number): number {
  let i = index;
  while (i < source.length && (source[i] === " " || source[i] === "\t")) i += 1;
  return i;
}

function isAfterDot(source: string, start: number): boolean {
  return source[skipSpaceBack(source, start - 1)] === ".";
}

function skipSpaceBack(source: string, index: number): number {
  let i = index;
  while (i >= 0 && (source[i] === " " || source[i] === "\t")) i -= 1;
  return i;
}

function classifyIdentifier(
  word: string,
  source: string,
  start: number,
  end: number,
  spec: LanguageSpec
): TokenKind {
  if (spec.commands?.includes(word)) return "function";
  if (spec.keywords.includes(word)) return "keyword";
  if (spec.literals?.includes(word)) return "literal";
  const nextIndex = skipSpace(source, end);
  const next = source[nextIndex];
  if (next === "(") return "function";
  if (next === "!") {
    // Rust-style macro invocation: json!(...), println!(...)
    const after = source[skipSpace(source, nextIndex + 1)];
    if (after === "(" || after === "[" || after === "{") return "function";
  }
  if (next === ":" && source[nextIndex + 1] !== ":") return "property";
  if (isAfterDot(source, start)) return "property";
  return "plain";
}

/**
 * Deterministic, lossless syntax tokenizer for the small showcase snippets.
 * Tokens always concatenate back to the source; unknown characters fall
 * through as plain text.
 */
export function tokenize(source: string, language: CodeLanguageId): CodeToken[] {
  const compiled = COMPILED[language];
  const regex = new RegExp(compiled.regexSource, "g");
  const tokens: CodeToken[] = [];
  const push = (kind: TokenKind, text: string) => {
    if (!text) return;
    const last = tokens[tokens.length - 1];
    if (last && last.kind === kind) last.text += text;
    else tokens.push({ kind, text });
  };

  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(source)) !== null) {
    const text = match[0];
    if (!text) {
      regex.lastIndex += 1;
      continue;
    }
    const start = match.index;
    if (start > cursor) push("plain", source.slice(cursor, start));

    let rule: Rule | undefined;
    for (let i = 0; i < compiled.rules.length; i += 1) {
      if (match[i + 1] !== undefined) {
        rule = compiled.rules[i];
        break;
      }
    }

    let kind: TokenKind = rule?.kind ?? "plain";
    if (rule?.classify === "ident") {
      kind = classifyIdentifier(text, source, start, start + text.length, compiled.spec);
    } else if (rule?.classify === "string") {
      const nextIndex = skipSpace(source, start + text.length);
      if (source[nextIndex] === ":" && source[nextIndex + 1] !== ":") {
        kind = "property";
      }
    }
    push(kind, text);
    cursor = start + text.length;
  }
  if (cursor < source.length) push("plain", source.slice(cursor));
  return tokens;
}
