import {
  DOCS_URL,
  EVALUATOR_COUNT,
  GUARDRAIL_CATEGORY_COUNT,
  PROVIDER_COUNT,
} from "@/lib/site";

export type GuideId =
  | "guide-routing"
  | "guide-governance"
  | "guide-observability";

export type GuideTheme = "butter" | "warm" | "neutral";

export type GuideIconKey = "route" | "check" | "diamond";

export type GuideIllustrationId = "routing" | "guardrail" | "audit";

export interface GuideMeta {
  /** Anchor id referenced by the footer guide links. */
  id: GuideId;
  /** Short category shown after "Guide •". */
  topic: string;
  title: string;
  summary: string;
  /** Hairline palette + header band background. */
  theme: GuideTheme;
  base: string;
  icon: GuideIconKey;
  illustration: GuideIllustrationId;
  /** Readout pill text when the pointer is not over a part. */
  readoutDefault: string;
  /** Pointer readout labels keyed by illustration part id. */
  parts: Readonly<Record<string, string>>;
  /** Concise illustration description for screen readers. */
  description: string;
  linkLabel: string;
  href: string;
}

export const GUIDES: readonly GuideMeta[] = [
  {
    id: "guide-routing",
    topic: "APIs",
    title: "One LLM edge, six provider types",
    summary: `OpenAI Chat Completions and Responses across all ${PROVIDER_COUNT} provider types, plus Anthropic Messages for Anthropic, Gemini, Vertex, and Bedrock.`,
    theme: "butter",
    base: "#f5e6a3",
    icon: "route",
    illustration: "routing",
    readoutDefault: "rest",
    parts: {
      request: "Request",
      gateway: "Gateway",
      openai: "OpenAI",
      anthropic: "Anthropic",
      gemini: "Google Gemini",
      vertex: "Vertex AI",
      bedrock: "AWS Bedrock",
      custom: "Custom / OpenAI-compatible",
    },
    description:
      "Isometric routing diagram: a request token on the left feeds a tall gateway hub, and dashed bus lines fan out to six provider docks: OpenAI, Anthropic, Google Gemini, Vertex AI, AWS Bedrock, and a custom OpenAI-compatible endpoint. Pointer hover names each part.",
    linkLabel: "Read more",
    href: DOCS_URL,
  },
  {
    id: "guide-governance",
    topic: "Governance",
    title: "Guardrails that check before spend",
    summary: `${GUARDRAIL_CATEGORY_COUNT} categories and ${EVALUATOR_COUNT} evaluator types across pre- and post-call hooks — monitor, warn, or block by global, provider, or key scope.`,
    theme: "warm",
    base: "#e8b1a2",
    icon: "check",
    illustration: "guardrail",
    readoutDefault: "rest",
    parts: {
      request: "Request",
      budget: "Budget hold",
      gate: "Pre-check gate",
      postcheck: "Post-check",
      allow: "Monitor / allow",
      warn: "Warn",
      block: "Block",
    },
    description:
      "Isometric guardrail diagram: a request token passes a clamped budget hold and a pre-check policy gate marked with ten category beads and five evaluator pins; a post-check checkpoint stands above three outcome trays for Monitor / allow with a mint dot, Warn with an amber marker, and Block with a coral barrier. Pointer hover names each part.",
    linkLabel: "Read more",
    href: DOCS_URL,
  },
  {
    id: "guide-observability",
    topic: "Observability",
    title: "From request to audit trail",
    summary:
      "A canonical usage ledger and budget holds record spend; request logs, refs-only traces, and opt-in encrypted prompt logs feed analytics and exports.",
    theme: "neutral",
    base: "#c9c9c2",
    icon: "diamond",
    illustration: "audit",
    readoutDefault: "rest",
    parts: {
      request: "Request",
      ledger: "Usage ledger",
      holds: "Budget holds",
      logs: "Request logs",
      analytics: "Analytics",
    },
    description:
      "Isometric audit trail diagram: a request token feeds a stacked usage ledger at center, linked by dashed provenance paths to a budget holds clip below left, a shelf of request log files above right, and an analytics chart plinth under a scanning lens below right. Pointer hover names each part.",
    linkLabel: "Read more",
    href: DOCS_URL,
  },
] as const;

export const GUIDE_BY_ID: Readonly<Record<GuideId, GuideMeta>> = {
  "guide-routing": GUIDES[0],
  "guide-governance": GUIDES[1],
  "guide-observability": GUIDES[2],
};
