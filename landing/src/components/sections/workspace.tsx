"use client";

// Workspace — the implemented app workspace around the gateway. One
// editorial band on parchment between WhatWeDo (cream) and Outcomes
// (sage): centered header, 3×2 hairline card grid (1 col mobile → 2 at
// sm → 3 at lg), inline line icons, serif H3s, summary, verify-safe tag
// row. Each card carries a distinct schematic mini-visual (aria-hidden,
// pure geometry, no words) drawn with the same hairline language as the
// rest of the page. Reveal-on-scroll only (shared useRevealOnScroll
// stagger); no continuous animation, no fake screenshots or metrics.
import { Container } from "@/components/ui/layout";
import { useRevealOnScroll } from "@/lib/animations";
import { DOCS_URL } from "@/lib/site";
import { WorkspaceVisual, type WorkspaceVisualKind } from "@/components/workspace/WorkspaceVisual";

function Icon({ children }: { children: React.ReactNode }) {
  return (
    <svg
      width="24"
      height="24"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

type Capability = {
  n: string;
  title: string;
  summary: string;
  tags: string[];
  icon: React.ReactNode;
  visual: WorkspaceVisualKind;
  accent: string;
};

const CAPABILITIES: Capability[] = [
  {
    n: "01",
    title: "Chat workspace",
    summary:
      "Streaming chat with a branching message tree: edit, regenerate, compare message versions, compact long threads, attach files, search history, share a read-only tree, and export Markdown, JSON, or PDF.",
    tags: ["Streaming", "Branching", "Shares & exports"],
    accent: "var(--color-mint)",
    visual: "chat",
    icon: (
      <Icon>
        <path d="M4 6.5A2.5 2.5 0 016.5 4h11A2.5 2.5 0 0120 6.5v7A2.5 2.5 0 0117.5 16H10l-4.5 3.5V16H6.5A2.5 2.5 0 014 13.5v-7z" />
        <path d="M8 9h8M8 12h5" />
      </Icon>
    ),
  },
  {
    n: "02",
    title: "Agents",
    summary:
      "Versioned agents run asynchronously on a durable worker with instructions, model settings, tools, knowledge retrieval, memory, and guardrails attached. Approvals pause risky tool calls until a human resumes them.",
    tags: ["Async 202", "Approvals", "Durable worker"],
    accent: "var(--color-peri)",
    visual: "agents",
    icon: (
      <Icon>
        <rect x="5" y="8" width="14" height="11" rx="2.5" />
        <path d="M12 4v4M9 13h.01M15 13h.01M9 16h6M2.5 12v3M21.5 12v3" />
      </Icon>
    ),
  },
  {
    n: "03",
    title: "Knowledge & RAG",
    summary:
      "Ingest PDFs, Office files, text, JSON, and images with native extraction or operator-enabled local PaddleOCR. Embed per model into Qdrant and retrieve grounded context inside agent runs.",
    tags: ["Native extraction", "OCR (opt-in)", "RAG"],
    accent: "var(--color-butter)",
    visual: "rag",
    icon: (
      <Icon>
        <path d="M4 5.5A2.5 2.5 0 016.5 3H19v16H6.5A2.5 2.5 0 004 21.5v-16z" />
        <path d="M4 18.5A2.5 2.5 0 016.5 16H19M8 7h7M8 10.5h5" />
      </Icon>
    ),
  },
  {
    n: "04",
    title: "Tools & MCP",
    summary:
      "Register HTTP and MCP tools with schema validation, encrypted credentials, egress checks, and invocation audit. Tools flagged for approval run only through the approval flow.",
    tags: ["HTTP & MCP", "Approvals", "Egress guard"],
    accent: "var(--color-warm)",
    visual: "tools",
    icon: (
      <Icon>
        <path d="M14.5 6.5a4 4 0 00-5.2 5.2L4 17v3h3l5.3-5.3a4 4 0 005.2-5.2l-2.6 2.6-2.4-2.4 2-3z" />
      </Icon>
    ),
  },
  {
    n: "05",
    title: "Prompts & evals",
    summary:
      "Manage versioned prompt templates, render and compare them, and run durable evals across nine target types — prompts, agents, models, retrieval config and quality, embeddings, OCR, guardrails, and tools.",
    tags: ["Prompt versions", "9 eval targets", "Durable worker"],
    accent: "var(--color-mint)",
    visual: "prompts",
    icon: (
      <Icon>
        <path d="M4 6h16M4 12h10M4 18h7" />
        <path d="M16 15l2 2 4-4" />
      </Icon>
    ),
  },
  {
    n: "06",
    title: "Memory & traces",
    summary:
      "Keep scoped memory facts with consent gates and expiry, recall them with vector search when indexed or lexical fallback otherwise, and inspect refs-only traces and request logs across workspace activity.",
    tags: ["Consent-scoped", "Vector + lexical", "Refs-only traces"],
    accent: "var(--color-peri)",
    visual: "memory",
    icon: (
      <Icon>
        <path d="M12 4a4 4 0 00-4 4v1a3.5 3.5 0 000 7v1a4 4 0 008 0v-1a3.5 3.5 0 000-7V8a4 4 0 00-4-4z" />
        <path d="M12 4v16M8 9h4M8 15h4M12 12h4" />
      </Icon>
    ),
  },
];

export default function Workspace() {
  const revealRef = useRevealOnScroll({ staggerMs: 80 });

  return (
    <section
      id="workspace"
      ref={revealRef}
      className="scroll-mt-20 border-y border-cream-line bg-secondary"
    >
      <Container width="wide" className="py-20 md:py-28">
        <div>
          <p
            data-reveal
            className="text-center text-xs font-semibold uppercase tracking-[0.14em] text-coal/70"
          >
            Workspace
          </p>
          <h2
            data-reveal
            className="mx-auto mt-4 max-w-2xl text-center font-serif text-4xl font-medium tracking-tight text-coal md:text-5xl"
          >
            More than a gateway
          </h2>
          <p
            data-reveal
            className="mx-auto mt-5 max-w-2xl text-center text-[1.05rem] leading-relaxed text-coal/70 text-pretty"
          >
            ToLLma ships the workspace around the gateway: chat, agents, knowledge,
            tools, prompts, evals, and memory on the same self-hosted stack.
          </p>
        </div>

        <div className="mt-14 grid grid-cols-1 gap-px border border-cream-line bg-cream-line sm:grid-cols-2 lg:grid-cols-3">
          {CAPABILITIES.map((c) => (
            <article
              key={c.title}
              data-reveal
              className="workspace-card group flex h-full flex-col bg-cream p-6 md:p-7"
              style={{ "--ws-accent": c.accent } as React.CSSProperties}
            >
              <div className="flex items-center justify-between gap-3">
                <span
                  aria-hidden="true"
                  className="workspace-icon grid size-10 shrink-0 place-items-center border border-cream-line bg-white text-coal"
                >
                  {c.icon}
                </span>
                <span
                  aria-hidden="true"
                  className="font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-coal/45"
                >
                  {c.n}
                </span>
              </div>
              <div className="workspace-visual mt-5" aria-hidden="true">
                <WorkspaceVisual kind={c.visual} />
              </div>
              <h3 className="mt-5 font-serif text-2xl font-medium text-coal">
                {c.title}
              </h3>
              <p className="mt-3 text-[0.95rem] leading-relaxed text-coal/75">
                {c.summary}
              </p>
              <ul
                aria-label={`${c.title} tags`}
                className="mt-6 flex flex-wrap gap-1.5 pt-1"
              >
                {c.tags.map((t) => (
                  <li
                    key={t}
                    className="rounded-full border border-cream-line bg-white/70 px-2.5 py-1 font-mono text-[0.68rem] font-medium uppercase tracking-[0.06em] text-coal/70"
                  >
                    {t}
                  </li>
                ))}
              </ul>
            </article>
          ))}
        </div>

        <div className="mt-10 flex justify-center">
          <a
            href={DOCS_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="workspace-link group inline-flex min-h-11 items-center gap-1.5 px-2 py-3 text-[0.95rem] font-medium text-coal underline decoration-coal/40 underline-offset-[6px] transition-colors hover:decoration-coal focus-visible:decoration-coal"
          >
            Read the docs
            <span aria-hidden="true" className="workspace-arrow">
              →
            </span>
          </a>
        </div>
      </Container>
      <style>{`
        .workspace-card {
          position: relative;
          transition:
            background-color 320ms var(--ease-ios),
            transform 320ms var(--ease-ios),
            box-shadow 320ms var(--ease-ios);
        }
        .workspace-card::after {
          content: "";
          position: absolute;
          inset-inline: 0;
          top: 0;
          height: 2px;
          background: var(--ws-accent);
          transform: scaleX(0);
          transform-origin: 0 50%;
          transition: transform 420ms var(--ease-ios);
        }
        .workspace-card:hover::after,
        .workspace-card:focus-within::after {
          transform: scaleX(1);
        }
        .workspace-icon {
          transition:
            background-color 260ms var(--ease-ios),
            border-color 260ms var(--ease-ios),
            color 260ms var(--ease-ios);
        }
        .workspace-card:hover .workspace-icon {
          border-color: color-mix(in srgb, var(--ws-accent) 60%, var(--color-cream-line));
          background: #fff;
        }
        .workspace-visual {
          position: relative;
          height: 132px;
          border: 1px solid var(--color-cream-line);
          border-radius: 6px;
          background-color: #f4f6ec;
          background-image: radial-gradient(
            color-mix(in srgb, var(--color-coal) 10%, transparent) 1px,
            transparent 1px
          );
          background-size: 12px 12px;
          overflow: hidden;
        }
        .workspace-visual .ws-hl {
          display: block;
          width: 100%;
          height: 100%;
        }
        .workspace-visual .ws-hl .hl-solid.hl-active .sil {
          stroke: var(--ws-accent);
        }
        .workspace-visual .ws-hl .hl-solid.hl-active .dot.hl-mint {
          fill: var(--ws-accent);
        }
        @media (prefers-reduced-motion: no-preference) {
          .workspace-card:hover {
            transform: translateY(-3px);
            box-shadow: 0 14px 30px -22px rgba(23, 25, 20, 0.45);
          }
        }
        @media (prefers-reduced-motion: reduce) {
          .workspace-card:hover { transform: none; box-shadow: none; }
        }
        .workspace-link:hover { color: var(--color-coal); }
        .workspace-arrow { display: inline-block; transition: transform 200ms var(--ease-ios); }
        @media (prefers-reduced-motion: no-preference) {
          .workspace-link:hover .workspace-arrow,
          .workspace-link:focus-visible .workspace-arrow { transform: translateX(3px); }
        }
        @media (prefers-reduced-motion: reduce) {
          .workspace-card,
          .workspace-card::after,
          .workspace-icon,
          .workspace-arrow,
          .workspace-visual .ws-accent {
            transition: none;
          }
          .workspace-visual .ws-dash,
          .workspace-visual .ws-dot--accent {
            animation: none;
          }
          .workspace-card:hover { transform: none; box-shadow: none; }
        }
      `}</style>
    </section>
  );
}
