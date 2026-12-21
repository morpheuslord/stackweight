/** Helpers for the opt-in tests against a running server (STACKWEIGHT_LIVE_API). */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { crc32 } from "node:zlib";
import { createApiClient } from "@/lib/api/client";
import { createHttpSource } from "@/lib/api/http-source";
import type { UploadTransport } from "@/lib/api/http-workspace";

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

/** A zip archive with the files stored uncompressed, enough for the server's extractor. */
export function zip(files: { name: string; data: Buffer }[]): Buffer {
  const locals: Buffer[] = [];
  const centrals: Buffer[] = [];
  let offset = 0;
  for (const f of files) {
    const name = Buffer.from(f.name);
    const crc = crc32(f.data);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(f.data.length, 18);
    local.writeUInt32LE(f.data.length, 22);
    local.writeUInt16LE(name.length, 26);
    locals.push(local, name, f.data);
    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(f.data.length, 20);
    central.writeUInt32LE(f.data.length, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt32LE(offset, 42);
    centrals.push(central, name);
    offset += 30 + name.length + f.data.length;
  }
  const dir = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(files.length, 8);
  end.writeUInt16LE(files.length, 10);
  end.writeUInt32LE(dir.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, dir, end]);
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
