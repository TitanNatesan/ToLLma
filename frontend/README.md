# ToLLma Frontend

Next.js 16.5.1 App Router UI (React 19.2.8, TypeScript, Tailwind CSS v4, zustand + TanStack Query) for ToLLma.

- Product/UI architecture and route map: [`../docs/architecture/09-frontend-architecture.md`](../docs/architecture/09-frontend-architecture.md)
- Local development and compose wiring: [`../docs/operations/local-development.md`](../docs/operations/local-development.md)
- Coding rules: `AGENTS.md` (Next.js version-specific agent block — preserve) and `../.opencode/rules/frontend.md`
- Testing: `npx tsc --noEmit`, `npm run lint`, `npx vitest run`, `npx playwright test` (serial; live stack + mock server); see [`../docs/development/testing-strategy.md`](../docs/development/testing-strategy.md)

Dev server: `npm run dev` (host `http://localhost:3000`). Compose `frontend` runs the dev target and SSR targets `BACKEND_URL=http://platform-workspace:8000`; browser calls use `NEXT_PUBLIC_API_URL` (platform API) and `NEXT_PUBLIC_GATEWAY_URL` (stateless gateway helpers). Do not remove the auto-generated Next.js blocks in `frontend/AGENTS.md`.
