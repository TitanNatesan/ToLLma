"use client";

// Bifrost-style feature cards (getmaxim.ai reference): bordered 3-up grid
// (hairline gap-px dividers), each card with a large illustration zone
// (dot-grid backdrop + interactive Hairline isometric scene) over a content
// zone (numbered eyebrow, icon + serif title, bold lede, bullets). Same
// verified Secure/Govern/Observe copy — only presentation is new.
// SSR/reduced-motion: final states; subtle hover lift + stroke highlights.

import { useEffect, useMemo, useRef, useState } from "react";
import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import { Container } from "@/components/ui/layout";
import { Parallax } from "@/components/ui/parallax";
import {
  IOS_EASE,
  animate,
  stagger,
  useInViewOnce,
  useRevealOnScroll,
  utils,
} from "@/lib/animations";
import { prefersReducedMotion } from "@/lib/animations/motion-preference";
import { EVALUATOR_COUNT, GUARDRAIL_CATEGORY_COUNT } from "@/lib/site";
import { SecurityFlowVisual } from "@/components/what-we-do/SecurityFlowVisual";
import { PolicyEvaluationVisual } from "@/components/what-we-do/PolicyEvaluationVisual";
import { ObservabilityFlowVisual } from "@/components/what-we-do/ObservabilityFlowVisual";
import { VisualScrollContext } from "@/components/what-we-do/scroll-sync";
import {
  WW_TOTAL_STEPS,
  wwScrollState,
} from "@/components/what-we-do/scroll-sequence";

gsap.registerPlugin(ScrollTrigger);

const PIN_MEDIA = "(min-width: 1200px)";
const PIN_DISTANCE = 2600;

/* 24px single-weight stroke glyph, ink color, transparent container. */
function Glyph({ children }: { children: React.ReactNode }) {
  return (
    <span className="pillar-icon" aria-hidden="true">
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
    </span>
  );
}

function BulletList({ bullets }: { bullets: string[] }) {
  const [ref, seen] = useInViewOnce<HTMLUListElement>(0.4);

  useEffect(() => {
    const ul = ref.current;
    if (!ul || !seen || prefersReducedMotion()) return;
    const items = Array.from(ul.querySelectorAll("li"));
    if (!items.length) return;
    utils.set(items, { opacity: 0, y: 12 });
    const a = animate(items, {
      opacity: [0, 1],
      y: [12, 0],
      duration: 500,
      delay: stagger(60),
      ease: IOS_EASE,
    });
    return () => {
      a.revert();
    };
  }, [ref, seen]);

  return (
    <ul ref={ref} className="feature-bullets flex flex-col gap-2.5 pt-2 text-coal/75">
      {bullets.map((b) => (
        <li key={b} className="flex items-start gap-2.5">
          <span aria-hidden="true" className="mt-1 text-[0.75rem] leading-none text-coal">
            ▷
          </span>
          {b}
        </li>
      ))}
    </ul>
  );
}

const COLS = [
  {
    n: "01",
    eyebrow: "Security",
    title: "Secure",
    icon: (
      <Glyph>
        <circle className="pillar-stroke" cx="8" cy="8" r="4" pathLength={1} />
        <path className="pillar-stroke" d="M11 11l9 9M17 17l2-2M14 14l1.5-1.5" pathLength={1} />
      </Glyph>
    ),
    desc: "Virtual keys are shown once, stored as SHA-256 hashes, and rotate or revoke without touching provider credentials.",
    bullets: [
      "Show-once keys with rotation and revocation",
      "IP allow/deny rules and per-model allow-lists",
      "Personal and org-scoped keys; encrypted provider credentials",
    ],
    visual: <SecurityFlowVisual />,
  },
  {
    n: "02",
    eyebrow: "Policy enforcement",
    title: "Govern",
    icon: (
      <Glyph>
        <path className="pillar-stroke" d="M12 3l7 3v5c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3z" pathLength={1} />
        <path className="pillar-stroke" d="M9.5 12l1.8 1.8L15 10" pathLength={1} />
      </Glyph>
    ),
    desc: "Spend caps are reserved in PostgreSQL before the provider is called, and guardrails evaluate requests across ten categories.",
    bullets: [
      "Per-key and org caps; pool limits return 429",
      `${GUARDRAIL_CATEGORY_COUNT} guardrail categories and ${EVALUATOR_COUNT} evaluator types, pre/post hooks`,
      "Monitor, warn, or block at global, provider, or key scope",
    ],
    visual: <PolicyEvaluationVisual />,
  },
  {
    n: "03",
    eyebrow: "Observability",
    title: "Observe",
    icon: (
      <Glyph>
        <path className="pillar-stroke" d="M4 20V4M4 20h16" pathLength={1} />
        <path className="pillar-stroke" d="M8 20v-6M12 20v-9M16 20v-4M20 20v-8" pathLength={1} />
      </Glyph>
    ),
    desc: "Metered calls settle onto one canonical PostgreSQL ledger, with holds, logs, and analytics reading the same record.",
    bullets: [
      "usage_ledger plus durable budget_holds",
      "Per-key, model, and provider usage & cost analytics",
      "Request logs, refs-only traces, exports, and opt-in prompt capture",
    ],
    visual: <ObservabilityFlowVisual />,
  },
];

export default function WhatWeDo() {
  const revealRef = useRevealOnScroll({ staggerMs: 80 });
  const [scrollActive, setScrollActive] = useState(false);
  const [stepIndex, setStepIndex] = useState(0);
  const stepRef = useRef(0);

  // Pin only on wide, motion-allowed viewports; everything else keeps the
  // normal three-card section with local manual controls.
  useEffect(() => {
    const wide = window.matchMedia(PIN_MEDIA);
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
    const apply = () => {
      const on = wide.matches && !reduce.matches;
      setScrollActive(on);
      if (!on) {
        stepRef.current = 0;
        setStepIndex(0);
      }
    };
    apply();
    wide.addEventListener("change", apply);
    reduce.addEventListener("change", apply);
    return () => {
      wide.removeEventListener("change", apply);
      reduce.removeEventListener("change", apply);
    };
  }, []);

  // GSAP ScrollTrigger: pin the compact stage and map scroll progress across
  // every step of all three visuals (Secure 4 -> Govern 4 -> Observe 5).
  useEffect(() => {
    const section = revealRef.current;
    if (!scrollActive || !section) return;
    let alive = true;
    let raf = 0;
    const applyProgress = (progress: number) => {
      const next = Math.min(
        WW_TOTAL_STEPS - 1,
        Math.max(0, Math.floor(progress * WW_TOTAL_STEPS)),
      );
      if (next !== stepRef.current) {
        stepRef.current = next;
        setStepIndex(next);
      }
    };
    const ctx = gsap.context(() => {
      ScrollTrigger.create({
        trigger: section,
        start: "top top",
        end: `+=${PIN_DISTANCE}`,
        pin: true,
        pinSpacing: true,
        anticipatePin: 1,
        invalidateOnRefresh: true,
        onUpdate: (self) => applyProgress(self.progress),
        onRefresh: (self) => applyProgress(self.progress),
      });
    }, section);

    const refresh = () => {
      if (alive) ScrollTrigger.refresh();
    };
    raf = requestAnimationFrame(refresh);
    if (typeof document !== "undefined" && document.fonts?.ready) {
      document.fonts.ready.then(refresh).catch(() => {});
    }
    return () => {
      alive = false;
      cancelAnimationFrame(raf);
      ctx.revert();
      ScrollTrigger.refresh();
    };
  }, [scrollActive, revealRef]);

  const scrollValue = useMemo(
    () => (scrollActive ? wwScrollState(stepIndex) : null),
    [scrollActive, stepIndex],
  );
  const activeIndex = scrollValue?.activeIndex ?? 0;
  const activeTitle = COLS[activeIndex]?.title ?? COLS[0].title;

  return (
    <VisualScrollContext.Provider value={scrollValue}>
      <section
        id="what-we-do"
        ref={revealRef}
        data-ww-scroll={scrollActive ? "ready" : undefined}
        className="scroll-mt-20 bg-cream"
      >
      <Container width="wide" className="py-20 md:py-28">
        <Parallax speed={0.5} className="ww-heading-wrap">
          <div className="ww-heading">
            <div className="ww-heading-top">
              <p data-reveal className="text-center text-xs font-semibold uppercase tracking-[0.14em] text-coal/70">
                What We Do
              </p>
              <div className="ww-progress" aria-hidden="true">
                <span className="ww-progress-label">
                  {activeTitle} · {String(stepIndex + 1).padStart(2, "0")} / {WW_TOTAL_STEPS}
                </span>
                <span className="ww-progress-ticks">
                  {Array.from({ length: WW_TOTAL_STEPS }, (_, i) => (
                    <span
                      key={i}
                      className="ww-tick"
                      data-state={i === stepIndex ? "active" : i < stepIndex ? "done" : "todo"}
                      data-group-end={i === 3 || i === 7 ? "true" : undefined}
                    />
                  ))}
                </span>
              </div>
            </div>
            <h2 data-reveal className="ww-heading-title mx-auto mt-4 max-w-3xl text-balance text-center font-serif text-4xl font-medium tracking-tight text-coal md:text-5xl">
              One control plane for every model call
            </h2>
            <p data-reveal className="ww-heading-lede mx-auto mt-5 max-w-xl text-center text-[1.05rem] leading-relaxed text-coal/70">
              Key sprawl, surprise spend, unsafe output, and missing audit trails — one control plane answers each around every provider call.
            </p>
          </div>
        </Parallax>

        <Parallax speed={0.85} className="ww-grid-wrap">
          <div className="ww-grid mt-14 grid grid-cols-1 gap-px border border-cream-line bg-cream-line md:grid-cols-3">
            {COLS.map((c, i) => (
              <article
                key={c.title}
                data-reveal
                data-active={scrollActive ? (i === activeIndex ? "true" : "false") : undefined}
                className="feature-card group flex h-full flex-col bg-white"
              >
                <div className="feature-illus border-b border-cream-line">
                  {c.visual}
                </div>
                <div className="feature-body flex flex-1 flex-col items-start p-7">
                  <p className="feature-eyebrow text-xs font-semibold uppercase tracking-[0.14em] text-coal/70">
                    {c.n} / {c.eyebrow}
                  </p>
                  <div className="feature-title-row mt-3 flex items-center gap-3">
                    {c.icon}
                    <h3 className="font-serif text-2xl font-medium text-coal">
                      {c.title}
                    </h3>
                  </div>
                  <p className="feature-desc mt-3 font-semibold leading-relaxed text-coal">{c.desc}</p>
                  <BulletList bullets={c.bullets} />
                </div>
              </article>
            ))}
          </div>
        </Parallax>
      </Container>
      <style>{`
        .feature-card {
          transition: transform 300ms var(--ease-out-expo);
        }
        .feature-illus {
          position: relative;
          height: 372px;
          box-sizing: border-box;
          min-width: 0;
          padding: 12px;
          background-color: #f4f6ec;
          background-image: radial-gradient(color-mix(in srgb, var(--color-coal) 14%, transparent) 1px, transparent 1px);
          background-size: 18px 18px;
        }
        .feature-illus .ww-figure {
          width: 100%;
          max-width: 340px;
          height: 100%;
          margin: 0 auto;
          display: flex;
          flex-direction: column;
          gap: 6px;
          min-width: 0;
          box-sizing: border-box;
        }
        .feature-illus .ww-head {
          flex: none;
          display: flex;
          align-items: center;
          min-height: 24px;
          min-width: 0;
        }
        .feature-illus .ww-readout {
          display: inline-flex;
          align-items: center;
          gap: 6px;
          max-width: 100%;
          min-height: 22px;
          padding: 3px 9px;
          border: 1px solid color-mix(in srgb, var(--color-coal) 14%, transparent);
          border-radius: 999px;
          background: #fff;
          font-family: var(--font-mono), ui-monospace, monospace;
          font-size: 10px;
          line-height: 1.2;
          letter-spacing: 0.06em;
          text-transform: uppercase;
          color: var(--color-coal);
          white-space: nowrap;
        }
        .feature-illus .ww-readout::before {
          content: "";
          flex: none;
          width: 5px;
          height: 5px;
          border-radius: 999px;
          background: var(--color-coal);
        }
        .feature-illus .ww-stage {
          flex: 1 1 auto;
          min-height: 0;
          min-width: 0;
          display: flex;
          align-items: center;
          justify-content: center;
        }
        .feature-illus .ww-stage .hl-scene {
          width: 100%;
          max-width: 288px;
          height: auto;
          max-height: 100%;
          margin: 0 auto;
        }
        .feature-illus .ww-steps {
          flex: none;
          min-height: 76px;
          min-width: 0;
          display: flex;
          flex-wrap: wrap;
          align-content: center;
          align-items: center;
          justify-content: center;
          gap: 4px;
        }
        .feature-illus .ww-step {
          appearance: none;
          display: inline-flex;
          align-items: center;
          justify-content: center;
          min-height: 44px;
          min-width: 44px;
          padding: 6px 8px;
          border: 1px solid color-mix(in srgb, var(--color-coal) 18%, transparent);
          border-radius: 4px;
          background: #fff;
          color: var(--color-coal);
          font-family: var(--font-mono), ui-monospace, monospace;
          font-size: 10px;
          font-weight: 500;
          line-height: 1.1;
          letter-spacing: 0.03em;
          text-transform: uppercase;
          white-space: nowrap;
          cursor: pointer;
        }
        .feature-illus .ww-step:hover {
          border-color: color-mix(in srgb, var(--color-coal) 48%, transparent);
        }
        .feature-illus .ww-step[aria-pressed="true"] {
          background: var(--color-coal);
          border-color: var(--color-coal);
          color: #f7f7ee;
        }
        .feature-illus .ww-step:focus-visible {
          outline: 2px solid var(--color-coal);
          outline-offset: 2px;
        }
        .feature-illus .ww-hit {
          fill: transparent !important;
          stroke: none !important;
          pointer-events: all;
        }
        .feature-illus .ww-hit-line {
          fill: none !important;
          stroke: transparent !important;
          stroke-width: 18 !important;
          pointer-events: stroke;
        }
        .feature-illus .hl-scene .ww-guide {
          stroke-dasharray: 3 4;
        }
        .pillar-icon {
          width: 24px; height: 24px; flex: none; margin-top: 0;
          display: grid; place-items: center; color: var(--color-coal);
          background: transparent; background-color: transparent;
        }
        .pillar-stroke { stroke-dasharray: 1; stroke-dashoffset: 0; }
        @keyframes pillar-draw { from { stroke-dashoffset: 1; } to { stroke-dashoffset: 0; } }

        /* Scroll-ready stage: compact pinned layout on wide motion viewports. */
        .ww-progress { display: none; }
        .ww-tick {
          display: block;
          width: 10px;
          height: 2px;
          background: color-mix(in srgb, var(--color-coal) 18%, transparent);
          transition: background-color 240ms var(--ease-out-expo), transform 240ms var(--ease-out-expo);
        }
        .ww-tick[data-state="done"] { background: color-mix(in srgb, var(--color-coal) 55%, transparent); }
        .ww-tick[data-state="active"] { background: var(--color-coal); transform: scaleY(2); }
        .ww-tick[data-group-end] { margin-right: 5px; }

        #what-we-do[data-ww-scroll="ready"] {
          scroll-margin-top: 0px;
          height: 100vh;
          height: 100dvh;
          overflow: clip;
        }
        #what-we-do[data-ww-scroll="ready"] > .container-gutter {
          box-sizing: border-box;
          height: 100%;
          padding-top: 86px;
          padding-bottom: 14px;
          display: flex;
          flex-direction: column;
          justify-content: center;
          gap: 10px;
        }
        #what-we-do[data-ww-scroll="ready"] [data-parallax] { transform: none !important; }
        #what-we-do[data-ww-scroll="ready"] .ww-heading-wrap,
        #what-we-do[data-ww-scroll="ready"] .ww-grid-wrap {
          flex: none;
          width: 100%;
        }
        #what-we-do[data-ww-scroll="ready"] .ww-heading {
          display: grid;
          grid-template-columns: minmax(0, auto) minmax(0, 1fr);
          align-items: end;
          column-gap: 28px;
          row-gap: 4px;
        }
        #what-we-do[data-ww-scroll="ready"] .ww-heading-top {
          grid-column: 1 / -1;
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 16px;
        }
        #what-we-do[data-ww-scroll="ready"] .ww-heading-top > p {
          text-align: left;
          font-size: 10px;
          line-height: 1.2;
          letter-spacing: 0.16em;
        }
        #what-we-do[data-ww-scroll="ready"] .ww-progress {
          display: flex;
          align-items: center;
          gap: 10px;
          flex: none;
        }
        .ww-progress-label {
          font-family: var(--font-mono), ui-monospace, monospace;
          font-size: 10px;
          line-height: 1.2;
          letter-spacing: 0.08em;
          text-transform: uppercase;
          color: color-mix(in srgb, var(--color-coal) 75%, transparent);
          white-space: nowrap;
        }
        .ww-progress-ticks { display: inline-flex; align-items: center; gap: 3px; }
        #what-we-do[data-ww-scroll="ready"] .ww-heading-title {
          grid-column: 1;
          margin: 0;
          max-width: none;
          text-align: left;
          font-size: clamp(1.375rem, 2vw, 1.875rem);
          line-height: 1.12;
          white-space: nowrap;
        }
        #what-we-do[data-ww-scroll="ready"] .ww-heading-lede {
          grid-column: 2;
          margin: 0;
          max-width: 620px;
          justify-self: end;
          text-align: right;
          font-size: 0.8125rem;
          line-height: 1.45;
        }
        #what-we-do[data-ww-scroll="ready"] .ww-grid { margin-top: 0; }
        #what-we-do[data-ww-scroll="ready"] .feature-card {
          position: relative;
          transition:
            transform 280ms var(--ease-out-expo),
            box-shadow 280ms var(--ease-out-expo),
            background-color 280ms var(--ease-out-expo);
        }
        #what-we-do[data-ww-scroll="ready"] .feature-card:hover { transform: none; }
        #what-we-do[data-ww-scroll="ready"] .feature-card[data-active="false"] {
          background: #f8f7f1;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-card[data-active="true"] {
          background: #fff;
          transform: translateY(-3px);
          box-shadow:
            0 18px 38px -26px rgba(23, 25, 20, 0.55),
            inset 0 0 0 1.5px var(--color-coal);
          z-index: 2;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-illus {
          height: clamp(260px, 41vh, 420px);
          padding: 8px;
          transition: background-color 280ms var(--ease-out-expo);
        }
        #what-we-do[data-ww-scroll="ready"] .feature-card[data-active="true"] .feature-illus {
          background-color: #edf0e2;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-illus .ww-figure {
          max-width: 380px;
          gap: 4px;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-illus .ww-head { min-height: 22px; }
        #what-we-do[data-ww-scroll="ready"] .feature-illus .ww-stage .hl-scene {
          max-width: 380px;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-illus .ww-steps {
          min-height: 44px;
          gap: 3px;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-illus .ww-step {
          min-height: 44px;
          min-width: 44px;
          padding: 4px 7px;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-body { padding: 15px 18px 14px; }
        #what-we-do[data-ww-scroll="ready"] .feature-eyebrow {
          font-size: 10px;
          line-height: 1.2;
          letter-spacing: 0.14em;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-title-row {
          margin-top: 6px;
          gap: 10px;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-title-row h3 {
          font-size: 21px;
          line-height: 28px;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-desc {
          margin-top: 6px;
          font-size: 13px;
          line-height: 1.45;
        }
        #what-we-do[data-ww-scroll="ready"] .feature-bullets {
          gap: 4px;
          padding-top: 6px;
          font-size: 12.5px;
          line-height: 1.38;
        }

        @media (prefers-reduced-motion: no-preference) {
          .feature-card:hover { transform: translateY(-2px); }
          .feature-illus .ww-step {
            transition: background-color 160ms var(--ease-ios), border-color 160ms var(--ease-ios), color 160ms var(--ease-ios);
          }
          .feature-card:hover .pillar-stroke { animation: pillar-draw 650ms var(--ease-out-expo); }
          .feature-card:hover .pillar-stroke:nth-child(2) { animation-delay: 120ms; }
        }
        @media (prefers-reduced-motion: reduce) {
          .feature-card:hover { transform: none; }
          #what-we-do *,
          #what-we-do *::before,
          #what-we-do *::after {
            animation: none !important;
            transition: none !important;
          }
        }
      `}</style>
      </section>
    </VisualScrollContext.Provider>
  );
}
