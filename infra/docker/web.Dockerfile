# The Next.js web image, built as a self-contained standalone server.
# Build context is the repo root (the pnpm workspace + the @forgeloop/schemas
# package the web app imports). No TLS-workaround flags by design.
FROM node:22-slim AS base
ENV PNPM_HOME=/pnpm PATH=/pnpm:$PATH
RUN corepack enable

FROM base AS builder
WORKDIR /repo
# Manifests first for layer caching.
COPY pnpm-lock.yaml pnpm-workspace.yaml package.json turbo.json ./
COPY apps/web/package.json apps/web/
COPY packages/schemas/package.json packages/schemas/
RUN pnpm install --frozen-lockfile
# Full sources, then build web (turbo builds its @forgeloop/schemas dep first).
COPY . .
# Emit the standalone server bundle (Linux symlinks make tracing work here;
# see next.config.ts for why this is env-gated and off on Windows).
ENV NEXT_STANDALONE=1
# Deploy stamp baked into the client bundle (footer). Overridden at build by
# --build-arg in the deploy workflow / compose.
ARG NEXT_PUBLIC_GIT_SHA=unknown
ARG NEXT_PUBLIC_APP_VERSION=0.1.0
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_GIT_SHA=$NEXT_PUBLIC_GIT_SHA \
    NEXT_PUBLIC_APP_VERSION=$NEXT_PUBLIC_APP_VERSION \
    NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN pnpm --filter web build

# Slim runner: only the standalone server + static assets.
FROM base AS runner
WORKDIR /app
ENV NODE_ENV=production
RUN useradd --create-home --uid 10001 web
COPY --from=builder --chown=web:web /repo/apps/web/.next/standalone ./
COPY --from=builder --chown=web:web /repo/apps/web/.next/static ./apps/web/.next/static
COPY --from=builder --chown=web:web /repo/apps/web/public ./apps/web/public
USER web
EXPOSE 3000
# next standalone emits apps/web/server.js at the traced root.
CMD ["node", "apps/web/server.js"]
