import type { NextConfig } from "next";

/**
 * In production Caddy routes /api to the server on the same origin. For `pnpm dev` against
 * a server on another port, set STACKWEIGHT_API_URL (for example http://localhost:8000) and
 * the dev server forwards /api there, so cookies stay first-party.
 */
const apiUrl = process.env.STACKWEIGHT_API_URL?.replace(/\/+$/, "");

const config: NextConfig = {
  // The container image (docker/web.Dockerfile) sets STACKWEIGHT_WEB_STANDALONE=1 and runs the
  // self-contained server from .next/standalone. Local `next start` keeps the default output.
  ...(process.env.STACKWEIGHT_WEB_STANDALONE === "1" ? { output: "standalone" as const } : {}),
  reactStrictMode: true,
  poweredByHeader: false,
  typedRoutes: false,
  ...(apiUrl
    ? {
        rewrites: () =>
          Promise.resolve([{ source: "/api/:path*", destination: `${apiUrl}/api/:path*` }]),
      }
    : {}),
};

export default config;
