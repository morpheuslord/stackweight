/** Helpers for the opt-in tests against a running server (STACKWEIGHT_LIVE_API). */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { createApiClient } from "@/lib/api/client";
import { createHttpSource } from "@/lib/api/http-source";
import type { UploadTransport } from "@/lib/api/http-workspace";
import { zip } from "./zip";

export const BASE = process.env.STACKWEIGHT_LIVE_API ?? "";
export const ADMIN_EMAIL = process.env.STACKWEIGHT_LIVE_EMAIL ?? "admin@example.com";
export const ADMIN_PASSWORD =
  process.env.STACKWEIGHT_LIVE_PASSWORD ?? "correct horse battery staple";
const STACK = join(
  import.meta.dirname,
  "../../../packages/core/tests/fixtures/stacks/terraform/aws_dating_app",
);

/** The Terraform fixture stack as a zip file. */
export function stackArchive(): File {
  const files = readdirSync(STACK)
    .filter((n) => n.endsWith(".tf") || n.endsWith(".tfvars"))
    .map((name) => ({ name, data: readFileSync(join(STACK, name)) }));
  return new File([new Uint8Array(zip(files))], "stack.zip", { type: "application/zip" });
}

export function liveSession() {
  const jar = new Map<string, string>();
  const cookies = () => [...jar].map(([k, v]) => `${k}=${v}`).join("; ");
  const fetchFn = async (req: Request) => {
    const headers = new Headers(req.headers);
    if (jar.size) headers.set("cookie", cookies());
    const res = await fetch(new Request(req, { headers }));
    for (const c of res.headers.getSetCookie()) {
      const [pair] = c.split(";");
      const [k, ...v] = (pair ?? "").split("=");
      if (k) jar.set(k, v.join("=").replace(/^"|"$/g, ""));
    }
    return res;
  };
  const upload: UploadTransport = async (url, file, headers, onBytes) => {
    const res = await fetchFn(new Request(url, { method: "POST", headers, body: file }));
    onBytes(file.size);
    return { status: res.status, body: (await res.json()) as unknown };
  };
  const client = createApiClient({ baseUrl: BASE, fetch: fetchFn, cookies });
  return createHttpSource(client, { baseUrl: BASE, fetch: fetchFn, upload, cookies });
}
