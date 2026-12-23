/**
 * Security headers for every page the web app serves.
 *
 * The Content-Security-Policy is built per request in proxy.ts with a fresh nonce. Next.js
 * reads the nonce from the request's CSP header and puts it on its own inline scripts, and
 * 'strict-dynamic' lets those scripts load the app's chunks, so no other script runs. The
 * static headers are set for every path in next.config.ts.
 */

export interface CspOptions {
  nonce: string;
  /** `next dev` needs eval for React's debugging and injects styles without a nonce. */
  dev: boolean;
  /** Served over HTTPS: ask the browser to upgrade any http:// subresource. */
  https: boolean;
  /**
   * Let scripts add <style> elements without the nonce. Only the two code editor pages set
   * this (the definitions page and a scan's files page): Monaco writes theme and decoration
   * rules into <style> elements it creates at run time and cannot give them a nonce.
   * Scripts stay nonce-only.
   */
  editorStyles?: boolean;
}

/** The pages whose Monaco editor needs `editorStyles`: definitions and a scan's files. */
export const EDITOR_PATH = /^\/[^/]+\/p\/[^/]+\/(?:definitions|scans\/[^/]+\/files)\/?$/;

/** 128 random bits, base64, as the CSP specification recommends for a nonce. */
export function newNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  let text = "";
  for (const b of bytes) text += String.fromCharCode(b);
  return btoa(text);
}

export function buildCsp({ nonce, dev, https, editorStyles = false }: CspOptions): string {
  const directives: [string, ...string[]][] = [
    ["default-src", "'self'"],
    [
      "script-src",
      "'self'",
      `'nonce-${nonce}'`,
      "'strict-dynamic'",
      ...(dev ? ["'unsafe-eval'"] : []),
    ],
    // Stylesheets are files; inline <style> needs the nonce. Style attributes stay allowed,
    // because the diagram and charts position elements with them and they cannot run code.
    ["style-src", "'self'", dev ? "'unsafe-inline'" : `'nonce-${nonce}'`],
    ["style-src-attr", "'unsafe-inline'"],
    // <style> and stylesheet <link> elements. On the definitions page only, inline <style>
    // elements are allowed without the nonce for Monaco (a nonce makes browsers ignore
    // 'unsafe-inline', so this directive carries none). Elsewhere it repeats style-src.
    ["style-src-elem", "'self'", dev || editorStyles ? "'unsafe-inline'" : `'nonce-${nonce}'`],
    ["img-src", "'self'", "data:", "blob:"],
    ["font-src", "'self'"],
    ["connect-src", "'self'", ...(dev ? ["ws:", "wss:"] : [])],
    ["worker-src", "'self'", "blob:"],
    ["manifest-src", "'self'"],
    ["object-src", "'none'"],
    ["base-uri", "'none'"],
    ["form-action", "'self'"],
    ["frame-ancestors", "'none'"],
    ["frame-src", "'none'"],
  ];
  if (https) directives.push(["upgrade-insecure-requests"]);
  return directives.map((d) => d.join(" ")).join("; ");
}

/** Two years, the HSTS preload list's minimum is one. Only sent over HTTPS. */
export const HSTS = "max-age=63072000; includeSubDomains";

/** Headers that are the same for every response, set in next.config.ts. */
export const STATIC_HEADERS: { key: string; value: string }[] = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
  {
    key: "Permissions-Policy",
    value: [
      "accelerometer=()",
      "autoplay=()",
      "camera=()",
      "display-capture=()",
      "geolocation=()",
      "gyroscope=()",
      "magnetometer=()",
      "microphone=()",
      "payment=()",
      "publickey-credentials-get=(self)",
      "usb=()",
    ].join(", "),
  },
];

/**
 * True when the browser reached us over HTTPS: directly, or through Caddy or another proxy
 * that sets X-Forwarded-Proto. Browsers ignore HSTS received over plain HTTP, so trusting the
 * forwarded header cannot turn HSTS on for a plain HTTP site.
 */
export function isHttps(protocol: string, forwardedProto: string | null): boolean {
  if (protocol === "https:") return true;
  return forwardedProto?.split(",")[0]?.trim().toLowerCase() === "https";
}
