"use client";

// Bifrost-style feature cards (getmaxim.ai reference): bordered 3-up grid
// (hairline gap-px dividers), each card with a large illustration zone
// (dot-grid backdrop + scaled-up line-art vignette) over a content zone
// (numbered eyebrow, icon + serif title, bold lede, bullets). Same
// verified Secure/Govern/Observe copy — only presentation is new.
// SSR/reduced-motion: final states; hover lift + visual zoom only.
import { useEffect, useState } from "react";
import { Container } from "@/components/ui/layout";
import { Parallax } from "@/components/ui/parallax";
import {
  animate,
  stagger,
  useInViewOnce,
  useRevealOnScroll,
  utils,
} from "@/lib/animations";
import { prefersReducedMotion } from "@/lib/animations/motion-preference";
import { GUARDRAIL_CATEGORIES } from "@/lib/site";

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
      >
        {children}
      </svg>
    </span>
  );
}

/* Compact static vignettes: one shared stroke language, restrained
   mint/coral accents. Decorative; columns are complete without them. */
/* Secure: auth-pipeline vignette. Static nodes compose the full
   picture; two CSS offset-path dots add motion (main accept flow +
   occasional coral reject branch). Click steps 6 stages (tooltip +
   aria-live); hover highlights path + checkpoints. */
const SECURE_STAGES = [
  "Client request",
  "Virtual key check",
  "Auth checkpoint",
  "Hash verify",
  "Policy check",
  "Gateway to vault",
];

function SecureVisual() {
  const [stage, setStage] = useState(0);
  const next = () => setStage((s) => (s + 1) % SECURE_STAGES.length);
  const node = (i: number) => `viz-node${stage === i ? " viz-on" : ""}`;
  return (
    <span
      className="viz-wrap secure-wrap"
      role="button"
      tabIndex={0}
      aria-label={`Secure auth pipeline. Stage ${stage + 1} of ${SECURE_STAGES.length}: ${SECURE_STAGES[stage]}. Activate to step through.`}
      onClick={next}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          next();
        }
      }}
    >
      <svg
        viewBox="0 0 248 100"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="pillar-visual"
        aria-hidden="true"
      >
        <path d="M20 50 H206" strokeDasharray="3 4" strokeOpacity="0.35" className="secure-track" />
        <path d="M104 63 V78" stroke="var(--color-coral, #d96a5b)" strokeOpacity="0.5" strokeDasharray="2 3" />
        <g className={node(0)}>
          <rect x="6" y="35" width="30" height="30" rx="7" />
          <circle cx="21" cy="50" r="2.4" fill="var(--color-mint, #2fae8b)" stroke="none" />
        </g>
        <g className={node(1)}>
          <rect x="44" y="33" width="38" height="34" rx="7" />
          <circle cx="56" cy="50" r="4" />
          <path d="M60 50h12M68 50v4M72 50v3" />
        </g>
        <g className={node(2)}>
          <circle cx="104" cy="50" r="13" />
          <circle cx="104" cy="50" r="17" className="secure-pulse" stroke="var(--color-mint, #2fae8b)" strokeOpacity="0.6" />
          <path d="M104 43l4 1.8V48c0 2.6-1.7 4.4-4 5.2-2.3-.8-4-2.6-4-5.2v-3.2l4-1.8z" />
          <path d="M102.4 47.8l1.2 1.2 2.3-2.4" stroke="var(--color-mint, #2fae8b)" />
        </g>
        <g className={node(3)}>
          <rect x="124" y="33" width="38" height="34" rx="7" />
          <path d="M132 44h22M132 51h22M132 58h14" strokeOpacity="0.45" />
        </g>
        <g className={node(4)}>
          <path d="M172 40l10 10-10 10-10-10 10-10z" />
          <path d="M169.8 50l1.5 1.5 2.7-2.8" stroke="var(--color-mint, #2fae8b)" />
        </g>
        <g className={node(5)}>
          <rect x="190" y="33" width="30" height="34" rx="7" />
          <path d="M197 50h16M209 46l4 4-4 4" />
          <rect x="190" y="76" width="30" height="18" rx="5" strokeDasharray="3 3" strokeOpacity="0.6" />
          <path d="M205 76v-3" strokeOpacity="0.6" strokeDasharray="2 2" />
          <rect x="200" y="82" width="10" height="7" rx="2" />
          <path d="M202.4 82v-1.6a2.6 2.6 0 015.2 0V82" />
        </g>
        <g opacity="0.95">
          <circle cx="104" cy="86" r="7" stroke="var(--color-coral, #d96a5b)" />
          <path d="M101.6 83.6l4.8 4.8M106.4 83.6l-4.8 4.8" stroke="var(--color-coral, #d96a5b)" />
        </g>
        <circle cx="20" cy="50" r="2.6" fill="var(--color-mint, #2fae8b)" stroke="none" className="secure-pkt secure-pkt-a" />
        <circle cx="20" cy="50" r="2.4" fill="var(--color-coral, #d96a5b)" stroke="none" className="secure-pkt secure-pkt-r" />
      </svg>
      <span className="viz-tip" aria-hidden="true">{SECURE_STAGES[stage]}</span>
      <span className="sr-only" aria-live="polite">{SECURE_STAGES[stage]}</span>
    </span>
  );
}

/* Govern: policy-engine vignette. Request → budget (abstract fill
   bar, no figures) → guardrail → decision diamond → allow / warn /
   block branches. Three offset-path dots rotate through branches.
   Click cycles Allow→Warn→Block emphasis; hover highlights paths. */
const GOVERN_STATES = ["Allow", "Warn", "Block"];

function GovernVisual() {
  const [demo, setDemo] = useState(0);
  const next = () => setDemo((s) => (s + 1) % GOVERN_STATES.length);
  const branch = (i: number) => `viz-node gov-branch${demo === i ? " viz-on" : " viz-dim"}`;
  return (
    <span
      className="viz-wrap govern-wrap"
      role="button"
      tabIndex={0}
      aria-label={`Govern policy engine. Demo state: ${GOVERN_STATES[demo]}. Activate to cycle Allow, Warn, Block.`}
      onClick={next}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          next();
        }
      }}
    >
      <svg
        viewBox="0 0 248 104"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="pillar-visual"
        aria-hidden="true"
      >
        <path d="M24 48 H118" strokeDasharray="3 4" strokeOpacity="0.35" className="gov-track" />
        <path d="M144 48 C160 48 166 28 184 28" strokeOpacity="0.4" className="gov-track-allow" />
        <path d="M144 48 H184" strokeOpacity="0.4" className="gov-track-warn" />
        <path d="M144 48 C160 48 166 68 184 68" stroke="var(--color-coral, #d96a5b)" strokeOpacity="0.45" strokeDasharray="3 3" />
        <g className="viz-node viz-on">
          <circle cx="16" cy="48" r="8" />
          <circle cx="16" cy="48" r="1.8" fill="currentColor" stroke="none" />
        </g>
        <g className="viz-node viz-on gov-budget">
          <rect x="34" y="32" width="46" height="32" rx="7" />
          <rect x="40" y="52" width="34" height="5" rx="2.5" strokeOpacity="0.3" />
          <rect x="40" y="52" width="20" height="5" rx="2.5" fill="var(--color-mint, #2fae8b)" stroke="none" />
        </g>
        <g className="viz-node viz-on">
          <circle cx="100" cy="48" r="12" />
          <path d="M100 41l4 1.8V46c0 2.6-1.7 4.4-4 5.2-2.3-.8-4-2.6-4-5.2v-3.2l4-1.8z" />
        </g>
        <path d="M132 36l12 12-12 12-12-12 12-12z" />
        <g className={branch(0)}>
          <circle cx="196" cy="28" r="9" />
          <path d="M192.5 28l2.4 2.4 4.4-4.6" stroke="var(--color-mint, #2fae8b)" />
          <path d="M205 28 H228" strokeOpacity="0.4" />
        </g>
        <g className={branch(1)}>
          <circle cx="196" cy="48" r="9" />
          <path d="M193 48h6" stroke="var(--color-warm, #d9a441)" />
          <circle cx="203" cy="41" r="3.4" stroke="var(--color-warm, #d9a441)" />
          <path d="M203 39.4v2.2" stroke="var(--color-warm, #d9a441)" />
          <path d="M205 48 H228" strokeOpacity="0.4" />
        </g>
        <g className={branch(2)}>
          <circle cx="196" cy="68" r="9" stroke="var(--color-coral, #d96a5b)" />
          <path d="M193.2 65.2l5.6 5.6M198.8 65.2l-5.6 5.6" stroke="var(--color-coral, #d96a5b)" />
        </g>
        <circle cx="16" cy="48" r="2.6" fill="var(--color-mint, #2fae8b)" stroke="none" className="gov-pkt gov-pkt-a" />
        <circle cx="16" cy="48" r="2.6" fill="var(--color-warm, #d9a441)" stroke="none" className="gov-pkt gov-pkt-b" />
        <circle cx="16" cy="48" r="2.6" fill="var(--color-coral, #d96a5b)" stroke="none" className="gov-pkt gov-pkt-c" />
      </svg>
      <span className="viz-tip" aria-hidden="true">Policy: {GOVERN_STATES[demo]}</span>
      <span className="sr-only" aria-live="polite">Policy demo state: {GOVERN_STATES[demo]}</span>
    </span>
  );
}

/* Observe: monitoring vignette. Three feed dots merge into a
   pipeline driving bars (scaleY loop), sparkline (two precomputed
   paths crossfading), ledger rows (fade/slide loop, capped at 3) and
   abstract chips. Click cycles Requests→Usage→Cost emphasis. */
const OBSERVE_ZONES = ["Requests", "Usage", "Cost"];

function ObserveVisual() {
  const [zone, setZone] = useState(0);
  const next = () => setZone((s) => (s + 1) % OBSERVE_ZONES.length);
  const zc = (i: number) => `obs-zone${zone === i ? " viz-on" : " viz-dim"}`;
  return (
    <span
      className="viz-wrap observe-wrap"
      role="button"
      tabIndex={0}
      aria-label={`Observe monitoring pipeline. Emphasis: ${OBSERVE_ZONES[zone]}. Activate to cycle Requests, Usage, Cost.`}
      onClick={next}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          next();
        }
      }}
    >
      <svg
        viewBox="0 0 248 108"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="pillar-visual"
        aria-hidden="true"
      >
        <g className={zc(0)}>
          <path d="M20 28 H44 Q56 28 60 42" strokeOpacity="0.4" />
          <path d="M20 48 H60" strokeOpacity="0.4" />
          <path d="M20 68 H44 Q56 68 60 54" strokeOpacity="0.4" />
          <circle cx="14" cy="28" r="3" fill="var(--color-mint, #2fae8b)" stroke="none" className="obs-feed" />
          <circle cx="14" cy="48" r="3" fill="var(--color-mint, #2fae8b)" stroke="none" className="obs-feed obs-feed-2" />
          <circle cx="14" cy="68" r="3" fill="var(--color-coral, #d96a5b)" stroke="none" className="obs-feed obs-feed-3" />
          <path d="M60 48 H76" strokeOpacity="0.5" />
        </g>
        <g className={zc(1)}>
          <rect x="76" y="18" width="72" height="58" rx="7" />
          <g stroke="var(--color-mint, #2fae8b)">
            <line x1="86" y1="68" x2="86" y2="52" strokeWidth="5" className="obs-bar obs-bar-1" />
            <line x1="96" y1="68" x2="96" y2="44" strokeWidth="5" className="obs-bar obs-bar-2" />
            <line x1="106" y1="68" x2="106" y2="56" strokeWidth="5" className="obs-bar obs-bar-3" />
            <line x1="116" y1="68" x2="116" y2="38" strokeWidth="5" className="obs-bar obs-bar-4" />
            <line x1="126" y1="68" x2="126" y2="48" strokeWidth="5" className="obs-bar obs-bar-5" />
            <line x1="136" y1="68" x2="136" y2="58" strokeWidth="5" className="obs-bar obs-bar-6" />
          </g>
        </g>
        <g className={zc(2)}>
          <rect x="156" y="18" width="78" height="34" rx="7" />
          <path d="M162 40 L172 36 L182 38 L192 30 L202 33 L212 27 L226 29" stroke="var(--color-mint, #2fae8b)" className="obs-spark obs-spark-a" />
          <path d="M162 38 L172 42 L182 32 L192 36 L202 28 L212 34 L226 30" stroke="var(--color-mint, #2fae8b)" className="obs-spark obs-spark-b" />
          <g className="obs-row obs-row-1">
            <circle cx="163" cy="63" r="2.2" fill="var(--color-mint, #2fae8b)" stroke="none" />
            <rect x="169" y="60" width="52" height="6" rx="3" strokeOpacity="0.35" />
          </g>
          <g className="obs-row obs-row-2">
            <circle cx="163" cy="76" r="2.2" fill="var(--color-mint, #2fae8b)" stroke="none" />
            <rect x="169" y="73" width="40" height="6" rx="3" strokeOpacity="0.35" />
          </g>
          <g className="obs-row obs-row-3">
            <circle cx="163" cy="89" r="2.2" fill="var(--color-coral, #d96a5b)" stroke="none" />
            <rect x="169" y="86" width="46" height="6" rx="3" stroke="var(--color-coral, #d96a5b)" strokeOpacity="0.55" />
          </g>
        </g>
        <circle cx="14" cy="48" r="2.6" fill="var(--color-mint, #2fae8b)" stroke="none" className="obs-pkt" />
      </svg>
      <span className="viz-tip" aria-hidden="true">Focus: {OBSERVE_ZONES[zone]}</span>
      <span className="sr-only" aria-live="polite">Monitoring emphasis: {OBSERVE_ZONES[zone]}</span>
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
      ease: "outExpo",
    });
    return () => {
      a.revert();
    };
  }, [ref, seen]);

  return (
    <ul ref={ref} className="flex flex-col gap-2.5 pt-2 text-coal/75">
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
    desc: "Virtual keys shown once and rotatable — every request authenticates without exposing a provider key.",
    bullets: [
      "SHA-256 hashed, shown once, rotatable",
      "IP allow/deny + per-model allow-lists",
      "Personal or org-scoped keys",
    ],
    visual: <SecureVisual />,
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
    desc: "Hard budgets 403 before spend; guardrails check every request before it runs.",
    bullets: [
      "Daily, monthly, and lifetime caps — over-budget 403s",
      `Guardrails across ${GUARDRAIL_CATEGORIES.length} categories`,
      "Monitor, warn, or block — global, provider, or per-key scope",
    ],
    visual: <GovernVisual />,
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
    desc: "Every request lands on the ledger: usage, cost, and logs you can actually audit.",
    bullets: [
      "Per-key usage & cost analytics",
      "Request logs + prompt logging with retention",
      "Analytics, chat, and log exports for audit",
    ],
    visual: <ObserveVisual />,
  },
];

export default function WhatWeDo() {
  const revealRef = useRevealOnScroll({ staggerMs: 80 });

  return (
    <section id="what-we-do" ref={revealRef} className="scroll-mt-20 bg-cream">
      <Container width="wide" className="py-20 md:py-28">
        <Parallax speed={0.5}>
          <div>
            <p data-reveal className="text-center text-xs font-medium text-coal/60">
              What We Do
            </p>
            <h2 data-reveal className="mx-auto mt-4 max-w-2xl text-center font-serif text-4xl font-medium tracking-tight text-coal md:text-5xl">
              Introducing Unified Gateway Management
            </h2>
            <p data-reveal className="mx-auto mt-5 max-w-xl text-center text-[1.05rem] leading-relaxed text-coal/70">
              Key sprawl, surprise spend, unsafe outputs, blind spend, model chaos — one gateway answers all five.
            </p>
          </div>
        </Parallax>

        <Parallax speed={0.85}>
          <div className="mt-14 grid grid-cols-1 gap-px border border-cream-line bg-cream-line md:grid-cols-3">
            {COLS.map((c) => (
              <article
                key={c.title}
                data-reveal
                className="feature-card group flex h-full flex-col bg-white"
              >
                <div className="feature-illus grid aspect-[4/3] place-items-center border-b border-cream-line px-10">
                  {c.visual}
                </div>
                <div className="flex flex-1 flex-col items-start p-7">
                  <p className="text-xs font-semibold uppercase tracking-[0.14em] text-coal/50">
                    {c.n} / {c.eyebrow}
                  </p>
                  <div className="mt-3 flex items-center gap-3">
                    {c.icon}
                    <h3 className="font-serif text-2xl font-medium text-coal">
                      {c.title}
                    </h3>
                  </div>
                  <p className="mt-3 font-semibold leading-relaxed text-coal">{c.desc}</p>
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
        @media (prefers-reduced-motion: no-preference) {
          .feature-card:hover { transform: translateY(-2px); }
        }
        .feature-illus {
          background-color: #f4f6ec;
          background-image: radial-gradient(color-mix(in srgb, var(--color-coal) 14%, transparent) 1px, transparent 1px);
          background-size: 18px 18px;
        }
        .feature-illus .pillar-visual {
          width: min(82%, 320px);
        }
        .pillar-icon {
          width: 24px; height: 24px; flex: none; margin-top: 0;
          display: grid; place-items: center; color: var(--color-coal);
          background: transparent; background-color: transparent;
        }
        .pillar-stroke { stroke-dasharray: 1; stroke-dashoffset: 0; }
        .feature-card:hover .pillar-stroke { animation: pillar-draw 650ms var(--ease-out-expo); }
        .feature-card:hover .pillar-stroke:nth-child(2) { animation-delay: 120ms; }
        @keyframes pillar-draw { from { stroke-dashoffset: 1; } to { stroke-dashoffset: 0; } }
        .pillar-visual {
          width: 100%; height: auto; color: var(--color-coal);
          opacity: 0.82; transition: opacity 250ms ease, transform 300ms var(--ease-out-expo);
        }
        .feature-card:hover .pillar-visual { opacity: 1; transform: scale(1.03); }
        .feature-illus .viz-wrap {
          display: block; position: relative;
          width: min(100%, 340px); max-width: 100%;
          border-radius: 8px; cursor: pointer;
        }
        .feature-illus .viz-wrap .pillar-visual { width: 100%; }
        .viz-wrap:focus { outline: none; }
        .viz-wrap:focus-visible {
          outline: 2px solid var(--color-mint, #2fae8b);
          outline-offset: 3px;
        }
        .viz-tip {
          position: absolute; top: 0; left: 50%;
          transform: translateX(-50%) translateY(-2px);
          max-width: 110px; padding: 2px 8px;
          font-size: 11px; line-height: 1.35; font-weight: 600;
          text-align: center; white-space: nowrap; overflow: hidden;
          text-overflow: ellipsis; pointer-events: none;
          color: var(--color-coal); background: rgba(255,255,255,0.92);
          border: 1px solid color-mix(in srgb, var(--color-coal) 18%, transparent);
          border-radius: 999px; opacity: 0;
          transition: opacity 200ms ease;
        }
        .viz-wrap:hover .viz-tip, .viz-wrap:focus-visible .viz-tip { opacity: 1; }
        .viz-node, .obs-zone { opacity: 0.62; transition: opacity 250ms ease; }
        .viz-node.viz-on, .obs-zone.viz-on { opacity: 1; }
        .viz-node.viz-dim, .obs-zone.viz-dim { opacity: 0.32; }
        .secure-wrap:hover .secure-track, .govern-wrap:hover .gov-track,
        .govern-wrap:hover .gov-track-allow, .govern-wrap:hover .gov-track-warn {
          stroke-opacity: 0.95;
        }
        .secure-wrap:hover .viz-node, .govern-wrap:hover .viz-node,
        .observe-wrap:hover .obs-zone { opacity: 1; }
        .secure-pkt, .gov-pkt, .obs-pkt {
          offset-rotate: 0deg; offset-anchor: center;
        }
        .secure-pkt-a {
          offset-path: path("M20 50 H206");
          animation: secure-travel 5.2s linear infinite;
        }
        .secure-pkt-r {
          offset-path: path("M20 50 H104 V79");
          animation: secure-travel 15.6s linear infinite;
          animation-delay: 5.2s;
        }
        @keyframes secure-travel {
          0% { offset-distance: 0%; opacity: 0; }
          8% { opacity: 1; }
          88% { opacity: 1; }
          100% { offset-distance: 100%; opacity: 0; }
        }
        .secure-pulse {
          transform-box: fill-box; transform-origin: center;
          animation: secure-pulse 5.2s ease-out infinite;
        }
        @keyframes secure-pulse {
          0%, 34% { transform: scale(0.72); opacity: 0.15; }
          42% { transform: scale(1.08); opacity: 0.9; }
          52%, 100% { transform: scale(0.72); opacity: 0.15; }
        }
        .gov-pkt-a {
          offset-path: path("M16 48 H132 C150 48 160 28 187 28");
          animation: secure-travel 6.3s linear infinite;
        }
        .gov-pkt-b {
          offset-path: path("M16 48 H184");
          animation: secure-travel 6.3s linear infinite;
          animation-delay: 2.1s;
        }
        .gov-pkt-c {
          offset-path: path("M16 48 H132 C150 48 160 68 187 68");
          animation: secure-travel 6.3s linear infinite;
          animation-delay: 4.2s;
        }
        .obs-pkt {
          offset-path: path("M14 48 H70");
          animation: secure-travel 4.8s linear infinite;
          animation-delay: 0.9s;
        }
        .obs-feed { animation: obs-feed 3s ease-in-out infinite; }
        .obs-feed-2 { animation-delay: 0.5s; }
        .obs-feed-3 { animation-delay: 1s; }
        @keyframes obs-feed {
          0%, 100% { opacity: 1; }
          50% { opacity: 0.35; }
        }
        .obs-bar {
          transform-box: fill-box; transform-origin: 50% 100%;
          animation: obs-bar 3.8s ease-in-out infinite alternate;
        }
        .obs-bar-2 { animation-delay: 0.3s; animation-duration: 4.3s; }
        .obs-bar-3 { animation-delay: 0.9s; animation-duration: 3.6s; }
        .obs-bar-4 { animation-delay: 0.5s; animation-duration: 4.6s; }
        .obs-bar-5 { animation-delay: 1.2s; }
        .obs-bar-6 { animation-delay: 0.7s; animation-duration: 4.1s; }
        @keyframes obs-bar {
          from { transform: scaleY(0.45); }
          to { transform: scaleY(1.05); }
        }
        .obs-spark-a { animation: obs-spark 7s ease-in-out infinite; }
        .obs-spark-b { animation: obs-spark 7s ease-in-out infinite; animation-delay: 3.5s; opacity: 0; }
        @keyframes obs-spark {
          0%, 100% { opacity: 1; }
          50% { opacity: 0.12; }
        }
        .obs-row { animation: obs-row 9s ease-in-out infinite; }
        .obs-row-2 { animation-delay: 3s; }
        .obs-row-3 { animation-delay: 6s; }
        @keyframes obs-row {
          0%, 100% { opacity: 1; transform: translateY(0); }
          12% { opacity: 0; transform: translateY(5px); }
          24% { opacity: 0; transform: translateY(-5px); }
          36%, 88% { opacity: 1; transform: translateY(0); }
        }
        @media (prefers-reduced-motion: reduce) {
          .feature-card:hover .pillar-stroke { animation: none; }
          .pillar-visual { transition: none; }
          .feature-card:hover .pillar-visual { transform: none; }
          .secure-pkt, .gov-pkt, .obs-pkt,
          .secure-pulse, .obs-feed, .obs-bar,
          .obs-spark-a, .obs-spark-b, .obs-row { animation: none !important; }
          .secure-pkt, .gov-pkt, .obs-pkt { opacity: 0 !important; }
          .obs-spark-b { opacity: 0 !important; }
          .obs-spark-a, .obs-row { opacity: 1 !important; transform: none !important; }
          .viz-node, .obs-zone { opacity: 1 !important; }
          .viz-node.viz-dim, .obs-zone.viz-dim { opacity: 0.85 !important; }
          .viz-tip { display: none; }
        }
      `}</style>
    </section>
  );
}
