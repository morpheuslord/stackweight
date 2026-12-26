/** A fetch stand-in that records requests and answers from a route table. */
export interface Recorded {
  method: string;
  path: string;
  search: string;
  headers: Headers;
  body: unknown;
}

type Answer =
  { status?: number; body?: unknown } | ((req: Recorded) => { status?: number; body?: unknown });

/** JSON bodies parsed; anything else (multipart forms) kept as text. */
function parseBody(text: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

export function fakeServer(routes: Record<string, Answer>) {
  const requests: Recorded[] = [];
  const fetch = async (request: Request): Promise<Response> => {
    const url = new URL(request.url);
    const text = await request.text();
    const rec: Recorded = {
      method: request.method,
      path: url.pathname,
      search: url.search,
      headers: request.headers,
      body: text ? parseBody(text) : undefined,
    };
    requests.push(rec);
    const route = routes[`${rec.method} ${rec.path}`];
    if (!route) {
      return new Response(
        JSON.stringify({ type: "about:blank", title: "Not Found", status: 404 }),
        {
          status: 404,
          headers: { "content-type": "application/problem+json" },
        },
      );
    }
    const answer = typeof route === "function" ? route(rec) : route;
    const status = answer.status ?? 200;
    if (status === 204) return new Response(null, { status });
    return new Response(JSON.stringify(answer.body ?? null), {
      status,
      headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
    });
  };
  return { fetch, requests };
}

export const USER = {
  id: "11111111-1111-1111-1111-111111111111",
  email: "cj@atlas.example",
  display_name: "CJ",
  is_superadmin: false,
  totp_enabled: false,
};

/** GET /auth/me: the user, and whether a second factor has to be set up first. */
export const ME = { ...USER, mfa_enrolment_required: false };

export const SESSION = { user: USER, csrf_token: "tok", mfa_enrolment_required: false };

export const ORG = { id: "org-1", slug: "atlas", name: "Atlas", role: "owner" };
