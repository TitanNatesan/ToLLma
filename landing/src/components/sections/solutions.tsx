"use client";

// Provider grid, 3×2 with hairline dividers: one bordered cell per verified
// vendor provider type (name + API from site.ts), hover → white card +
// accent "Explore →". Last cell is the "Don't see yours?" catch-all pointing
// at any OpenAI-compatible endpoint (the verified `custom` provider type).
//
// Phase D motion: cells are SpotlightCards (cursor glow, gradient border,
// 2px lift <300ms); logos render monochrome until hovered (CSS filter on the
// existing marks — assets untouched); rows reveal with an 80ms stagger; the
// bottom-row CTA card drifts with foreground parallax (0.92).
import type { CSSProperties } from "react";
import { Container } from "@/components/ui/layout";
import DriftWall, { type DriftItem } from "@/components/ui/drift-wall";
import { SpotlightCard } from "@/components/ui/spotlight-card";
import { useRevealOnScroll } from "@/lib/animations";
import { DOCS_URL, PROVIDER_COUNT, PROVIDERS } from "@/lib/site";
import modelsDev from "@/data/models-dev.json";
import { AnthropicMark, OpenAIMark } from "./brand/provider-marks";
import googleG from "./brand/providers-google-g.png";
import vertexPng from "./brand/providers-vertex.png";
import bedrockPng from "./brand/providers-bedrock.png";

const CELLS = PROVIDERS.filter((p) => p.id !== "custom").map((p) => ({
  id: p.id,
  name: p.name,
  api: p.api,
  note: p.note,
}));

// R10: per-provider spotlight color (sets --spot on the card; the glow
// uses it at 20% alpha). Catch-all uses the Nominal mint token fallback.
// OpenAI stays gray; Anthropic + Bedrock glow orange; Google + Vertex glow blue.
const SPOT: Record<string, string> = {
  openai: "#737373",
  anthropic: "#D97757",
  gemini: "#4285F4",
  vertex: "#1A73E8",
  bedrock: "#FF9900",
};
const SPOT_FALLBACK = "var(--color-mint)";

// Official marks: OpenAI/Anthropic/Google from the vendors' own brand kits
// (user-supplied zips); Vertex AI / Bedrock from the official pixels the app
// already vendors (Google Cloud favicon, AWS CDN touch icon). Anything
// without an official mark stays text-only — no lookalikes.
const MARKS: Record<string, React.ReactNode> = {
  openai: <OpenAIMark className="h-7 w-7 text-coal" />,
  anthropic: <AnthropicMark className="h-6 w-auto" />,
  gemini: <img src={googleG.src} alt="" width={28} height={28} className="h-7 w-7 object-contain" />,
  vertex: <img src={vertexPng.src} alt="" width={28} height={28} className="h-7 w-7 object-contain" />,
  // AWS mark is white-on-dark in the official pixels: show the tile as-is
  // (rounded like an app icon) rather than altering their artwork.
  bedrock: <img src={bedrockPng.src} alt="" width={28} height={28} className="h-7 w-7 rounded-md object-cover" />,
};

// Ambient backdrop: a curated slice of the models.dev catalog (mapped
// provider types first, then other catalog entries, capped at 72 providers
// to keep the decorative wall DOM light; visuals stay full because
// DriftWall repeats each column). Roster + names come from the models.dev
// endpoint (scripts/sync-models-dev.mjs writes src/data/models-dev.json;
// re-run to refresh). Each tile shows the real provider mark + the matched
// provider type's API surface (or the catalog endpoint host / model count).
// Decorative: non-focusable, pointer-transparent, masked at the edges.
// Grayscale + dim keep it quiet on cream at full opacity.
type MDProvider = {
  mdId: string;
  tollmaId: string | null;
  name: string;
  models: number;
  api: string | null;
  logo: string | null;
};
const MD_PROVIDERS = modelsDev.providers as MDProvider[];
const WALL_PROVIDER_LIMIT = 72;
const WALL_PROVIDERS: MDProvider[] = [
  ...MD_PROVIDERS.filter((p) => p.tollmaId),
  ...MD_PROVIDERS.filter((p) => !p.tollmaId),
].slice(0, WALL_PROVIDER_LIMIT);
const WALL_ITEMS: DriftItem[] = WALL_PROVIDERS.map((p) => {
  const adapter = p.tollmaId ? PROVIDERS.find((a) => a.id === p.tollmaId) : undefined;
  const display = adapter?.name ?? p.name;
  // Endpoint line: the matched ToLLma adapter's API surface for mapped
  // providers, else the models.dev endpoint host (p.api), else the
  // model count when neither exists.
  const sub = adapter?.api ?? p.api ?? `${p.models} models`;
  return {
    title: display,
    node: (
      <span className="wall-brand">
        {p.logo ? (
          <img
            src={p.logo}
            alt=""
            width={28}
            height={28}
            loading="lazy"
            decoding="async"
            draggable={false}
            className="h-7 w-7 object-contain"
          />
        ) : (
          <span className="wall-mark-fallback" aria-hidden="true">
            {display.charAt(0)}
          </span>
        )}
        <span className="wall-brand-name">{display}</span>
        <span className="wall-brand-api">{sub}</span>
      </span>
    ),
  };
});
/* Target-lock corners: 4 L-brackets that scale in from their corners on
   cell hover / focus-within / focus-visible (see globals.css). */
function TargetCorners() {
  return (
    <>
      <span aria-hidden="true" className="target-corner target-tl" />
      <span aria-hidden="true" className="target-corner target-tr" />
      <span aria-hidden="true" className="target-corner target-bl" />
      <span aria-hidden="true" className="target-corner target-br" />
    </>
  );
}

export default function Solutions() {
  const revealRef = useRevealOnScroll({ staggerMs: 80, y: 16 });
  return (
    <section id="solutions" ref={revealRef} className="relative scroll-mt-20 overflow-hidden bg-cream">
      {/* Ambient drifting provider wall: clearly visible behind the
          grid (non-interactive). Content paints above. */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 opacity-40">
        <DriftWall
          items={WALL_ITEMS}
          columns={10}
          tileWidth={160}
          tileHeight={106}
          gap={18}
          speed={28}
          direction="up"
          variance={0.45}
          parallax={0}
          fade={0}
          tilt={0}
          turn={0}
          dim={0.7}
          grayscale={true}
          overlayColor="#e5e0d2"
          decorative={true}
        />
      </div>
      <Container width="wide" className="relative py-20 md:py-28">
        <p data-reveal className="text-center text-xs font-medium text-coal/60">
          Our Solutions
        </p>
        <h2 data-reveal className="mx-auto mt-4 max-w-2xl text-center font-serif text-4xl font-medium tracking-tight text-coal md:text-5xl">
          Provider-agnostic by design
        </h2>
        <p data-reveal className="mx-auto mt-5 max-w-xl text-center text-[1.05rem] leading-relaxed text-coal/70">
          {PROVIDER_COUNT} provider types behind one provider execution layer:
          OpenAI, Anthropic, Google Gemini, Vertex AI, AWS Bedrock, and
          Custom/OpenAI-compatible. OpenAI Chat Completions and Responses work
          across all six; Anthropic Messages is available for Anthropic,
          Gemini, Vertex AI, and Bedrock. Image and video generation run on the
          platform media API.
        </p>

        <div
          id="providers"
          className="mx-auto mt-12 grid max-w-5xl scroll-mt-24 grid-cols-1 gap-px border border-cream-line bg-cream-line min-[560px]:grid-cols-2 lg:grid-cols-3"
        >
          {CELLS.map((c) => (
            <SpotlightCard
              key={c.name}
              className="group provider-card bg-cream"
              style={{ "--spot": SPOT[c.id] ?? SPOT_FALLBACK } as CSSProperties}
            >
              <a
                href={DOCS_URL}
                target="_blank"
                rel="noopener noreferrer"
                data-reveal
                className="relative flex min-h-[190px] flex-col bg-cream p-7 transition-colors duration-200 ease-[cubic-bezier(0.32,0.72,0,1)] hover:bg-white"
              >
                <TargetCorners />
                {/* Fixed-height mark slot keeps names aligned across cells,
                    whether or not a vendor kit was supplied. Grayscale until
                    hover (CSS filter — the artwork itself is untouched). */}
                <span className="provider-mark flex h-8 items-center" aria-hidden="true">
                  {MARKS[c.id]}
                </span>
                <span className="font-serif text-[1.7rem] font-medium text-coal">{c.name}</span>
                <span className="mt-1 text-sm font-medium text-coal/70">{c.api}</span>
                <span className="mt-auto inline-flex items-center gap-1.5 pt-5 text-[0.95rem] font-semibold text-coal transition-colors duration-200 ease-[cubic-bezier(0.32,0.72,0,1)] group-hover:text-[#0e7490]">
                  Explore
                  <span aria-hidden="true" className="transition-transform duration-200 ease-[cubic-bezier(0.32,0.72,0,1)] group-hover:translate-x-1">→</span>
                </span>
              </a>
            </SpotlightCard>
          ))}
          {/* Bottom-row catch-all: dashed CTA card with hover fill. Pinned
              in its grid cell (no parallax) so the 6th card always sits
              exactly in place. */}
          <SpotlightCard className="h-full provider-card group" style={{ "--spot": SPOT_FALLBACK } as CSSProperties}>
            <a
              href={DOCS_URL}
              target="_blank"
              rel="noopener noreferrer"
              data-reveal
              className="catchall-card group relative flex min-h-[190px] h-full flex-col border-2 border-dashed border-coal/25 bg-cream p-7 transition-colors duration-200 ease-[cubic-bezier(0.32,0.72,0,1)] hover:border-coal hover:bg-coal focus-visible:border-coal focus-visible:bg-coal"
            >
              <TargetCorners />
              <p className="text-[1.05rem] leading-snug text-coal/80 transition-colors duration-200 ease-[cubic-bezier(0.32,0.72,0,1)] group-hover:text-cream/85 group-focus-visible:text-cream/85">
                Don&apos;t see yours? Register any OpenAI-compatible endpoint with a base URL and optional key.
              </p>
              <span className="mt-auto inline-flex items-center gap-1.5 pt-5 text-[0.95rem] font-semibold text-coal transition-colors duration-200 ease-[cubic-bezier(0.32,0.72,0,1)] group-hover:text-cream group-focus-visible:text-cream">
                Explore
                <span aria-hidden="true" className="transition-transform duration-200 ease-[cubic-bezier(0.32,0.72,0,1)] group-hover:translate-x-1">→</span>
              </span>
            </a>
          </SpotlightCard>
        </div>
        <p data-reveal className="mx-auto mt-6 max-w-5xl text-center text-xs leading-relaxed text-coal/70">
          <a
            href="https://models.dev"
            target="_blank"
            rel="noopener noreferrer"
            className="foot-link"
          >
            Models.dev
          </a>{" "}
          catalog reference: {MD_PROVIDERS.length} providers · synced {modelsDev.syncedAt} —
          catalog metadata, not built-in adapters.
        </p>
        <p data-reveal className="mx-auto mt-2 max-w-5xl text-center text-xs leading-relaxed text-coal/70">
          Vertex AI is supported through the provider API/runtime; its setup wizard card is not
          currently exposed.
        </p>
      </Container>
      <style>{`
        /* Smooth target highlight: the glow follows the damped --mx/--my
           trail from SpotlightCard and fades through --spot-o, so it glides
           across cells instead of snapping. Border, corners, marks and
           arrows share the same iOS curve. */
        #solutions .spotlight {
          transition: transform 420ms var(--ease-ios);
        }
        #solutions .spotlight::before {
          transition: opacity 180ms var(--ease-ios);
        }
        #solutions .spotlight::after {
          background: radial-gradient(
            260px circle at var(--mx, 50%) var(--my, 50%),
            color-mix(in srgb, var(--spot, var(--color-mint)) 22%, transparent),
            transparent 72%
          );
          opacity: var(--spot-o, 0);
          transition: opacity 160ms var(--ease-ios);
        }
        #solutions .spotlight:focus-within::after {
          opacity: 0.9;
        }
        #solutions .target-corner {
          transition:
            opacity 200ms var(--ease-ios),
            transform 200ms var(--ease-ios);
        }
        #solutions .provider-mark {
          transition: filter 220ms var(--ease-ios);
        }
        @media (prefers-reduced-motion: reduce) {
          #solutions .spotlight::after {
            opacity: 0;
          }
          #solutions .target-corner,
          #solutions .spotlight,
          #solutions .spotlight::before {
            transition: none;
          }
        }
      `}</style>
    </section>
  );
}
