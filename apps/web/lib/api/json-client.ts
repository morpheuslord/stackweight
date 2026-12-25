/**
 * Plain JSON calls for endpoints whose answers the web app describes by hand (the history).
 * It behaves like the client in client.ts: same origin, the CSRF header on unsafe requests,
 * problem documents as ApiError, and a 401 sends the browser to sign-in.
 */
import { CSRF_COOKIE, CSRF_HEADER, readCookie, toProblem } from "./client";
import { ApiError } from "./errors";
import { signInAgain } from "./side-client";

export type Query = Record<string, string | number | boolean | string[] | null | undefined>;

export interface JsonClientOptions {
  baseUrl?: string;
  fetch?: (input: Request) => Promise<Response>;
  cookies?: () => string;
  onUnauthorized?: () => void;
}

export interface JsonClient {
  /** The answer and its status, for endpoints that answer 200 or 202. */
  send(
    method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
    path: string,
    options?: { query?: Query; body?: unknown; headers?: Record<string, string> },
  ): Promise<{ status: number; data: unknown }>;
}

function withQuery(path: string, query: Query | undefined): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(query ?? {}))
    if (Array.isArray(v)) for (const x of v) q.append(k, x);
    else if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
  const text = q.toString();
  return text ? `${path}?${text}` : path;
}

export function createJsonClient(options: JsonClientOptions = {}): JsonClient {
  const cookies =
    options.cookies ?? (() => (typeof document === "undefined" ? "" : document.cookie));
  const fetchImpl = options.fetch ?? ((r: Request) => fetch(r));
  const origin =
    options.baseUrl ??
    (typeof window === "undefined" ? "http://localhost" : window.location.origin);
  return {
    async send(method, path, { query, body, headers: extra } = {}) {
      const headers: Record<string, string> = { Accept: "application/json", ...extra };
      if (body !== undefined) headers["Content-Type"] = "application/json";
      if (method !== "GET") {
        const token = readCookie(cookies(), CSRF_COOKIE);
        if (token) headers[CSRF_HEADER] = token;
      }
      let response: Response;
      try {
        response = await fetchImpl(
          new Request(`${origin}/api/v1${withQuery(path, query)}`, {
            method,
            headers,
            credentials: "same-origin",
            ...(body === undefined ? {} : { body: JSON.stringify(body) }),
          }),
        );
      } catch (cause) {
        throw new ApiError({
          type: "about:blank",
          title: "Network error",
          status: 0,
          detail: `The server did not answer (${cause instanceof Error ? cause.message : "network error"}). Check your connection and try again.`,
        });
      }
      const text = response.status === 204 ? "" : await response.text();
      let data: unknown = null;
      try {
        data = text ? (JSON.parse(text) as unknown) : null;
      } catch {
        data = null;
      }
      if (!response.ok) {
        if (response.status === 401) options.onUnauthorized?.();
        throw new ApiError(toProblem(response.status, data));
      }
      return { status: response.status, data };
    },
  };
}

let client: JsonClient | null = null;

/** The client every history call shares. */
export function jsonClient(): JsonClient {
  client ??= createJsonClient({ onUnauthorized: signInAgain });
  return client;
}
