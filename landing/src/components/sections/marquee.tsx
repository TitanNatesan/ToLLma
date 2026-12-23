"use client";

// Capability strip. Motion-allowed users get the infinite auto-scroll —
// runs only while in view (data-playing from useInViewToggle), pauses on
// hover (globals.css) or via the visible pause/play control (data-paused),
// and each name brightens on hover. Reduced-motion users get an all-visible
// wrapped static list (same 18 verified capabilities), selected purely by
// CSS at first paint with the dynamic track/control display:none so no
// duplicate items are exposed or clipped.
import { useState } from "react";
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
  "Agents",
  "Knowledge",
  "RAG",
  "Tools",
  "MCP",
  "Evals",
  "Prompts",
  "Memory",
  "Traces",
  "Analytics",
];

export default function Marquee() {
  const [ref, playing] = useInViewToggle<HTMLElement>(0);
  const [paused, setPaused] = useState(false);
  const row = (hidden: boolean) => (
    <div className="flex w-max shrink-0 items-center" aria-hidden={hidden || undefined}>
      {NAMES.map((n) => (
        <span key={`${hidden ? "b-" : "a-"}${n}`} className="flex items-center">
          <span className="marquee-item whitespace-nowrap px-10 font-serif text-[1.6rem] font-medium text-coal/65">
            {n}
          </span>
          <span className="size-1.5 rounded-full bg-coal/25" aria-hidden="true" />
        </span>
      ))}
    </div>
  );

  return (
    <section
      ref={ref}
      data-playing={playing}
      data-paused={paused ? "true" : "false"}
      aria-label="Capability ticker"
      className="marquee marquee-slow overflow-hidden border-b border-cream-line bg-cream"
    >
      <Container
        width="wide"
        className="marquee-dynamic flex flex-col gap-2 py-4 sm:flex-row sm:items-center sm:gap-8 sm:py-5"
      >
        <div className="flex items-center justify-between gap-3 sm:contents">
          <p className="text-xs font-semibold uppercase leading-snug tracking-[0.14em] text-coal/70 sm:w-40 sm:shrink-0">
            Built into the stack
          </p>
          <button
            type="button"
            aria-label={paused ? "Play capability ticker" : "Pause capability ticker"}
            onClick={() => setPaused((p) => !p)}
            className="marquee-control inline-flex min-h-11 shrink-0 items-center justify-center gap-1.5 rounded-full border border-cream-line bg-cream px-3 text-[0.7rem] font-semibold uppercase tracking-[0.1em] text-coal/75 transition-colors hover:bg-coal/5 sm:order-3"
          >
            <svg
              width="10"
              height="10"
              viewBox="0 0 10 10"
              fill="currentColor"
              aria-hidden="true"
            >
              {paused ? (
                <path d="M2 1l7 4-7 4V1z" />
              ) : (
                <>
                  <rect x="1.5" y="1" width="2.5" height="8" rx="0.5" />
                  <rect x="6" y="1" width="2.5" height="8" rx="0.5" />
                </>
              )}
            </svg>
            {paused ? "Play" : "Pause"}
          </button>
        </div>
        <div className="relative min-w-0 flex-1 overflow-hidden">
          <div className="marquee-track flex w-max">
            {row(false)}
            {row(true)}
          </div>
        </div>
      </Container>

      <Container
        width="wide"
        className="marquee-static flex-col gap-3 py-4 sm:flex-row sm:items-start sm:gap-8 sm:py-5"
      >
        <p className="text-xs font-semibold uppercase leading-snug tracking-[0.14em] text-coal/70 sm:w-40 sm:shrink-0">
          Built into the stack
        </p>
        <ul className="flex flex-1 flex-wrap items-center gap-x-3 gap-y-2">
          {NAMES.map((n, i) => (
            <li key={n} className="flex items-center gap-3">
              <span className="font-serif text-[1.05rem] font-medium leading-snug text-coal/75 sm:text-[1.15rem]">
                {n}
              </span>
              {i < NAMES.length - 1 && (
                <span className="size-1.5 rounded-full bg-coal/25" aria-hidden="true" />
              )}
            </li>
          ))}
        </ul>
      </Container>

      <style>{`
        .marquee-static { display: none; }
        .marquee-slow .marquee-track { animation-duration: 60s; }
        .marquee-item { transition: color 250ms var(--ease-ios); }
        .marquee-item:hover { color: var(--color-coal); }
        .marquee[data-paused="true"] .marquee-track { animation-play-state: paused; }
        @media (prefers-reduced-motion: reduce) {
          .marquee { overflow: visible; }
          .marquee-dynamic, .marquee-control { display: none; }
          .marquee-static { display: flex; }
          .marquee-slow .marquee-track { animation: none; }
          .marquee-item { transition: none; }
        }
      `}</style>
    </section>
  );
}
