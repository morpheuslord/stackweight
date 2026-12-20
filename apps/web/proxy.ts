import { NextResponse, type NextRequest } from "next/server";

/**
 * Sends a browser without a session cookie to sign-in before any signed-in screen renders.
 * It only checks that the cookie exists; the API checks that it is valid on every request,
 * and the app goes to sign-in when the API answers 401. Mock mode has no cookie to check.
 */
export function proxy(request: NextRequest) {
  if (process.env.NEXT_PUBLIC_STACKWEIGHT_MOCK === "1") return NextResponse.next();
  if (request.cookies.has("sw_session")) return NextResponse.next();
  const url = request.nextUrl.clone();
  const next = request.nextUrl.pathname + request.nextUrl.search;
  url.pathname = "/sign-in";
  url.search = next === "/" ? "" : `?next=${encodeURIComponent(next)}`;
  return NextResponse.redirect(url);
}

export const config = {
  // Everything except sign-in, invitations, the API and static files.
  matcher: ["/((?!sign-in|invite/|api/|_next/|icon\\.svg|favicon\\.ico|robots\\.txt).*)"],
};
