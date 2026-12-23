"use client";

// Three-window stacked dashboard. The stacking engine is the free React
// Bits ScrollStack (vendored, no deps) in useWindowScroll mode: each
// window pins in turn while covered windows shrink + dim, exactly like
// the previous hand-rolled scrub region but driven by native scroll.
// All three windows share one fixed size (w × h per breakpoint) with
// content condensed to fit — no scrollable content inside. The sidebar
// in each window highlights that window's page; a rAF-throttled
// scroll/resize listener mirrors the topmost card into
// data-active-page + the aria-live line (refs only, zero re-renders
// on scroll). Reduced-motion / no-JS: all
// three windows render as a plain static list (complete final state,
// no transforms). Native page scroll is preserved (smoothScroll off —
// the upstream default would hijack the wheel and fight GSAP pins).
import { useEffect, useRef, useState } from "react";
import { useReducedMotion } from "@/lib/animations";
import ScrollStack, { ScrollStackItem } from "@/components/ui/scroll-stack";
import {
  API_KEYS,
  KPIS,
  PAGES,
  PROVIDER_ROWS,
  REQUEST_LOGS,  keyUsage,
  providerStats,  spendByProvider,  topProviders,
  throughputByHour,
  type LogStatus,
  type PageId,
} from "@/data/dashboard";

const SIDEBAR: PageId[] = [...PAGES];

const STATUS_STYLE: Record<LogStatus, string> = {
  Allowed: "bg-mint/60 text-coal",
  Warned: "bg-butter/70 text-coal",
  Blocked: "bg-warm text-coal",
  Pending: "bg-coal/10 text-coal/70",
  Throttled: "bg-peri/60 text-coal",
  "401": "bg-warm text-coal",
  "403": "bg-warm text-coal",
};

const STATUS_LABEL: Record<LogStatus, string> = {
  Allowed: "Allowed",
  Warned: "Warned",
  Blocked: "Blocked",
  Pending: "Pending",
  Throttled: "Throttled · 429",
  "401": "401 Unauthorized",
  "403": "403 Forbidden",
};

function StatusPill({ status, retryAfterS }: { status: LogStatus; retryAfterS?: number }) {
  return (
    <span
      className={`dash-badge inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold ${STATUS_STYLE[status]}`}
      title={status === "Throttled" && retryAfterS != null ? `Retry-After ${retryAfterS}s` : undefined}
    >
      <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
      {STATUS_LABEL[status]}
    </span>
  );
}

function Sidebar({ page }: { page: PageId }) {
  return (
    <ul aria-label="Gateway sections" className="dash-glass-side hidden border-r border-cream-line/60 py-4 md:block">
      {SIDEBAR.map((s) => (
        <li
          key={s}
          className={`border-l-2 px-5 py-2 text-sm ${s === page ? "border-mint bg-white/50 font-semibold text-coal" : "border-transparent text-coal/70"}`}
          aria-current={s === page ? "page" : undefined}
        >
          {s}
        </li>
      ))}
    </ul>
  );
}

/* One macOS-chrome window. data-allow-overlap marks the intentional
   stacking so overlap detectors skip these windows. Chrome carries a page
   tab rail, a stack-progress hairline and a status footer driven by the
   --scroll-stack-progress / data-stack-active values the ScrollStack
   engine writes. */
function Window({
  page,
  heading,
  children,
}: {
  page: PageId;
  heading: string;
  children: React.ReactNode;
}) {
  const pageIndex = PAGES.indexOf(page);
  return (
    <div
      data-page={page}
      data-allow-overlap=""
      data-stack-window=""
      className="dash-window dash-glass-window relative flex h-[740px] w-[min(70rem,92vw)] flex-col overflow-hidden md:h-[600px] shadow-[0_80px_140px_-40px_rgba(23,25,20,0.5),0_36px_70px_-28px_rgba(23,25,20,0.28),0_2px_8px_rgba(23,25,20,0.12)]"
    >
      <div className="dash-glass-title relative flex shrink-0 items-center border-b border-cream-line/60 px-5 py-2.5">
        <div className="flex items-center gap-2" aria-hidden="true">
          <span className="size-3 rounded-full" style={{ backgroundColor: "#FF5F57" }} />
          <span className="size-3 rounded-full" style={{ backgroundColor: "#FEBC2E" }} />
          <span className="size-3 rounded-full" style={{ backgroundColor: "#28C840" }} />
        </div>
        <p className="pointer-events-none absolute inset-0 flex items-center justify-center text-[0.83rem] font-medium text-coal/70">
          ToLLma &mdash; {page}
        </p>
        <span aria-hidden="true" className="ml-auto flex items-center gap-1">
          {PAGES.map((p, i) => (
            <span key={p} className={`dash-tab ${i === pageIndex ? "dash-tab--on" : ""}`} />
          ))}
        </span>
      </div>
      <div className="flex shrink-0 items-center justify-between gap-4 border-b border-cream-line px-6 py-2.5">
        <p className="font-serif text-lg text-coal">{heading}</p>
        <p className="rounded-full border border-white/70 bg-white/60 px-2.5 py-0.5 text-xs font-medium text-coal/70">
          Sample data for illustration
        </p>
      </div>
      <span aria-hidden="true" className="dash-progress">
        <span />
      </span>
      <div className="grid min-h-0 flex-1 md:grid-cols-[180px_minmax(0,1fr)]">
        <Sidebar page={page} />
        <div className="min-w-0 min-h-0 overflow-hidden">{children}</div>
      </div>
      <div className="flex shrink-0 items-center justify-between gap-3 border-t border-cream-line/70 px-5 py-1.5 font-mono text-[10px] leading-none text-coal/60">
        <span>{page}</span>
        <span aria-hidden="true" className="flex items-center gap-1">
          {PAGES.map((p, i) => (
            <span key={p} className={`dash-tick ${i === pageIndex ? "dash-tick--on" : ""}`} />
          ))}
        </span>
        <span>
          {KPIS.requestsToday} req · {money(KPIS.spendToday)}
        </span>
      </div>
    </div>
  );
}

function money(n: number) {
  return `$${n.toFixed(2)}`;
}

/** Thin proportional meter shared by lists, tables and key budgets. */
function Meter({
  value,
  accent = "bg-mint",
  className = "",
}: {
  value: number;
  accent?: string;
  className?: string;
}) {
  return (
    <span
      aria-hidden="true"
      className={`flex h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-coal/10 ${className}`}
    >
      <span
        className={`block h-full rounded-full ${accent}`}
        style={{ width: `${Math.max(2, Math.min(100, Math.round(value)))}%` }}
      />
    </span>
  );
}

/* ---------------- window bodies (all derived from dashboard.ts) ---------------- */

function OverviewBody() {
  const hours = throughputByHour();
  const max = Math.max(1, ...hours);
  const top = topProviders().slice(0, 4);
  const topMax = Math.max(1, ...top.map((t) => t.req24h));
  const throttled = REQUEST_LOGS.filter((l) => l.status === "Throttled").length;
  const p50s = PROVIDER_ROWS.map((p) => providerStats(p.id).p50Ms);
  const maxP50 = Math.max(1, ...p50s);
  const medianP50 = [...p50s].sort((a, b) => a - b)[Math.floor(p50s.length / 2)];
  const feed = [...REQUEST_LOGS]
    .sort((a, b) => (a.time < b.time ? 1 : -1))
    .slice(0, 4);
  return (
    <div className="px-4 py-3 md:px-5">
      <div className="grid gap-2 min-[560px]:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1fr)]">
        <div className="dash-glass-card flex items-center gap-3 px-3 py-2.5">
          <span
            className="dash-rate-ring"
            style={{ "--rate": KPIS.allowedRate * 100 } as React.CSSProperties}
            aria-hidden="true"
          >
            <span>{(KPIS.allowedRate * 100).toFixed(1)}%</span>
          </span>
          <div className="min-w-0">
            <p className="dash-sub">Allowed rate</p>
            <p className="mt-0.5 text-[11px] leading-tight text-coal/70">
              {KPIS.allowed} of {KPIS.requestsToday} requests
            </p>
            <p className="dash-note mt-1">
              Blocked {KPIS.blockedCount} · Throttled {throttled}
            </p>
          </div>
        </div>
        <div className="dash-glass-card px-3 py-2.5">
          <p className="dash-sub">Spend today</p>
          <p className="mt-1 font-mono text-xl font-semibold leading-none text-coal">
            {money(KPIS.spendToday)}
          </p>
          <Meter value={72} className="mt-2 h-1" />
          <p className="dash-note mt-1.5">reserved before provider call</p>
        </div>
        <div className="dash-glass-card px-3 py-2.5">
          <p className="dash-sub">Median p50</p>
          <p className="mt-1 font-mono text-xl font-semibold leading-none text-coal">
            {medianP50} ms
          </p>
          <div className="mt-2 flex h-4 items-end gap-1" aria-hidden="true">
            {p50s.map((v, i) => (
              <span
                key={i}
                className="min-w-0 flex-1 rounded-sm bg-peri/70"
                style={{ height: `${Math.max(12, Math.round((v / maxP50) * 100))}%` }}
              />
            ))}
          </div>
          <p className="dash-note mt-1.5">{PROVIDER_ROWS.length} provider types</p>
        </div>
      </div>

      <div className="mt-3 flex items-baseline justify-between gap-2">
        <p className="dash-sub">Throughput · requests per hour</p>
        <span className="dash-note">peak {max}/h</span>
      </div>
      <div className="dash-chart mt-1.5">
        <div aria-hidden="true" className="dash-gridlines">
          {[0, 1, 2].map((i) => (
            <span key={i} />
          ))}
        </div>
        <div
          className="relative flex h-14 items-end gap-[3px]"
          role="img"
          aria-label={`Hourly requests, peak ${max}`}
        >
          {hours.map((h, i) => (
            <span
              key={i}
              className="min-w-0 flex-1 rounded-sm bg-mint"
              style={{ height: `${Math.max(4, Math.round((h / max) * 100))}%`, opacity: h === 0 ? 0.25 : 1 }}
            />
          ))}
        </div>
        <div aria-hidden="true" className="mt-1 flex justify-between font-mono text-[9px] leading-none text-coal/50">
          <span>00</span>
          <span>06</span>
          <span>12</span>
          <span>18</span>
          <span>23</span>
        </div>
      </div>

      <div className="mt-3 grid gap-x-4 gap-y-3 min-[520px]:grid-cols-2">
        <div>
          <p className="dash-sub">Provider load</p>
          <ul className="mt-1.5 space-y-1.5">
            {top.map((t) => {
              const s = providerStats(t.id);
              return (
                <li key={t.id} className="flex items-center gap-2 text-xs">
                  <span className="w-24 shrink-0 truncate font-medium text-coal">{t.name}</span>
                  <Meter value={(t.req24h / topMax) * 100} accent="bg-mint" />
                  <span className="w-16 shrink-0 text-right font-mono text-[10px] text-coal/70">
                    {t.req24h} · {s.p50Ms}ms
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
        <div>
          <p className="dash-sub">Latest activity</p>
          <ul className="mt-1.5 space-y-1.5">
            {feed.map((l) => (
              <li key={l.id} className="dash-glass-card flex items-center gap-2 px-2.5 py-1 text-xs">
                <span className="font-mono text-[10px] text-coal/60">{l.time}</span>
                <span className="min-w-0 flex-1 truncate font-medium text-coal">{l.model}</span>
                <StatusPill status={l.status} retryAfterS={l.retryAfterS} />
              </li>
            ))}
          </ul>
        </div>
      </div>

      <p className="mt-2.5 flex items-center gap-2 border-t border-cream-line/70 pt-1.5 font-mono text-[10px] text-coal/60">
        <span className="size-1.5 rounded-full bg-mint" aria-hidden="true" />
        {KPIS.requestsToday} requests today · {(KPIS.allowedRate * 100).toFixed(1)}% allowed · {money(KPIS.spendToday)} spend
      </p>
    </div>
  );
}

/** Compact labelled figure used in the window summary strips. */
function MiniFact({ value, label }: { value: string; label: string }) {
  return (
    <div className="dash-glass-card min-w-0 px-2.5 py-1.5">
      <p className="truncate font-mono text-sm font-semibold leading-none text-coal">{value}</p>
      <p className="mt-1 truncate text-[10px] font-medium uppercase tracking-[0.06em] text-coal/60">{label}</p>
    </div>
  );
}

function ProvidersBody() {
  const totalReq = PROVIDER_ROWS.reduce((n, p) => n + providerStats(p.id).req24h, 0);
  const avgP50 = Math.round(
    PROVIDER_ROWS.reduce((n, p) => n + providerStats(p.id).p50Ms, 0) / PROVIDER_ROWS.length,
  );
  const degraded = PROVIDER_ROWS.filter((p) => providerStats(p.id).status !== "Operational").length;
  return (
    <div className="mx-3 mb-2 mt-1 flex min-h-0 flex-col">
      <div className="grid grid-cols-3 gap-1.5 px-1">
        <MiniFact value={String(PROVIDER_ROWS.length)} label="provider types" />
        <MiniFact value={String(totalReq)} label="requests 24h" />
        <MiniFact value={`${avgP50} ms`} label="median p50" />
      </div>
      <div
        role="region"
        aria-label="Providers table"
        tabIndex={0}
        className="dash-glass-panel mt-2 min-h-0 flex-1 overflow-auto px-2 py-1.5"
      >
        <table className="w-full border-collapse text-left text-xs md:min-w-[600px]">
          <thead>
            <tr className="text-[10px] font-semibold uppercase tracking-wider text-coal/70">
              {[
                { l: "Provider", c: "" },
                { l: "API surface", c: "hidden md:table-cell" },
                { l: "Status", c: "" },
                { l: "p50 latency", c: "" },
                { l: "Req 24h", c: "hidden sm:table-cell" },
                { l: "Denial rate", c: "hidden sm:table-cell" },
              ].map((h) => (
                <th key={h.l} scope="col" className={`px-2 py-1.5 font-semibold md:px-3 ${h.c}`}>
                  {h.l}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {PROVIDER_ROWS.map((p) => {
              const s = providerStats(p.id);
              const share = totalReq === 0 ? 0 : (s.req24h / totalReq) * 100;
              return (
                <tr key={p.id} className="dash-row border-t border-cream-line/70">
                  <td className="px-2 py-2 md:px-3">
                    <span className="block font-medium text-coal">{p.name}</span>
                    <span className="block text-[10px] text-coal/60">{p.note}</span>
                  </td>
                  <td className="hidden px-2 py-2 font-mono text-[0.75rem] text-coal/70 md:table-cell md:px-3">
                    {p.api}
                  </td>
                  <td className="px-2 py-2 md:px-3">
                    <span
                      className={`dash-badge inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[10px] font-semibold ${
                        s.status === "Operational" ? "bg-mint/60 text-coal" : "bg-butter text-coal"
                      }`}
                    >
                      <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
                      {s.status}
                    </span>
                  </td>
                  <td className="px-2 py-2 md:px-3">
                    <span className="flex items-center gap-2">
                      <span className="w-12 shrink-0 font-mono text-[10px] text-coal">{s.p50Ms} ms</span>
                      <Meter value={(s.p50Ms / 1300) * 100} accent="bg-peri" className="hidden w-16 min-[420px]:block" />
                    </span>
                  </td>
                  <td className="hidden px-2 py-2 sm:table-cell md:px-3">
                    <span className="flex items-center gap-2">
                      <span className="w-5 shrink-0 text-right font-mono text-[10px] text-coal">{s.req24h}</span>
                      <Meter value={share} accent="bg-mint" className="w-12" />
                    </span>
                  </td>
                  <td className="hidden px-2 py-2 font-mono text-[10px] text-coal sm:table-cell md:px-3">
                    {(s.errorRate * 100).toFixed(1)}%
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="flex items-center justify-between gap-2 px-1 pt-1.5 font-mono text-[10px] text-coal/60">
        <span>{PROVIDER_ROWS.length} provider types · unified gateway</span>
        <span>{degraded === 0 ? "all operational" : `${degraded} degraded`}</span>
      </p>
    </div>
  );
}

function KeysBody() {
  const totalLimit = API_KEYS.reduce((n, k) => n + keyUsage(k.id).limit, 0);
  const totalUsed = API_KEYS.reduce((n, k) => n + keyUsage(k.id).used, 0);
  const active = API_KEYS.filter((k) => k.status === "active").length;
  return (
    <div className="mx-3 mb-2 mt-1 flex min-h-0 flex-col">
      <div className="grid grid-cols-3 gap-1.5 px-1">
        <MiniFact value={`${active}/${API_KEYS.length}`} label="active keys" />
        <MiniFact value={money(totalUsed)} label="budget used" />
        <MiniFact value={money(totalLimit)} label="budget cap" />
      </div>
      <div className="mt-2 grid min-h-0 flex-1 content-start gap-2 overflow-auto pr-0.5">
        {API_KEYS.map((k) => {
          const u = keyUsage(k.id);
          const pct = Math.min(100, Math.round((u.used / u.limit) * 100));
          return (
            <div key={k.id} className="dash-glass-card px-3 py-2">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="font-medium text-coal">{k.id}</span>
                <span className="rounded-full border border-coal/15 bg-white/60 px-2 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-[0.06em] text-coal/70">
                  {k.scope}
                </span>
                <span
                  className={`ml-auto inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[10px] font-semibold ${
                    k.status === "active" ? "bg-mint/60 text-coal" : "bg-coal/10 text-coal/70"
                  }`}
                >
                  <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
                  {k.status}
                </span>
              </div>
              <p className="mt-0.5 font-mono text-[10px] text-coal/60">
                {k.masked} · last used {u.lastUsed}
              </p>
              <div className="mt-1.5 flex items-center gap-2">
                <Meter value={pct} accent={pct > 85 ? "bg-warm" : "bg-mint"} />
                <span className="w-20 shrink-0 text-right font-mono text-[10px] text-coal">
                  {money(u.used)} / {money(u.limit)}
                </span>
              </div>
            </div>
          );
        })}
      </div>
      <p className="px-1 pt-1.5 font-mono text-[10px] text-coal/60">
        {API_KEYS.length} keys · caps reserved before each call
      </p>
    </div>
  );
}

const BODIES: Record<PageId, () => React.JSX.Element> = {
  Overview: OverviewBody,
  Providers: ProvidersBody,
  "API Keys": KeysBody,
};

const HEADINGS: Record<PageId, string> = {
  Overview: "Request Activity",
  Providers: "Providers",
  "API Keys": "API Keys",
};

/** Window-chrome styles driven by the ScrollStack progress/depth vars. */
function WindowStyles() {
  return (
    <style>{`
      .dash-window {
        outline: 1px solid transparent;
        outline-offset: -1px;
        transition:
          outline-color 480ms var(--ease-ios),
          box-shadow 480ms var(--ease-ios);
      }
      .scroll-stack__slot[data-stack-active="true"] .dash-window {
        outline-color: color-mix(in srgb, var(--color-mint) 55%, transparent);
      }
      .dash-tab {
        width: 18px;
        height: 3px;
        border-radius: 999px;
        background: color-mix(in srgb, var(--color-coal) 16%, transparent);
        transition:
          background-color 420ms var(--ease-ios),
          width 420ms var(--ease-ios);
      }
      .dash-tab--on {
        width: 26px;
        background: var(--color-coal);
      }
      .dash-progress {
        display: block;
        height: 2px;
        background: color-mix(in srgb, var(--color-coal) 8%, transparent);
      }
      .dash-progress > span {
        display: block;
        height: 100%;
        width: calc(var(--scroll-stack-progress, 0) * 100%);
        background: linear-gradient(90deg, var(--color-mint), var(--color-peri));
        transition: width 120ms linear;
      }
      .dash-tick {
        width: 5px;
        height: 5px;
        border-radius: 999px;
        background: color-mix(in srgb, var(--color-coal) 18%, transparent);
      }
      .dash-tick--on {
        background: var(--color-coal);
      }
      .dash-rate-ring {
        --rate: 50;
        position: relative;
        display: grid;
        place-items: center;
        width: 52px;
        height: 52px;
        flex: none;
        border-radius: 999px;
        background: conic-gradient(
          var(--color-mint) calc(var(--rate) * 1%),
          color-mix(in srgb, var(--color-coal) 10%, transparent) 0
        );
      }
      .dash-rate-ring::before {
        content: "";
        position: absolute;
        inset: 5px;
        border-radius: inherit;
        background: rgba(255, 255, 252, 0.92);
      }
      .dash-rate-ring > span {
        position: relative;
        font-family: var(--font-mono), monospace;
        font-size: 9px;
        font-weight: 700;
        color: var(--color-coal);
      }
      .dash-sub {
        font-size: 11px;
        font-weight: 600;
        line-height: 1.2;
        color: var(--color-coal);
      }
      .dash-note {
        font-family: var(--font-mono), monospace;
        font-size: 9px;
        line-height: 1;
        text-transform: uppercase;
        letter-spacing: 0.08em;
        color: color-mix(in srgb, var(--color-coal) 55%, transparent);
      }
      .dash-chart {
        position: relative;
      }
      .dash-gridlines {
        position: absolute;
        inset: 0 0 14px 0;
        display: flex;
        flex-direction: column;
        justify-content: space-between;
        pointer-events: none;
      }
      .dash-gridlines > span {
        display: block;
        border-top: 1px dashed color-mix(in srgb, var(--color-coal) 12%, transparent);
      }
      .dash-kpi {
        transition:
          background-color 420ms var(--ease-ios),
          border-color 420ms var(--ease-ios);
      }
      .scroll-stack__slot[data-stack-active="true"] .dash-kpi {
        background: rgba(255, 255, 255, 0.75);
      }
      .dash-glass-card,
      .dash-glass-panel {
        transition: background-color 420ms var(--ease-ios);
      }
      @media (prefers-reduced-motion: reduce) {
        .dash-window,
        .dash-tab,
        .dash-progress > span,
        .dash-kpi,
        .dash-glass-card,
        .dash-glass-panel {
          transition: none;
        }
      }
    `}</style>
  );
}

export default function DashboardStack() {
  const regionRef = useRef<HTMLDivElement | null>(null);
  const liveRef = useRef<HTMLSpanElement | null>(null);
  const livePage = useRef<string>(PAGES[0]);
  const [jsReady, setJsReady] = useState(false);
  const reduced = useReducedMotion();

  useEffect(() => {
    setJsReady(true);
  }, []);

  // No-JS gets the complete static list. Reduced-motion with JS gets
  // the same list (ScrollStack below always animates, so it stays out
  // of that path) — identical final content, zero transforms.
  const static_ = !jsReady || reduced;

  /* Active-card mirror: which window sits on top. Slots pin at
     stackTop + i * itemStackDistance (must match the ScrollStack
     props below: 15% / 24px). One rAF-throttled scroll/resize
     listener, refs only — zero re-renders on scroll. Feeds
     data-active-page + the aria-live line. */
  useEffect(() => {
    if (static_) return;
    const region = regionRef.current;
    if (!region) return;
    let raf = 0;
    const read = () => {
      raf = 0;
      const slots = region.querySelectorAll<HTMLElement>("[data-stack-slot]");
      if (!slots.length) return;
      const stackTop = window.innerHeight * 0.15;
      let top = 0;
      slots.forEach((el, i) => {
        if (el.getBoundingClientRect().top <= stackTop + i * 24 + 4) top = i;
      });
      const page = PAGES[Math.min(top, PAGES.length - 1)];
      if (livePage.current !== page) {
        livePage.current = page;
        if (liveRef.current) liveRef.current.textContent = `${page} window on top.`;
      }
      if (region.dataset.activePage !== page) region.dataset.activePage = page;
      // Single-shadow rule (mirrors the old engine's constant-light
      // trick): only the top window casts its shadow. Covered windows
      // go shadowless so their shadows can't pool into muddy edges.
      // Direct classList toggles — no re-render on scroll.
      slots.forEach((el, i) => {
        const win = el.querySelector<HTMLElement>("[data-page]");
        if (win) win.classList.toggle("dash-window--stacked", i !== top);
      });
    };
    const schedule = () => {
      if (!raf) raf = requestAnimationFrame(read);
    };
    read();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    return () => {
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [static_]);

  if (static_) {
    return (
      <div ref={regionRef} id="activity" data-active-page="Overview" className="mx-auto mt-14 flex max-w-6xl flex-col gap-8 scroll-mt-24">
        {PAGES.map((p) => {
          const Body = BODIES[p];
          return (
            <div key={p} className="relative">
              <Window page={p} heading={HEADINGS[p]}>
                <Body />
              </Window>
            </div>
          );
        })}
        <WindowStyles />
      </div>
    );
  }

  return (
    <div
      ref={regionRef}
      id="activity"
      data-active-page="Overview"
      className="relative mt-12 scroll-mt-24 md:mt-16"
    >
      {/* Free React Bits ScrollStack drives the stacking (native page
          scroll; smoothScroll stays off so the wheel is never hijacked).
          Tune here: stackPosition pins the pile; dimAmount compounds per
          depth (keep it small: 0.05 caps the deepest veil at ~0.23,
          near the old 0.16 ceiling). itemScale stays 0 — covered cards
          keep full size so only their 24px title tabs peek out; any
          shrink would expose dimmed side bands (the muddy-edges
          defect). baseScale is then a no-op floor. */}
      <ScrollStack
        useWindowScroll
        stackPosition="15%"
        itemScale={0}
        baseScale={0.95}
        dimAmount={0.05}
        holdDistance={400}
        smoothScroll={false}
      >
        {PAGES.map((p) => {
          const Body = BODIES[p];
          return (
            <ScrollStackItem key={p} itemClassName="dash-stack-card">
              <Window page={p} heading={HEADINGS[p]}>
                <Body />
              </Window>
            </ScrollStackItem>
          );
        })}
      </ScrollStack>
      <span ref={liveRef} className="sr-only" aria-live="polite">
        Overview window on top.
      </span>
      <WindowStyles />
    </div>
  );
}
