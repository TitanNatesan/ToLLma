"use client";

// Infinite auto-scroll capability strip — runs on its own slow clock,
// independent of page scroll. Runs only while in view (data-playing
// from useInViewToggle) and pauses on hover (globals.css); each
// name brightens on hover. Capability nouns only (no verbs of superiority,
// no customer claims): every item names a shipped surface — gateway shapes
// (public_gateway/router.py), governance (keys/budgets/guardrails), and
// observability + agents (analytics/evals/agents/MCP). Reduced-motion:
// static list.
import { Container } from "@/components/ui/layout";
import { useInViewToggle } from "@/lib/animations";

const NAMES = [
  "Chat Completions",
  "Responses",
  "Messages",
  "Images",
  "Video",
  "Keys",
  "Budgets",
  "Guardrails",
  "Analytics",
  "Evals",
  "Agents",
  "MCP",
];

export default function Marquee() {
  const [ref, playing] = useInViewToggle<HTMLElement>(0);
  const row = (hidden: boolean) => (
    <div className="flex w-max shrink-0 items-center" aria-hidden={hidden || undefined}>
      {NAMES.map((n) => (
        <span key={`${hidden ? "b-" : "a-"}${n}`} className="flex items-center">
          <span className="marquee-item whitespace-nowrap px-10 font-serif text-[1.6rem] font-medium text-coal/35">
            {n}
          </span>
          <span className="size-1.5 rounded-full bg-coal/20" aria-hidden="true" />
        </span>
      ))}
    </div>
  );

  return (
    <section
      ref={ref}
      data-playing={playing}
      aria-label="Capability ticker"
      className="marquee marquee-slow overflow-hidden border-b border-cream-line bg-cream"
    >
      <Container width="wide" className="flex items-center gap-8 py-5">
        <p className="w-40 shrink-0 text-xs font-semibold uppercase leading-snug tracking-[0.14em] text-coal/50">
          Works with your providers
        </p>
        <div className="relative min-w-0 flex-1 overflow-hidden">
          <div className="marquee-track flex w-max">
            {row(false)}
            {row(true)}
          </div>
        </div>
      </Container>
      <style>{`
        .marquee-slow .marquee-track { animation-duration: 60s; }
        .marquee-item { transition: color 250ms ease; }
        .marquee-item:hover { color: var(--color-coal); }
        @media (prefers-reduced-motion: reduce) {
          .marquee-slow .marquee-track { animation: none; }
        }
      `}</style>
    </section>
  );
}
