# The web app: session UI, launch and lesson registration, internal worker routes, admin
# cost view. Build from the repository root:
#   docker build -f apps/web/Dockerfile -t tutor-web .
# The same image applies the database schema (`node scripts/migrate.mjs`), keeps the
# retention sweep's clock (`node scripts/retention-sweep.mjs`) and runs the operator's
# pre-warm (`node scripts/prewarm-lessons.mjs`), rollback (`node scripts/rollback-plans.mjs`) and
# demo lessons' preparation (`node scripts/prepare-demo-lessons.mjs`). The demo catalogue and its
# PDFs (`content/shiftora-demo`) are read from the image where the web app runs.

FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
COPY apps/web/package.json ./apps/web/package.json
COPY packages/contracts/package.json ./packages/contracts/package.json
RUN npm ci
# AGENTS.md marks the repository root for the app's configuration loader.
COPY AGENTS.md ./
COPY packages/contracts ./packages/contracts
COPY apps/web ./apps/web
# Only a deployment whose LiveKit is on another host than the page sets this. On one host
# behind one proxy the browser dials the page's own address, and nothing is built in.
ARG NEXT_PUBLIC_LIVEKIT_URL
ENV NEXT_PUBLIC_LIVEKIT_URL=$NEXT_PUBLIC_LIVEKIT_URL
ENV NEXT_TELEMETRY_DISABLED=1
# Development packages stay: `next start` reads next.config.ts with the TypeScript compiler.
RUN npm run build -w web

FROM node:22-bookworm-slim AS production
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000
WORKDIR /app
COPY --from=build --chown=node:node /app ./
COPY --chown=node:node scripts/migrate.mjs scripts/migration-checksum.mjs scripts/retention-sweep.mjs scripts/prewarm-lessons.mjs scripts/rollback-plans.mjs scripts/lesson-watch.mjs scripts/prepare-demo-lessons.mjs ./scripts/
COPY --chown=node:node migrations ./migrations
COPY --chown=node:node content/shiftora-demo ./content/shiftora-demo
USER node
WORKDIR /app/apps/web
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
  CMD node -e "fetch('http://127.0.0.1:'+process.env.PORT+'/api/healthz').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["sh", "-c", "exec node /app/node_modules/next/dist/bin/next start --hostname 0.0.0.0 --port $PORT"]
