# ToLLma Landing Page

Static marketing site for ToLLma — **"One Gateway for All Your AI Models &
Agents"**. Built with the Next.js App Router and exported as plain static
files (`landing/out/`): no backend calls, no API routes, no auth, no server
runtime.

## Stack

| Tool | Version | Role |
|---|---|---|
| `next` | 16.3.5 | App Router static export (`output: "export"`, `trailingSlash: true`, `images.unoptimized`) |
| `react` / `react-dom` | 19.2.8 | UI |
| `animejs` | ^4.5.0 | Reveal, count-up, and vignette micro-interactions |
| `gsap` | ^3.15.0 | ScrollTrigger scrub for the Platform scroll story |
| `tailwindcss` / `@tailwindcss/postcss` | 4.3.3 | Tailwind v4 utilities + Nominal editorial tokens in `src/app/tokens.css` |
| `typescript` | 5.9.3 | Type checking (`npm run lint` runs `tsc --noEmit`) |

Fonts are self-hosted at build time through `next/font/google` in
`src/app/layout.tsx`: Inter, Newsreader, JetBrains Mono (`--font-mono-code`),
and Jersey 10 (`--font-jersey`). There is no runtime Google Fonts `@import`.

### Components

- **Vendored React Bits** (zero extra deps, adapted in `src/components/ui/`):
  `GlassSurface`, `DriftWall`, `ScrollStack`, `GradientASCII`, `StickerPeel`.
  MIT + Commons Clause — see [`public/THIRD_PARTY_NOTICES.md`](./public/THIRD_PARTY_NOTICES.md)
  for attribution and the verbatim license (copied into the export at
  `/THIRD_PARTY_NOTICES.md`). This site uses them internally and does not
  redistribute them as a component library. Repository-level
  `THIRD_PARTY_NOTICES.md` / `docs/opensource/LICENSE_POLICY.md` alignment
  remains a repo-level follow-up outside the landing mission scope.
- **Custom primitives** in `src/components/ui/`: `Parallax`, `Reveal`,
  `SpotlightCard`, `MagneticButton`, `icons`, `layout`, `primitives`.
- No `framer-motion` or `lucide-react` dependency.

## Page Sections (`src/app/page.tsx`)

Single static page, in order:

1. `Nav` (glass island, scroll spy, mobile panel)
2. `Hero` + `DashboardStack` (sample dashboard data is illustrative)
3. `PixelWipe` + `Marquee` (capability ticker)
4. `WhatWeDo` (Secure / Govern / Observe)
5. `Workspace` (chat, agents, knowledge/RAG, tools/MCP, prompts/evals, memory/traces)
6. `Outcomes` (403 budgets, 202 async agent runs, 10 guardrail categories)
7. `PixelWipe` + `Platform` (8-layer scroll-driven diagram, Safe/Injection toggle)
8. `PixelWipe` + `Solutions` (provider grid + Models.dev catalog wall)
9. `PixelWipe` + `Knowledge` (guide cards + curl example)
10. `PixelWipe` + `CTA` (`Run your own gateway.`)
11. `Footer` (brand mark, 6 nav columns, wordmark, bottom bar)

## Links

Canonical links and verified product facts live in `src/lib/site.ts`.

| Constant | Destination |
|---|---|
| `GITHUB_URL` | `https://github.com/TitanNatesan/ToLLms` |
| `DOCS_URL` | `https://github.com/TitanNatesan/ToLLms/tree/rust-dev/docs` |
| `ISSUES_URL` | `https://github.com/TitanNatesan/ToLLms/issues` |
| `LICENSE_URL` | `https://github.com/TitanNatesan/ToLLms/blob/main/LICENSE` |
| `ROADMAP_URL` | `https://github.com/TitanNatesan/ToLLms/blob/rust-dev/docs/reference/roadmap.md` |
| `GET_STARTED_URL` | `https://github.com/TitanNatesan/ToLLms/blob/rust-dev/README.md#prerequisites-and-quick-start` |
| `SECURITY_URL` | `https://github.com/TitanNatesan/ToLLms/blob/rust-dev/docs/SECURITY.md` |
| `PRIVACY_URL` | `https://github.com/TitanNatesan/ToLLms/blob/rust-dev/docs/legal/02-privacy-notice.md` |
| `TERMS_URL` | `https://github.com/TitanNatesan/ToLLms/blob/rust-dev/docs/legal/01-terms-of-service.md` |
| `LEGAL_URL` | `https://github.com/TitanNatesan/ToLLms/tree/rust-dev/docs/legal` |

Docs, quick start, roadmap, security, and legal links are pinned to the
`rust-dev` branch because default `main` is stale and lacks `docs/legal`;
switch them to `main` after `rust-dev` is merged. `models.dev` is linked
separately as the external catalog reference.

## Develop, Validate, Build

```bash
cd landing
npm install
npm run dev      # http://localhost:3000
npm run lint     # TypeScript only: tsc --noEmit (no ESLint config in landing/)
npm run build    # static export to landing/out/
node scripts/reconcile-dashboard.mjs   # asserts illustrative dashboard helpers match raw rows
npx serve out    # preview the static export
```

`npm run build` regenerates `landing/out/` (git-ignored). `npm run
sync:providers` optionally refreshes `src/data/models-dev.json` from
Models.dev (network required; on failure the snapshot is left untouched).

## Deploy (GitHub Pages)

`.github/workflows/deploy-pages.yml` builds `landing/` and uploads
`landing/out/` as the Pages artifact (push to `main` touching `landing/**`
or manual `workflow_dispatch`; least-privilege `contents: read`, `pages:
write`, `id-token: write`). One-time setup: **Settings → Pages → Source →
"GitHub Actions"**.

### `BASE_PATH`

Project Pages sites serve under `https://<owner>.github.io/<repo>/`, so the
workflow sets `BASE_PATH=/${{ github.event.repository.name }}` for the
build. The build reads `process.env.BASE_PATH` in `next.config.mjs` as
`basePath`. For a user/org site or custom domain, the workflow env needs to
be overridden to `BASE_PATH: ""` (see workflow comments).

## Known Limitations

- **No landing test suite / ESLint config:** `npm run lint` is `tsc --noEmit`
  only. Checks are manual/Playwright scripts outside the repo.
- **Canonical domain is not live:** metadata (`metadataBase`), sitemap, and
  robots point at `https://tollma.dev`, which is not currently live (DNS
  unresolved). The Pages workflow serves under `/<repo>/` via `BASE_PATH`,
  so the canonical domain and subpath deployment must be reconciled at
  deploy time. Deployment has not been verified live.
- **Catalog snapshot:** `src/data/models-dev.json` is a static Models.dev
  snapshot (235 provider entries, `syncedAt: 2026-11-05`). It is catalog
  reference metadata, not a list of built-in adapters — ToLLma implements
  six provider types (five vendor types + Custom/OpenAI-compatible). The
  Solutions backdrop renders a curated slice (72 catalog entries) for DOM
  weight.
- **Branch-pinned links:** Docs, quick start, roadmap, security, and legal
  links are pinned to the `rust-dev` branch because default `main` is stale
  and lacks `docs/legal`; switch them to `main` after `rust-dev` is merged.
- **Illustrative dashboard:** dashboard figures in the hero preview are
  sample data, labeled "Sample data for illustration" — not live metrics.
- **Diagnostic query hooks:** the Platform section retains query-gated
  `?hiwshot`, `?hiwselftest`, `?hiwtraffic`, and `window.__hiw` hooks used for
  headless diagram checks; they do not run in normal page loads.
- **Cold deep-link `/#platform`:** in-page/nav jumps are fixed, but a cold page
  load directly to `/#platform` can under-scroll after hydration.
- **Mobile DriftWall repetition:** the Solutions backdrop's mobile column
  layout renders more repeated tiles/images (344 tiles / 330 images) than
  desktop (216 tiles / 207 images).
- **CTA scroll listeners:** the closing CTA's per-block scroll listeners are
  not consolidated.
- **Solutions hover accent:** Solutions retains its legacy `#0e7490` hover
  accent.
- **Static marketing only:** the landing site makes no backend API calls.
  ToLLma's Compose stack is self-hosted and dev-grade; production cutover
  (TLS/reverse proxy, HA, compliance, etc.) is not authorized or claimed.
- **Vendor attribution:** vendored React Bits components are MIT + Commons
  Clause; see [`public/THIRD_PARTY_NOTICES.md`](./public/THIRD_PARTY_NOTICES.md),
  served with the static export at `/THIRD_PARTY_NOTICES.md`. Keep that notice
  if moving the files. Repository-level `THIRD_PARTY_NOTICES.md` /
  `docs/opensource/LICENSE_POLICY.md` alignment is a repo-level follow-up
  outside the landing mission scope.

## Constraints

- `landing/` is standalone: it does not import from or modify `backend/` or
  `frontend/`.
- No data fetching, route handlers, server actions, or cookies under
  `output: "export"`.
