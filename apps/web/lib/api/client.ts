/**
 * The HTTP client for the Stackweight API: openapi-fetch typed by the server's OpenAPI
 * document. The browser talks to the API on the same origin (Caddy, or the dev server's
 * rewrite, routes /api to the server), so the session cookie stays first-party.
 *
 * Every unsafe request carries the CSRF token from the `sw_csrf` cookie in the
 * `X-CSRF-Token` header; the server compares the two. Errors come back as RFC 9457 problem
 * documents and are thrown as ApiError, so callers never inspect status codes by hand.
 */
import createClient, { type Client, type Middleware } from "openapi-fetch";
import { ApiError } from "./errors";
import type { paths } from "./paths";
import type { Problem } from "./types";

export const CSRF_COOKIE = "sw_csrf";
export const CSRF_HEADER = "X-CSRF-Token";
export const SESSION_COOKIE = "sw_session";

const SAFE = new Set(["GET", "HEAD", "OPTIONS"]);

export type ApiClient = Client<paths>;

/** Reads one cookie from a `document.cookie` style string. */
export function readCookie(cookies: string, name: string): string | null {
  for (const part of cookies.split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return decodeURIComponent(rest.join("="));
  }
  return null;
}

/** Turns any error body into a problem document with a message a person can act on. */
export function toProblem(status: number, body: unknown): Problem {
  if (body && typeof body === "object" && "title" in body) {
    const b = body as Partial<Problem> & Record<string, unknown>;
    return {
      ...b,
      type: typeof b.type === "string" ? b.type : "about:blank",
      title: typeof b.title === "string" ? b.title : `HTTP ${String(status)}`,
      status: typeof b.status === "number" ? b.status : status,
    };
  }
  return {
    type: "about:blank",
    title: `HTTP ${String(status)}`,
    status,
    detail:
      status >= 500
        ? "The server could not complete the request. Try again, and check the server log if it keeps failing."
        : `The server answered ${String(status)}.`,
  };
}

export interface ClientOptions {
  /** Origin of the API. Empty means the page's own origin. */
  baseUrl?: string;
  /** Replaced in tests. */
  fetch?: (input: Request) => Promise<Response>;
  /** Where the CSRF cookie is read from. Defaults to `document.cookie`. */
  cookies?: () => string;
  /** Called on any 401 except from the sign-in endpoints, so the app can go to sign-in. */
  onUnauthorized?: (problem: Problem) => void;
}

/** A 401 from these means a wrong password or code, or "not signed in" on a public page. */
const OWN_401_PATHS = [
  "/api/v1/auth/login",
  "/api/v1/auth/me",
  "/api/v1/auth/password",
  "/api/v1/auth/mfa/totp/verify",
];

export function createApiClient(options: ClientOptions = {}): ApiClient {
  const cookies =
    options.cookies ?? (() => (typeof document === "undefined" ? "" : document.cookie));
  const client = createClient<paths>({
    baseUrl: options.baseUrl ?? "",
    credentials: "same-origin",
    ...(options.fetch ? { fetch: options.fetch } : {}),
  });
  const csrf: Middleware = {
    onRequest({ request }) {
      if (SAFE.has(request.method)) return undefined;
      const token = readCookie(cookies(), CSRF_COOKIE);
      if (token) request.headers.set(CSRF_HEADER, token);
      return request;
    },
    onResponse({ request, response }) {
      if (response.status === 401 && options.onUnauthorized) {
        const path = new URL(request.url, "http://local").pathname;
        if (!OWN_401_PATHS.includes(path) && !path.startsWith("/api/v1/invites/")) {
          options.onUnauthorized(toProblem(401, null));
        }
      }
      return undefined;
    },
  };
  client.use(csrf);
  return client;
}

/**
 * Unwraps an openapi-fetch result: returns the data, or throws ApiError with the problem.
 * A 204 answer returns undefined.
 */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result: { data?: T; error?: unknown; response: Response };
  try {
    result = await call;
  } catch (cause) {
    throw new ApiError({
      type: "about:blank",
      title: "Network error",
      status: 0,
      detail: `The server did not answer (${cause instanceof Error ? cause.message : "network error"}). Check your connection and try again.`,
    });
  }
  if (!result.response.ok) {
    throw new ApiError(toProblem(result.response.status, result.error));
  }
  return result.data as T;
}
