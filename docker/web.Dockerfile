# syntax=docker/dockerfile:1
#
# Stackweight web app image: the Next.js standalone server.
# Build from the repository root:
#   docker build -f docker/web.Dockerfile -t stackweight-web .
#
# NEXT_PUBLIC_* values are compiled into the browser bundle, so they are build arguments, not
# runtime settings. STACKWEIGHT_MOCK defaults to 0, so the web app calls the API on its own
# origin; build with --build-arg STACKWEIGHT_MOCK=1 for a demo image on fixture data.
#
# Base images are pinned by digest. Dependabot proposes updates.
#
# Behind a TLS-intercepting proxy, pass its CA certificate as a build secret (download steps
# only, not stored in the image):
#   docker build --secret id=build_ca,src=/path/to/ca.pem -f docker/web.Dockerfile .

# ---------------------------------------------------------------------------------------------
# Dependencies: the pinned lockfile, installed with the pnpm version package.json names.
# ---------------------------------------------------------------------------------------------
FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS deps

ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    NEXT_TELEMETRY_DISABLED=1

WORKDIR /app
COPY apps/web/package.json apps/web/pnpm-lock.yaml apps/web/.npmrc ./
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -s /run/secrets/build_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/build_ca; fi \
    && corepack enable \
    && pnpm install --frozen-lockfile

# ---------------------------------------------------------------------------------------------
# Build: next build with output "standalone" (next.config.ts).
# ---------------------------------------------------------------------------------------------
FROM deps AS build

ARG STACKWEIGHT_MOCK=0
ENV NEXT_PUBLIC_STACKWEIGHT_MOCK=${STACKWEIGHT_MOCK} \
    STACKWEIGHT_WEB_STANDALONE=1

COPY apps/web/ ./
RUN pnpm build

# ---------------------------------------------------------------------------------------------
# Runtime: Node.js and the standalone server only. No package managers. Runs as user 10001.
# ---------------------------------------------------------------------------------------------
FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS runtime

LABEL org.opencontainers.image.title="stackweight-web" \
      org.opencontainers.image.description="Stackweight web app" \
      org.opencontainers.image.source="https://github.com/morpheuslord/stackweight" \
      org.opencontainers.image.licenses="Apache-2.0"

# Alpine fixes (such as busybox security updates) can land before a new node image does, so
# the runtime takes the current Alpine packages. npm, npx, corepack and yarn are not needed to
# run the server.
RUN apk upgrade --no-cache \
    && rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack \
           /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
           /usr/local/bin/yarn /usr/local/bin/yarnpkg /opt/yarn-* \
    && addgroup -S -g 10001 stackweight \
    && adduser -S -D -H -u 10001 -G stackweight -s /sbin/nologin stackweight

WORKDIR /app

# Application files stay owned by root and read-only to the server; only the Next.js cache
# directory is writable.
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
RUN mkdir -p .next/cache && chown 10001:10001 .next/cache

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

USER 10001:10001
EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:3000/sign-in').then((r) => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]

CMD ["node", "server.js"]
