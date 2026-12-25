/**
 * The HTTP client for the benchmark and instance administration sources. It behaves like the
 * client in source.ts: same origin, CSRF header on unsafe requests, and a 401 sends the
 * browser to sign-in.
 */
import { createApiClient, type ApiClient } from "./client";

let client: ApiClient | null = null;

/** Sends the browser to sign-in, to come back to this page after. */
export function signInAgain(): void {
  if (typeof window === "undefined") return;
  if (window.location.pathname.startsWith("/sign-in")) return;
  const next = window.location.pathname + window.location.search;
  window.location.replace(`/sign-in?next=${encodeURIComponent(next)}`);
}

export function sideClient(): ApiClient {
  client ??= createApiClient({ onUnauthorized: signInAgain });
  return client;
}
