"use client";

import { useRef, useState, type KeyboardEvent } from "react";
import { CODE_SAMPLES, type CodeLanguageId } from "./code-samples";
import { tokenize } from "./tokenize";

/**
 * Accessible multi-language code showcase for the Knowledge section.
 * Tabs use automatic activation (Arrow/Home/End update selection + focus);
 * all tabpanels stay in the DOM for aria-controls, but inactive ones are
 * hidden so only the active pre is focusable and exposed to assistive tech.
 */
export function CodeShowcase() {
  const [active, setActive] = useState<CodeLanguageId>("curl");
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const current = CODE_SAMPLES.findIndex((sample) => sample.id === active);
    let next = current;
    if (event.key === "ArrowRight") next = (current + 1) % CODE_SAMPLES.length;
    else if (event.key === "ArrowLeft")
      next = (current - 1 + CODE_SAMPLES.length) % CODE_SAMPLES.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = CODE_SAMPLES.length - 1;
    else return;

    event.preventDefault();
    setActive(CODE_SAMPLES[next].id);
    tabRefs.current[next]?.focus();
  };

  return (
    <figure
      data-reveal
      className="knowledge-code mx-auto mt-10 max-w-5xl overflow-hidden rounded-none border border-night-line bg-night"
    >
      <figcaption className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-night-line px-5 py-3.5 font-mono text-xs uppercase tracking-widest text-cream/70 sm:px-6">
        <span>OpenAI-compatible chat on the self-hosted gateway</span>
        <span
          aria-hidden="true"
          className="hidden text-[0.7rem] tracking-[0.16em] text-cream/60 sm:inline"
        >
          5 languages
        </span>
      </figcaption>

      <div
        role="tablist"
        aria-label="Gateway chat completion code examples"
        aria-orientation="horizontal"
        onKeyDown={handleKeyDown}
        className="knowledge-code__tabs flex flex-wrap items-center gap-1 border-b border-night-line px-3 py-2 sm:px-4"
      >
        {CODE_SAMPLES.map((sample, index) => {
          const selected = sample.id === active;
          return (
            <button
              key={sample.id}
              ref={(node) => {
                tabRefs.current[index] = node;
              }}
              id={`knowledge-tab-${sample.id}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={`knowledge-panel-${sample.id}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => setActive(sample.id)}
              className="knowledge-code__tab"
            >
              <span
                aria-hidden="true"
                className="knowledge-code__dot"
                data-lang={sample.id}
              />
              {sample.label}
            </button>
          );
        })}
      </div>

      {CODE_SAMPLES.map((sample) => {
        const selected = sample.id === active;
        return (
          <div
            key={sample.id}
            id={`knowledge-panel-${sample.id}`}
            role="tabpanel"
            aria-labelledby={`knowledge-tab-${sample.id}`}
            hidden={!selected}
            className="knowledge-code__panel"
          >
            <pre
              tabIndex={0}
              role="region"
              aria-label={`${sample.label} example: OpenAI-compatible chat completion`}
              className="knowledge-code__pre"
            >
              <code>
                {tokenize(sample.code, sample.id).map((token, index) => (
                  <span key={index} className={`tok-${token.kind}`}>
                    {token.text}
                  </span>
                ))}
              </code>
            </pre>
          </div>
        );
      })}

      <div className="knowledge-code__notes border-t border-night-line px-5 py-4 font-mono text-[0.76rem] leading-relaxed text-cream/70 sm:px-6">
        <p>
          Also: <span className="text-cream">POST /v1/responses</span> ·{" "}
          <span className="text-cream">POST /v1/messages</span>{" "}
          <span className="text-cream/60">
            (Anthropic, Gemini, Vertex, Bedrock)
          </span>
        </p>
        <p>
          <span className="text-cream">GET /v1/models</span> ·{" "}
          <span className="text-cream">GET /v1/me</span> · Media API:{" "}
          <span className="text-cream">
            http://localhost:8000/v1/images/generations
          </span>
        </p>
      </div>

      <style>{`
        .knowledge-code {
          --kc-string: var(--color-mint);
          --kc-keyword: var(--color-peri);
          --kc-number: var(--color-butter);
          --kc-function: var(--color-warm);
          --kc-property: var(--color-amber);
          --kc-comment: color-mix(in srgb, var(--color-cream) 64%, var(--color-night));
          --kc-punctuation: color-mix(in srgb, var(--color-cream) 74%, var(--color-night));
          --kc-tab-idle: color-mix(in srgb, var(--color-cream) 70%, var(--color-night));
          background-image: linear-gradient(
            180deg,
            color-mix(in srgb, var(--color-cream) 3%, transparent),
            transparent 32%
          );
        }
        .knowledge-code__tab {
          display: inline-flex;
          align-items: center;
          gap: 0.45rem;
          min-height: 2.75rem;
          padding: 0 0.8rem;
          border: 1px solid transparent;
          border-radius: 0;
          font-family: var(--font-mono), ui-monospace, SFMono-Regular, Menlo,
            monospace;
          font-size: 0.78rem;
          font-weight: 500;
          line-height: 1;
          letter-spacing: 0.01em;
          color: var(--kc-tab-idle);
          background: transparent;
          cursor: pointer;
          white-space: nowrap;
        }
        .knowledge-code__dot {
          width: 6px;
          height: 6px;
          flex: none;
          border-radius: 999px;
          background: var(--color-cream);
          opacity: 0.5;
        }
        .knowledge-code__dot[data-lang="curl"] {
          background: var(--color-butter);
        }
        .knowledge-code__dot[data-lang="python"] {
          background: var(--color-peri);
        }
        .knowledge-code__dot[data-lang="javascript"] {
          background: var(--color-mint);
        }
        .knowledge-code__dot[data-lang="rust"] {
          background: var(--color-warm);
        }
        .knowledge-code__dot[data-lang="go"] {
          background: var(--color-amber);
        }
        .knowledge-code__tab[aria-selected="true"] {
          color: var(--color-cream);
          background: color-mix(in srgb, var(--color-cream) 9%, transparent);
          border-color: color-mix(
            in srgb,
            var(--color-cream) 24%,
            var(--color-night-line)
          );
          box-shadow: inset 0 -2px 0 0 var(--color-mint);
        }
        .knowledge-code__tab[aria-selected="true"] .knowledge-code__dot {
          opacity: 1;
        }
        #knowledge .knowledge-code__tab:focus-visible {
          outline: 2px solid var(--color-mint);
          outline-offset: -2px;
        }
        .knowledge-code__panel[hidden] {
          display: none;
        }
        .knowledge-code__pre {
          margin: 0;
          padding: 1rem;
          overflow-x: auto;
          overscroll-behavior-x: contain;
          font-family: var(--font-mono), ui-monospace, SFMono-Regular, Menlo,
            monospace;
          font-size: clamp(0.78rem, 0.74rem + 0.16vw, 0.84rem);
          line-height: 1.65;
          color: var(--color-cream);
          scrollbar-color: var(--color-night-line) transparent;
          scrollbar-width: thin;
          tab-size: 4;
        }
        @media (min-width: 640px) {
          .knowledge-code__pre {
            padding: 1.15rem 1.5rem;
          }
        }
        .knowledge-code__pre code {
          display: block;
          width: max-content;
          min-width: 100%;
          min-height: calc(17 * 1.65em);
        }
        #knowledge .knowledge-code__pre:focus-visible {
          outline: 2px solid var(--color-mint);
          outline-offset: -2px;
          border-radius: 0.5rem;
        }
        .knowledge-code .tok-comment {
          color: var(--kc-comment);
          font-style: italic;
        }
        .knowledge-code .tok-string {
          color: var(--kc-string);
        }
        .knowledge-code .tok-keyword {
          color: var(--kc-keyword);
        }
        .knowledge-code .tok-literal,
        .knowledge-code .tok-number {
          color: var(--kc-number);
        }
        .knowledge-code .tok-function {
          color: var(--kc-function);
        }
        .knowledge-code .tok-property,
        .knowledge-code .tok-flag {
          color: var(--kc-property);
        }
        .knowledge-code .tok-punctuation {
          color: var(--kc-punctuation);
        }
        .knowledge-code__notes {
          overflow-wrap: anywhere;
        }
        @media (prefers-reduced-motion: no-preference) {
          .knowledge-code__tab {
            transition:
              color 180ms var(--ease-ios),
              background-color 180ms var(--ease-ios),
              border-color 180ms var(--ease-ios);
          }
          .knowledge-code__tab:hover {
            color: var(--color-cream);
            background: color-mix(in srgb, var(--color-cream) 6%, transparent);
          }
          .knowledge-code__panel:not([hidden]) {
            animation: knowledge-code-in 180ms var(--ease-out-expo) both;
          }
        }
        @keyframes knowledge-code-in {
          from {
            opacity: 0;
            transform: translateY(3px);
          }
          to {
            opacity: 1;
            transform: none;
          }
        }
        @media (prefers-reduced-motion: reduce) {
          .knowledge-code,
          .knowledge-code *,
          .knowledge-code *::before,
          .knowledge-code *::after {
            animation: none !important;
            transition: none !important;
          }
        }
      `}</style>
    </figure>
  );
}
