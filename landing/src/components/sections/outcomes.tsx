"use client";

// Outcomes carousel — SCROLL-DRIVEN via a ~350vh sticky stage on md+ only:
// the eyebrow + heading ride INSIDE the sticky viewport (pinned like a
// ScrollTrigger pin — visible the whole time cards are shown, released when
// the tall region ends), scroll progress selects slide 0→1→2→3 (thin
// progress ticks track the active slide), with a smooth switch (stat wipes
// first, quote crossfades). The ← → buttons scroll to that slide's position
// while a suppress flag keeps the scroll driver from hard-cutting the
// in-flight switch. Below md the sticky stage would trap touch scroll, so
// the slides render as a static stacked list instead (no sticky, no
// overflow-hidden clipping). Stats count up 0→value (1.2s ease-out) at 50%
// visibility, once per activation; stacked cards enter staggered and drift
// at 0.9/1.0/1.1/1.0 parallax; a mint gradient shifts behind at 0.1. Each
// card carries an abstract mini-visual (aria-hidden, NOT a count — endpoint
// pulse / provider dots / tick row) that runs once on entry then idles; cards
// lift on hover only when motion is allowed. The four slides carry the
// Outcomes figures: 1 Gateway, 200+ Providers, 10000+ AI Models, and
// ∞ Infinite Integrations.
// After hydration only ONE responsive branch is rendered (desktop sticky
// scroll stage OR mobile stacked list) so there is a single H2/DOM tree.
// The polite live region updates only on explicit arrow/keyboard activation.
// Reduced-motion / no-JS: static slide 0, no sticky, final numbers.
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Container } from "@/components/ui/layout";
import { Parallax } from "@/components/ui/parallax";
import { Reveal } from "@/components/ui/reveal";
import { PROVIDERS } from "@/lib/site";
import {
  IOS_EASE,
  animate,
  stagger,
  useInViewOnce,
  useInViewToggle,
  useReducedMotion,
  useRevealOnScroll,
  utils,
} from "@/lib/animations";
import { prefersReducedMotion } from "@/lib/animations/motion-preference";

export type OutcomeStat = {
  display: string;
  countTo: number | null;
  suffix: string;
  label: string;
  quote: string;
  attr: string;
};

/* Four Outcomes stats: one OpenAI-compatible gateway, 200+ providers,
   10000+ models, and infinite integrations. Values are the editorial
   Outcomes data; visuals are abstract and aria-hidden. */
export const OUTCOME_STATS: OutcomeStat[] = [
  {
    display: "1",
    countTo: 1,
    suffix: "",
    label: "Gateway",
    quote:
      "One OpenAI-compatible endpoint for every provider — Chat Completions plus Responses.",
    attr: "ToLLma · Gateway",
  },
  {
    display: "200+",
    countTo: 200,
    suffix: "+",
    label: "Providers",
    quote:
      "Every provider behind one OpenAI-compatible shape — swap APIs without rewriting calls.",
    attr: "ToLLma · Providers",
  },
  {
    display: "10000+",
    countTo: 10000,
    suffix: "+",
    label: "AI Models",
    quote:
      "Every model behind the same gateway — switch by name, never by SDK.",
    attr: "ToLLma · Models",
  },
  {
    display: "∞",
    countTo: null,
    suffix: "",
    label: "Infinite Integrations",
    quote:
      "Wire agents, tools, and pipelines once — every integration speaks the same protocol.",
    attr: "ToLLma · Integrations",
  },
];

type Phase = "idle" | "out" | "stat" | "quote";

const REGION_VH = 350;

/* Number ticker: counts 0→value once visible at 50% (1.2s ease-out).
   SSR/reduced-motion render the final value. */
function CountStat({ value, suffix = "" }: { value: number; suffix?: string }) {
  const [ref, seen] = useInViewOnce<HTMLSpanElement>(0.5);

  useEffect(() => {
    const el = ref.current;
    if (!el || !seen) return;
    if (prefersReducedMotion()) {
      el.textContent = `${value}${suffix}`;
      return;
    }
    const state = { v: 0 };
    el.textContent = `0${suffix}`;
    const a = animate(state, {
      v: value,
      duration: 1200,
      ease: IOS_EASE,
      onUpdate: () => {
        el.textContent = `${Math.round(state.v)}${suffix}`;
      },
    });
    return () => {
      a.revert();
      el.textContent = `${value}${suffix}`;
    };
  }, [ref, seen, value, suffix]);

  return (
    <span ref={ref}>
      {value}
      {suffix}
    </span>
  );
}

/* Per-card mini-visual: runs once on entry, then idles on CSS. Abstract and
   aria-hidden — dot/tick counts illustrate, they are NOT the card figures.
   0 → endpoint pulse (one gateway); 1 → provider dots (PROVIDERS); 2 → ticks
   (models); 3 → endpoint pulse (infinite integrations). Static finals under
   reduced-motion. */
function SlideVisual({ n }: { n: number }) {
  const [ref, seen] = useInViewOnce<HTMLDivElement>(0.4);

  useEffect(() => {
    const root = ref.current;
    if (!root || !seen || (n !== 1 && n !== 2) || prefersReducedMotion()) return;
    const items = Array.from(root.querySelectorAll<HTMLElement>(".viz-bit"));
    if (!items.length) return;
    utils.set(items, { opacity: 0, scale: 0.4 });
    const a = animate(items, {
      opacity: [0, 1],
      scale: [0.4, 1],
      duration: 400,
      delay: stagger(90),
      ease: IOS_EASE,
    });
    return () => {
      a.revert();
    };
  }, [ref, seen, n]);

  if (n === 1) {
    return (
      <div ref={ref} className="mt-5 flex items-center gap-1.5" aria-hidden="true">
        {PROVIDERS.map((p, i) => (
          <span
            key={p.id}
            className="viz-bit viz-dot"
            style={{ animationDelay: `${(i * 0.35).toFixed(2)}s` }}
          />
        ))}
      </div>
    );
  }
  if (n === 2) {
    return (
      <div ref={ref} className="mt-5 flex items-center gap-1" aria-hidden="true">
        {Array.from({ length: 10 }, (_, i) => (
          <span key={i} className="viz-bit viz-tick" />
        ))}
      </div>
    );
  }
  return (
    <div ref={ref} className="mt-5 flex items-center" aria-hidden="true">
      <span className="viz-pulse">
        <span className="viz-pulse-dot" />
        <span className="viz-pulse-ring" />
      </span>
    </div>
  );
}

/* Static slide pane for the mobile stacked list (always settled, no switch). */
function StaticSlide({ n }: { n: number }) {
  const s = OUTCOME_STATS[n];
  return (
    <div className="outcome-card grid min-w-0 bg-white md:grid-cols-2">
      <div className="flex min-w-0 min-h-[200px] flex-col justify-center px-6 py-8">
        <p className="outcome-stat font-serif text-6xl font-medium tracking-tight text-coal">
          {s.countTo == null ? <span>{s.display}</span> : <CountStat value={s.countTo} suffix={s.suffix} />}
        </p>
        <p className="mt-3 text-[1.05rem] font-medium text-coal/70">{s.label}</p>
        <SlideVisual n={n} />
        <div className="mt-6 flex min-w-0 gap-2" aria-hidden="true">
          {OUTCOME_STATS.map((_, i) => (
            <span
              key={i}
              className={`h-[3px] min-w-0 flex-1 sm:w-16 sm:flex-none ${i === n ? "bg-mint" : "bg-coal/15"}`}
            />
          ))}
        </div>
      </div>
      <div className="flex min-w-0 flex-col justify-center border-t border-cream-line px-6 py-8 md:border-l md:border-t-0">
        <span aria-hidden="true" className="font-serif text-5xl leading-none text-mint">
          &ldquo;
        </span>
        <p className="-mt-3 text-[1.15rem] leading-snug text-coal">{s.quote}</p>
        <p className="mt-5 text-sm font-semibold text-coal">{s.attr}</p>
      </div>
    </div>
  );
}

/* Pinned heading: eyebrow + title shared by sticky/mobile/static branches
   (only one branch is ever displayed, so a single heading is exposed). */
function OutcomeHeading() {
  return (
    <>
      <p data-reveal className="text-center text-xs font-medium text-coal/60">
        Outcomes
      </p>
      <h2
        data-reveal
        className="mx-auto mt-4 max-w-3xl text-center font-serif text-4xl font-medium tracking-tight text-coal md:text-5xl"
      >
        One gateway. Every request governed.
      </h2>
    </>
  );
}

const CARD_SPEEDS = [0.9, 1.0, 1.1, 1.0];

export default function Outcomes() {
  const [index, setIndex] = useState(0);
  const [phase, setPhase] = useState<Phase>("idle");
  const [announcement, setAnnouncement] = useState("");
  const timers = useRef<number[]>([]);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  // While a button-initiated smooth scroll is in flight, the scroll driver
  // stays out of the way so it can't hard-cut the switch mid-transition.
  const suppressRef = useRef<{ until: number; y: number } | null>(null);
  const [jsReady, setJsReady] = useState(false);
  const [isDesktop, setIsDesktop] = useState(false);
  const reduced = useReducedMotion();
  const revealRef = useRevealOnScroll({ staggerMs: 80 });
  // Infinite viz loops idle unless the section is in view (enter/exit).
  const [vizRef, vizPlaying] = useInViewToggle<HTMLElement>(0);
  const slide = OUTCOME_STATS[index];
  const indexRef = useRef(index);
  indexRef.current = index;
  const phaseRef = useRef(phase);
  phaseRef.current = phase;

  useEffect(() => {
    setJsReady(true);
  }, []);

  // Track the md breakpoint so only ONE responsive branch (pinned desktop
  // stage OR stacked mobile list) is in the DOM after hydration.
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 768px)");
    const apply = () => setIsDesktop(mq.matches);
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, []);

  useEffect(() => () => {
    timers.current.forEach((t) => window.clearTimeout(t));
  }, []);

  const static_ = !jsReady || reduced;

  const transitionTo = useCallback(
    (target: number) => {
      timers.current.forEach((t) => window.clearTimeout(t));
      timers.current = [];
      if (reduced || !jsReady) {
        setIndex(target);
        setPhase("idle");
        return;
      }
      if (target === indexRef.current && phaseRef.current === "idle") return;
      setPhase("out");
      timers.current.push(
        window.setTimeout(() => {
          setIndex(target);
          setPhase("stat");
        }, 200)
      );
      timers.current.push(window.setTimeout(() => setPhase("quote"), 580));
      timers.current.push(window.setTimeout(() => setPhase("idle"), 920));
    },
    [reduced, jsReady]
  );

  // Scroll progress through the tall region selects the slide (desktop
  // pinned branch only; the mobile stacked branch renders all four cards).
  useEffect(() => {
    if (static_ || !isDesktop) return;
    let raf = 0;
    const update = () => {
      raf = 0;
      const el = wrapRef.current;
      // Branch not mounted (mobile owns the content there) — nothing to drive.
      if (!el || el.offsetParent === null) return;
      const sup = suppressRef.current;
      if (sup) {
        const settled =
          Math.abs(window.scrollY - sup.y) < 12 || performance.now() > sup.until;
        if (!settled) return;
        suppressRef.current = null;
      }
      const total = el.offsetHeight - window.innerHeight;
      const rect = el.getBoundingClientRect();
      const v = total > 0 ? Math.min(1, Math.max(0, -rect.top / total)) : 0;
      const next = Math.min(OUTCOME_STATS.length - 1, Math.floor(v * OUTCOME_STATS.length));
      if (next === indexRef.current) return;
      if (phaseRef.current === "idle") {
        transitionTo(next);
      } else {
        // Fast scroll mid-transition: stay in sync with a hard cut so the
        // sticky card never shows the wrong slide.
        timers.current.forEach((t) => window.clearTimeout(t));
        timers.current = [];
        setIndex(next);
        setPhase("idle");
      }
    };
    const onScroll = () => {
      if (!raf) raf = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [static_, isDesktop, transitionTo]);

  // Buttons scroll to that slide's position; the index is set immediately so
  // the switch feels instant, and the suppress flag stops the scroll driver
  // from double-driving (and flickering) until the scroll settles.
  const scrollToSlide = (n: number) => {
    const el = wrapRef.current;
    if (static_ || !el) {
      transitionTo(n);
      return;
    }
    const top = el.getBoundingClientRect().top + window.scrollY;
    const total = el.offsetHeight - window.innerHeight;
    const y = top + ((n + 0.5) / OUTCOME_STATS.length) * total;
    suppressRef.current = { until: performance.now() + 1600, y };
    transitionTo(n);
    window.scrollTo({ top: y, behavior: "smooth" });
  };

  // Arrows stay focusable mid-transition (aria-disabled, presses ignored)
  // instead of `disabled`, so keyboard focus is never lost. Announce only
  // explicit user navigation (the scroll driver updates slides silently).
  const go = (dir: 1 | -1) => {
    if (phaseRef.current !== "idle") return;
    const target = (index + dir + OUTCOME_STATS.length) % OUTCOME_STATS.length;
    const next = OUTCOME_STATS[target];
    setAnnouncement(`Slide ${target + 1} of ${OUTCOME_STATS.length}: ${next.display} ${next.label}`);
    scrollToSlide(target);
  };
  const onCarouselKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const t = e.target as HTMLElement | null;
    if (t && t.closest("input, textarea, select, [contenteditable='true']")) return;
    e.preventDefault();
    go(e.key === "ArrowLeft" ? -1 : 1);
  };
  const busy = phase !== "idle";

  const card = (
    <div data-reveal onKeyDown={onCarouselKey} className="relative mx-auto w-full max-w-5xl">
      <div className="outcome-card grid bg-white md:grid-cols-2">
        <div className="flex min-h-[240px] flex-col justify-center overflow-hidden px-6 py-8 md:px-10">
          <p
            key={`stat-${index}`}
            className={`outcome-stat font-serif text-7xl font-medium tracking-tight text-coal md:text-8xl ${phase === "out" ? "stat-wipe-out" : phase !== "idle" ? "stat-wipe-enter" : ""}`}
          >
            {slide.countTo == null ? (
              <span>{slide.display}</span>
            ) : (
              <CountStat value={slide.countTo} suffix={slide.suffix} />
            )}
          </p>
          <p
            key={`cap-${index}`}
            className={`mt-3 text-[1.05rem] font-medium text-coal/70 ${phase === "out" ? "stat-wipe-out" : phase !== "idle" ? "stat-wipe-enter" : ""}`}
          >
            {slide.label}
          </p>
          <SlideVisual n={index} />
          <div className="mt-6 flex min-w-0 gap-2" aria-hidden="true">
            {OUTCOME_STATS.map((_, i) => (
              <span
                key={i}
                className={`h-[3px] min-w-0 flex-1 transition-colors duration-300 md:w-16 md:flex-none ${i === index ? "bg-mint" : "bg-coal/15"}`}
              />
            ))}
          </div>
        </div>
        <div className="flex min-w-0 flex-col justify-center border-t border-cream-line px-6 py-8 md:border-l md:border-t-0 md:px-10">
          <div
            key={`quote-${index}`}
            className={phase === "quote" || phase === "idle" ? "quote-fade-enter" : undefined}
          >
            <span aria-hidden="true" className="font-serif text-5xl leading-none text-mint">
              &ldquo;
            </span>
            <p className="-mt-3 text-[1.15rem] leading-snug text-coal">{slide.quote}</p>
            <p className="mt-5 text-sm font-semibold text-coal">{slide.attr}</p>
          </div>
        </div>
      </div>

      <div className="absolute -bottom-6 right-6 flex md:right-10">
        <button
          type="button"
          onClick={() => go(-1)}
          aria-disabled={busy}
          aria-label="Previous outcome"
          className={`flex size-12 items-center justify-center border border-cream-line bg-white text-xl text-coal transition-colors hover:bg-cream ${busy ? "opacity-40" : ""}`}
        >
          ←
        </button>
        <button
          type="button"
          onClick={() => go(1)}
          aria-disabled={busy}
          aria-label="Next outcome"
          className={`-ml-px flex size-12 items-center justify-center border border-cream-line bg-white text-xl text-coal transition-colors hover:bg-cream ${busy ? "opacity-40" : ""}`}
        >
          →
        </button>
      </div>
    </div>
  );

  return (
    <section
      id="outcomes"
      ref={(el) => {
        revealRef.current = el;
        vizRef.current = el;
      }}
      data-playing={vizPlaying}
      className="relative scroll-mt-20 bg-sage"
    >
      {/* Clip is on this sibling wrapper — never on the section itself, so
          the md+ sticky scroll-stage keeps working. */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
        <Parallax speed={0.1} className="h-full w-full">
          <div className="outcome-glow h-[130%] w-full" />
        </Parallax>
      </div>

      {static_ ? (
        <Container width="wide" className="relative pb-20 pt-20 md:pt-28">
          <OutcomeHeading />
          <div className="pt-12">{card}</div>
        </Container>
      ) : isDesktop ? (
        /* Sticky scroll-stage (desktop only — it would trap touch scroll on
           phones). Heading rides inside the sticky viewport: pinned the whole
           time cards show, released when the tall region ends. */
        <div ref={wrapRef} className="relative" style={{ height: `${REGION_VH}vh` }}>
          <div className="sticky top-0 flex h-screen flex-col items-center justify-center overflow-hidden px-6">
            <Container width="wide" className="relative">
              <OutcomeHeading />
            </Container>
            <div className="relative mt-8 w-full">
              {card}
            </div>
          </div>
        </div>
      ) : (
        /* Mobile: heading + the same slides as a static stacked list. */
        <div className="relative px-6 pb-20 pt-20">
          <OutcomeHeading />
          <div className="mx-auto flex w-full max-w-5xl flex-col gap-10 pt-12">
            {OUTCOME_STATS.map((s, n) => (
              <Parallax key={s.label} speed={CARD_SPEEDS[n]}>
                <Reveal y={n === 1 || n === 2 ? 36 : 20} delay={n * 110}>
                  <StaticSlide n={n} />
                </Reveal>
              </Parallax>
            ))}
          </div>
        </div>
      )}
      <p className="sr-only" aria-live="polite" aria-atomic="true">
        {announcement}
      </p>
      <style>{`
        .outcome-glow {
          background: linear-gradient(180deg, color-mix(in srgb, var(--color-mint) 26%, transparent), transparent 65%);
        }
        .outcome-card { transition: transform 300ms var(--ease-out-expo); }
        @media (prefers-reduced-motion: no-preference) {
          .outcome-card:hover { transform: translateY(-4px); }
        }
        .viz-dot, .viz-tick, .viz-pulse-ring { animation-play-state: paused; }
        #outcomes[data-playing="true"] .viz-dot,
        #outcomes[data-playing="true"] .viz-tick,
        #outcomes[data-playing="true"] .viz-pulse-ring { animation-play-state: running; }
        .viz-dot {
          width: 8px; height: 8px; border-radius: 999px;
          background: var(--color-mint);
          border: 1px solid color-mix(in srgb, var(--color-coal) 25%, transparent);
          animation: viz-breathe 3s var(--ease-ios-in-out) infinite;
        }
        .viz-tick {
          width: 14px; height: 6px; border-radius: 3px;
          background: var(--color-mint);
          transform-origin: 0 50%;
          animation: viz-breathe 3.4s var(--ease-ios-in-out) infinite;
        }
        .viz-pulse { position: relative; display: grid; place-items: center; width: 28px; height: 28px; }
        .viz-pulse-dot { width: 8px; height: 8px; border-radius: 999px; background: var(--color-coal); }
        .viz-pulse-ring {
          position: absolute; inset: 0; border-radius: 999px;
          border: 2px solid var(--color-mint);
          animation: viz-ring 2.2s var(--ease-ios) infinite;
        }
        @keyframes viz-ring { from { transform: scale(0.4); opacity: 0.9; } to { transform: scale(1.15); opacity: 0; } }
        @keyframes viz-breathe { 0%, 100% { opacity: 1; } 50% { opacity: 0.45; } }
        @media (prefers-reduced-motion: no-preference) {
          #outcomes .stat-wipe-enter {
            animation: outcome-stat-in 560ms var(--ease-ios) both;
          }
          #outcomes .stat-wipe-out {
            animation: outcome-stat-out 180ms var(--ease-ios-in) both;
          }
          #outcomes .quote-fade-enter {
            animation: outcome-quote-in 520ms var(--ease-ios) 120ms both;
          }
          #outcomes .outcome-card [aria-hidden="true"] .bg-mint {
            animation: outcome-tick-in 460ms var(--ease-ios);
          }
        }
        @keyframes outcome-stat-in {
          0% { opacity: 0; transform: translateY(18px) scale(0.96); filter: blur(5px); }
          55% { opacity: 1; filter: blur(0); }
          100% { opacity: 1; transform: none; filter: none; }
        }
        @keyframes outcome-stat-out {
          to { opacity: 0; transform: translateY(-10px) scale(0.985); filter: blur(3px); }
        }
        @keyframes outcome-quote-in {
          from { opacity: 0; transform: translateY(14px); }
          to { opacity: 1; transform: none; }
        }
        @keyframes outcome-tick-in {
          from { transform: scaleX(0.25); opacity: 0.45; }
          to { transform: scaleX(1); opacity: 1; }
        }
        @media (prefers-reduced-motion: reduce) {
          #outcomes .stat-wipe-enter,
          #outcomes .stat-wipe-out,
          #outcomes .quote-fade-enter,
          #outcomes .outcome-card [aria-hidden="true"] .bg-mint {
            animation: none !important;
          }
        }
        @media (prefers-reduced-motion: reduce) {
          .viz-dot, .viz-tick, .viz-pulse-ring { animation: none; }
        }
      `}</style>
    </section>
  );
}
