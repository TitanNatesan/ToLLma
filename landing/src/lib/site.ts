// ============================================================
// Single source of truth for outbound links, brand, and VERIFIED
// product facts. Section agents MUST read claims from here and must
// not invent capabilities, counts, benchmarks, or customer logos.
// ============================================================

// --- Outbound links (canonical repository, verified 200) ---
// Docs, quick start, roadmap, security, and legal docs are pinned to the
// active `rust-dev` branch until default `main` is updated/merged.
export const GITHUB_URL = "https://github.com/TitanNatesan/ToLLms";
export const DOCS_URL = "https://github.com/TitanNatesan/ToLLms/tree/rust-dev/docs";
export const ROADMAP_URL =
  "https://github.com/TitanNatesan/ToLLms/blob/rust-dev/docs/reference/roadmap.md";
export const ISSUES_URL = "https://github.com/TitanNatesan/ToLLms/issues";
export const LICENSE_URL = "https://github.com/TitanNatesan/ToLLms/blob/main/LICENSE";
export const GET_STARTED_URL =
  "https://github.com/TitanNatesan/ToLLms/blob/rust-dev/README.md#prerequisites-and-quick-start";
export const SECURITY_URL = "https://github.com/TitanNatesan/ToLLms/blob/rust-dev/docs/SECURITY.md";
// Legal docs currently live on the rust-dev branch.
export const PRIVACY_URL =
  "https://github.com/TitanNatesan/ToLLms/blob/rust-dev/docs/legal/02-privacy-notice.md";
export const TERMS_URL =
  "https://github.com/TitanNatesan/ToLLms/blob/rust-dev/docs/legal/01-terms-of-service.md";
export const LEGAL_URL = "https://github.com/TitanNatesan/ToLLms/tree/rust-dev/docs/legal";

export const BRAND = {
  positioning: "The Open Source AI Gateway for Models and Agents",
  headline: "One Gateway for All Your AI Models & Agents",
  license: "Apache 2.0",
} as const;

// --- VERIFIED product facts (source-verified implementation audit) ---

/** Six provider types implemented behind one provider execution layer. */
export const PROVIDERS = [
  {
    id: "openai",
    name: "OpenAI",
    api: "Chat Completions + Responses",
    endpoints: ["/v1/chat/completions", "/v1/responses"],
    tools: true,
    streaming: true,
    note: "Chat Completions + Responses; tools, streaming, vision, and images via the platform media API.",
  },
  {
    id: "anthropic",
    name: "Anthropic",
    api: "Messages",
    endpoints: ["/v1/messages", "/v1/chat/completions", "/v1/responses"],
    tools: true,
    streaming: true,
    note: "Messages: tool_use / tool_result, extended thinking, streaming, and vision.",
  },
  {
    id: "gemini",
    name: "Google Gemini",
    api: "generateContent",
    endpoints: ["/v1/chat/completions", "/v1/responses", "/v1/messages"],
    tools: true,
    streaming: true,
    note: "generateContent: tools, streaming, vision, audio, and video input.",
  },
  {
    id: "vertex",
    name: "Vertex AI",
    api: "generateContent",
    endpoints: ["/v1/chat/completions", "/v1/responses", "/v1/messages"],
    tools: true,
    streaming: true,
    note: "generateContent with service-account auth; tools and streaming. API-supported; setup wizard card not currently exposed.",
  },
  {
    id: "bedrock",
    name: "AWS Bedrock",
    api: "Converse",
    endpoints: ["/v1/chat/completions", "/v1/responses", "/v1/messages"],
    tools: true,
    streaming: true,
    note: "Converse: tools, streaming, vision, and video input.",
  },
  {
    id: "custom",
    name: "Custom / OpenAI-compatible",
    api: "Chat Completions",
    endpoints: ["/v1/chat/completions", "/v1/responses"],
    tools: true,
    streaming: true,
    note: "Any OpenAI-compatible base URL with optional key, tools, streaming, and egress validation.",
  },
] as const;

/** Guardrail protection categories (models/guardrail.py Category). */
export const GUARDRAIL_CATEGORIES = [
  "harmful_content",
  "prompt_injection",
  "secret_leakage",
  "pii",
  "unsafe_output",
  "data_disclosure",
  "untrusted_instruction",
  "invalid_structure",
  "domain_violation",
  "tool_action",
] as const;

/** Guardrail evaluator types (models/guardrail.py EvaluatorType). */
export const EVALUATORS = ["deterministic", "laya", "openai_moderation", "jev", "llm"] as const;

/** Policy assignment scope (monitor/warn/block is the enforcement mode). */
export const POLICY_SCOPE = ["global", "provider", "key"] as const;

// Derived counts so sections never hard-code product numbers.
export const PROVIDER_COUNT = PROVIDERS.length;
export const RUNTIME_ENDPOINT_COUNT = 10;
export const GUARDRAIL_CATEGORY_COUNT = GUARDRAIL_CATEGORIES.length;
export const EVALUATOR_COUNT = EVALUATORS.length;
