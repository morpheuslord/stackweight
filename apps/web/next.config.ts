import type { NextConfig } from "next";

const config: NextConfig = {
  // The container image (docker/web.Dockerfile) sets STACKWEIGHT_WEB_STANDALONE=1 and runs the
  // self-contained server from .next/standalone. Local `next start` keeps the default output.
  ...(process.env.STACKWEIGHT_WEB_STANDALONE === "1" ? { output: "standalone" as const } : {}),
  reactStrictMode: true,
  poweredByHeader: false,
  typedRoutes: false,
};

export default config;
