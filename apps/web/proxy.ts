import { NextResponse, type NextRequest } from "next/server";
import { buildCsp, EDITOR_PATH, HSTS, isHttps, newNonce } from "@/lib/security/headers";

/**
 * Pages that render without a session: sign-in (and its TOTP step), invitations and the two
 * password reset pages.
 */
const PUBLIC = /^\/(?:sign-in(?:\/|$)|invite\/|(?:forgot|reset)-password\/?$)/;

function secure(response: NextResponse, csp: string, https: boolean): NextResponse {
  response.headers.set("Content-Security-Policy", csp);
  if (https) response.headers.set("Strict-Transport-Security", HSTS);
  return response;
}

/**
 * Runs before every page.
 *
 * 1. Builds a Content-Security-Policy with a fresh nonce. The policy goes on the request too,
 *    which is how Next.js learns the nonce for its inline scripts. The definitions page and a
 *    scan's files page also allow inline <style> elements for their code editor (see buildCsp).
 * 2. Sends a browser without a session cookie to sign-in before any signed-in screen renders.
 *    It only checks that the cookie exists; the API checks that it is valid on every request,
 *    and the app goes to sign-in when the API answers 401. Mock mode has no cookie to check.
 */
export function proxy(request: NextRequest) {
  const nonce = newNonce();
  const https = isHttps(request.nextUrl.protocol, request.headers.get("x-forwarded-proto"));
  const path = request.nextUrl.pathname;
  const csp = buildCsp({
    nonce,
    dev: process.env.NODE_ENV === "development",
    https,
    editorStyles: EDITOR_PATH.test(path),
  });
  const mock = process.env.NEXT_PUBLIC_STACKWEIGHT_MOCK === "1";

  if (!mock && !PUBLIC.test(path) && !request.cookies.has("sw_session")) {
    const url = request.nextUrl.clone();
    const next = path + request.nextUrl.search;
    url.pathname = "/sign-in";
    url.search = next === "/" ? "" : `?next=${encodeURIComponent(next)}`;
    return secure(NextResponse.redirect(url), csp, https);
  }

  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);
  return secure(NextResponse.next({ request: { headers } }), csp, https);
}

export const config = {
  // Every page. Not the API (Caddy routes it to the server), built assets or static files.
  matcher: ["/((?!api/|_next/static|_next/image|icon\\.svg|favicon\\.ico|robots\\.txt).*)"],
};
