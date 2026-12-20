import { describe, expect, it, vi } from "vitest";
import { createApiClient, CSRF_HEADER, readCookie, toProblem, unwrap } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { fakeServer, SESSION } from "./fake-server";

const BASE = "http://stackweight.test";
const COOKIES = "theme=dark; sw_csrf=abc%3D123; other=1";

describe("readCookie", () => {
  it("finds one cookie and decodes it", () => {
    expect(readCookie(COOKIES, "sw_csrf")).toBe("abc=123");
    expect(readCookie(COOKIES, "missing")).toBeNull();
    expect(readCookie("", "sw_csrf")).toBeNull();
  });
});

describe("toProblem", () => {
  it("keeps a problem document from the server", () => {
    const p = toProblem(409, { title: "Conflict", status: 409, detail: "Taken.", code: "x" });
    expect(p).toMatchObject({
      type: "about:blank",
      title: "Conflict",
      detail: "Taken.",
      code: "x",
    });
  });

  it("writes a sentence for a body that is not a problem", () => {
    expect(toProblem(502, "<html>").detail).toMatch(/could not complete the request/);
    expect(toProblem(418, null)).toMatchObject({ status: 418, title: "HTTP 418" });
  });
});

describe("createApiClient", () => {
  it("sends the CSRF cookie in the header on unsafe requests only", async () => {
    const server = fakeServer({
      "GET /api/v1/orgs": { body: [] },
      "POST /api/v1/auth/logout": { status: 204 },
    });
    const client = createApiClient({ baseUrl: BASE, fetch: server.fetch, cookies: () => COOKIES });
    await unwrap(client.GET("/api/v1/orgs"));
    await unwrap(client.POST("/api/v1/auth/logout"));
    expect(server.requests[0]?.headers.get(CSRF_HEADER)).toBeNull();
    expect(server.requests[1]?.headers.get(CSRF_HEADER)).toBe("abc=123");
  });

  it("sends no CSRF header when there is no cookie", async () => {
    const server = fakeServer({ "POST /api/v1/auth/login": { body: SESSION } });
    const client = createApiClient({ baseUrl: BASE, fetch: server.fetch, cookies: () => "" });
    await unwrap(client.POST("/api/v1/auth/login", { body: { email: "a@b.c", password: "x" } }));
    expect(server.requests[0]?.headers.has(CSRF_HEADER)).toBe(false);
  });

  it("reports a 401 on a signed-in endpoint, but not on sign-in or invitation endpoints", async () => {
    const unauthorised = { status: 401, body: { title: "Unauthorized", status: 401 } };
    const server = fakeServer({
      "GET /api/v1/orgs": unauthorised,
      "GET /api/v1/auth/me": unauthorised,
      "POST /api/v1/auth/login": unauthorised,
      "POST /api/v1/auth/mfa/totp/verify": unauthorised,
      "POST /api/v1/invites/t0k/accept": unauthorised,
    });
    const onUnauthorized = vi.fn();
    const client = createApiClient({ baseUrl: BASE, fetch: server.fetch, onUnauthorized });
    await expect(unwrap(client.GET("/api/v1/auth/me"))).rejects.toBeInstanceOf(ApiError);
    await expect(
      unwrap(client.POST("/api/v1/auth/login", { body: { email: "a@b.c", password: "x" } })),
    ).rejects.toBeInstanceOf(ApiError);
    await expect(
      unwrap(client.POST("/api/v1/auth/mfa/totp/verify", { body: { code: "123456" } })),
    ).rejects.toBeInstanceOf(ApiError);
    await expect(
      unwrap(client.POST("/api/v1/invites/{token}/accept", { params: { path: { token: "t0k" } } })),
    ).rejects.toBeInstanceOf(ApiError);
    expect(onUnauthorized).not.toHaveBeenCalled();
    await expect(unwrap(client.GET("/api/v1/orgs"))).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });
});

describe("unwrap", () => {
  it("throws ApiError with the server's detail and code", async () => {
    const server = fakeServer({
      "POST /api/v1/orgs": {
        status: 409,
        body: { title: "Conflict", status: 409, detail: "That slug is taken.", code: "slug_taken" },
      },
    });
    const client = createApiClient({ baseUrl: BASE, fetch: server.fetch });
    const error = await unwrap(
      client.POST("/api/v1/orgs", { body: { name: "A", slug: "a" } }),
    ).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 409,
      message: "That slug is taken.",
      code: "slug_taken",
    });
  });

  it("turns a failed fetch into a network error with status 0", async () => {
    const client = createApiClient({
      baseUrl: BASE,
      fetch: () => Promise.reject(new TypeError("Failed to fetch")),
    });
    await expect(unwrap(client.GET("/api/v1/orgs"))).rejects.toMatchObject({
      status: 0,
      message: expect.stringContaining("did not answer") as unknown,
    });
  });

  it("returns undefined for a 204", async () => {
    const server = fakeServer({ "POST /api/v1/auth/logout": { status: 204 } });
    const client = createApiClient({ baseUrl: BASE, fetch: server.fetch });
    await expect(unwrap(client.POST("/api/v1/auth/logout"))).resolves.toBeUndefined();
  });
});
