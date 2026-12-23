// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { buildCsp, EDITOR_PATH, isHttps, newNonce, STATIC_HEADERS } from "@/lib/security/headers";
import { proxy } from "@/proxy";

function directives(csp: string): Map<string, string[]> {
  return new Map(
    csp.split(";").map((d) => {
      const [name = "", ...values] = d.trim().split(/\s+/);
      return [name, values];
    }),
  );
}

describe("content security policy", () => {
  it("allows scripts only with the nonce and blocks framing, plugins and base changes", () => {
    const d = directives(buildCsp({ nonce: "abc", dev: false, https: false }));
    expect(d.get("script-src")).toEqual(["'self'", "'nonce-abc'", "'strict-dynamic'"]);
    expect(d.get("style-src")).toEqual(["'self'", "'nonce-abc'"]);
    expect(d.get("frame-ancestors")).toEqual(["'none'"]);
    expect(d.get("object-src")).toEqual(["'none'"]);
    expect(d.get("base-uri")).toEqual(["'none'"]);
    expect(d.get("default-src")).toEqual(["'self'"]);
    expect(d.has("upgrade-insecure-requests")).toBe(false);
    expect(buildCsp({ nonce: "abc", dev: false, https: false })).not.toContain("unsafe-eval");
  });

  it("upgrades insecure requests over HTTPS and loosens only what next dev needs", () => {
    expect(
      directives(buildCsp({ nonce: "n", dev: false, https: true })).has(
        "upgrade-insecure-requests",
      ),
    ).toBe(true);
    const dev = directives(buildCsp({ nonce: "n", dev: true, https: false }));
    expect(dev.get("script-src")).toContain("'unsafe-eval'");
    expect(dev.get("style-src")).toContain("'unsafe-inline'");
  });

  it("lets only the code editor pages add <style> elements without the nonce", () => {
    const strict = directives(buildCsp({ nonce: "abc", dev: false, https: false }));
    expect(strict.get("style-src-elem")).toEqual(["'self'", "'nonce-abc'"]);
    const editor = directives(
      buildCsp({ nonce: "abc", dev: false, https: false, editorStyles: true }),
    );
    expect(editor.get("style-src-elem")).toEqual(["'self'", "'unsafe-inline'"]);
    // Scripts, style attributes and the fallback style-src do not change.
    for (const name of ["script-src", "style-src", "style-src-attr", "worker-src"]) {
      expect(editor.get(name)).toEqual(strict.get(name));
    }
    expect(EDITOR_PATH.test("/atlas-team/p/prj_7f3a/definitions")).toBe(true);
    expect(EDITOR_PATH.test("/atlas-team/p/prj_7f3a/definitions/")).toBe(true);
    expect(EDITOR_PATH.test("/atlas-team/p/prj_7f3a/scans/scan_12/files")).toBe(true);
    for (const path of [
      "/atlas-team/p/prj_7f3a",
      "/atlas-team/p/prj_7f3a/definitions/x",
      "/atlas-team/definitions",
      "/a/p/b/definitionsx",
      "/a/p/b/scans/scan_12",
      "/a/p/b/scans/files",
      "/a/p/b/scans/x/y/files",
      "/a/p/b/scans/x/filesx",
    ]) {
      expect(EDITOR_PATH.test(path)).toBe(false);
    }
  });

  it("nonces are 128-bit base64 and differ per call", () => {
    const a = newNonce();
    expect(a).toMatch(/^[A-Za-z0-9+/]{22}==$/);
    expect(newNonce()).not.toBe(a);
  });

  it("detects HTTPS directly or from the forwarding proxy", () => {
    expect(isHttps("https:", null)).toBe(true);
    expect(isHttps("http:", "https")).toBe(true);
    expect(isHttps("http:", "HTTPS, http")).toBe(true);
    expect(isHttps("http:", "http")).toBe(false);
    expect(isHttps("http:", null)).toBe(false);
  });

  it("static headers cover nosniff, referrer policy and permissions policy", () => {
    const h = new Map(STATIC_HEADERS.map((x) => [x.key, x.value]));
    expect(h.get("X-Content-Type-Options")).toBe("nosniff");
    expect(h.get("Referrer-Policy")).toBe("strict-origin-when-cross-origin");
    expect(h.get("Permissions-Policy")).toContain("camera=()");
    expect(h.get("X-Frame-Options")).toBe("DENY");
  });
});

describe("proxy", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("response has CSP with nonce, and the nonce goes to Next.js on the request", () => {
    const res = proxy(new NextRequest("http://sw.test/atlas-team/projects"));
    const csp = res.headers.get("Content-Security-Policy") ?? "";
    const nonce = /'nonce-([^']+)'/.exec(csp)?.[1];
    expect(nonce).toBeTruthy();
    expect(res.headers.get("x-middleware-request-x-nonce")).toBe(nonce);
    expect(res.headers.get("x-middleware-request-content-security-policy")).toBe(csp);
    expect(res.headers.get("Strict-Transport-Security")).toBeNull();
  });

  it("allows inline <style> elements on the code editor pages only", () => {
    const elem = (path: string) =>
      directives(
        proxy(new NextRequest(`http://sw.test${path}`)).headers.get("Content-Security-Policy") ??
          "",
      ).get("style-src-elem");
    expect(elem("/atlas-team/p/prj_7f3a/definitions")).toContain("'unsafe-inline'");
    expect(elem("/atlas-team/p/prj_7f3a/scans/scan_12/files")).toContain("'unsafe-inline'");
    expect(elem("/atlas-team/p/prj_7f3a")).not.toContain("'unsafe-inline'");
    expect(elem("/atlas-team/p/prj_7f3a/scans/scan_12")).not.toContain("'unsafe-inline'");
  });

  it("sends HSTS only when served over HTTPS", () => {
    const res = proxy(new NextRequest("https://sw.test/sign-in"));
    expect(res.headers.get("Strict-Transport-Security")).toMatch(/max-age=\d+/);
    const behind = proxy(
      new NextRequest("http://sw.test/sign-in", { headers: { "x-forwarded-proto": "https" } }),
    );
    expect(behind.headers.get("Strict-Transport-Security")).toMatch(/max-age=/);
  });

  it("sends a browser without a session to sign-in, with the CSP on the redirect", () => {
    vi.stubEnv("NEXT_PUBLIC_STACKWEIGHT_MOCK", "0");
    const res = proxy(new NextRequest("http://sw.test/atlas-team/p/x/benchmarks?tab=1"));
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe(
      "http://sw.test/sign-in?next=%2Fatlas-team%2Fp%2Fx%2Fbenchmarks%3Ftab%3D1",
    );
    expect(res.headers.get("Content-Security-Policy")).toContain("frame-ancestors 'none'");
  });

  it("lets sign-in, the TOTP step and invitations through without a session", () => {
    vi.stubEnv("NEXT_PUBLIC_STACKWEIGHT_MOCK", "0");
    for (const path of ["/sign-in", "/sign-in/totp", "/invite/tok_1"]) {
      expect(proxy(new NextRequest(`http://sw.test${path}`)).status).toBe(200);
    }
    const signedIn = new NextRequest("http://sw.test/admin", {
      headers: { cookie: "sw_session=x" },
    });
    expect(proxy(signedIn).status).toBe(200);
    expect(proxy(new NextRequest("http://sw.test/sign-inx")).status).toBe(307);
  });
});
