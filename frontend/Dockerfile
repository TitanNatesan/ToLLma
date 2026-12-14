FROM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498 AS base

WORKDIR /app

COPY package.json package-lock.json* ./

# IN-03 prod build: standalone server (Next.js `output: "standalone"`,
# frontend/next.config.mjs:4). INERT until selected explicitly
# (`--target prod`); compose pins `target: dev`, and `dev` stays the last
# stage so a bare `docker build` still yields today's dev image. Validate
# before any cutover: docker build --target prod ./frontend
# (NEXT_PUBLIC_* are build-time inlined: pass via --build-arg).
FROM base AS prod-deps
RUN --mount=type=cache,target=/root/.npm \
    npm ci --prefer-offline --no-audit --no-fund
COPY . .
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
# R-5 carve-out: stateless-only gateway origin (default 8103 per api.ts
# gatewayBase); generation streaming stays on NEXT_PUBLIC_API_URL.
ARG NEXT_PUBLIC_GATEWAY_URL=http://localhost:8103
RUN npm run build

FROM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498 AS prod
WORKDIR /app
ENV NODE_ENV=production
RUN addgroup -S nodejs && adduser -S nextjs -G nodejs
COPY --from=prod-deps --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=prod-deps --chown=nextjs:nodejs /app/.next/static ./.next/static
COPY --from=prod-deps --chown=nextjs:nodejs /app/public ./public
USER nextjs

EXPOSE 3000

CMD ["node", "server.js"]

# IN-03 dev target (default: last stage = default build output). Byte-identical
# behavior to the pre-split Dockerfile: Next.js dev server with hot reload.
FROM base AS dev
RUN --mount=type=cache,target=/root/.npm \
    npm ci --prefer-offline --no-audit --no-fund

COPY . .

EXPOSE 3000

CMD ["npm", "run", "dev", "--", "--hostname", "0.0.0.0", "--port", "3000"]
