/**
 * The photo shop of packages/core/tests/fixtures/systems, as the live history tests change it
 * scan by scan: a base, a function, an archive on another cloud and a staging copy.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { zip } from "../../zip";

const SHOP = join(
  import.meta.dirname,
  "../../../../../packages/core/tests/fixtures/systems/photo_shop",
);

export type Part = "infra" | "photos" | "archive" | "staging";
export const WHOLE: Part[] = ["infra", "photos", "archive", "staging"];

export interface ShopEdits {
  /** API servers in the base; two as it comes. */
  servers?: number;
  /** Gigabytes of the base's database; 100 as it comes. */
  disk?: number;
  /** Declares the base's bucket in the photos folder too. */
  overlap?: boolean;
}

const change = (text: string, from: string, to: string): string => {
  if (!text.includes(from)) throw new Error(`the photo shop has no "${from}" any more`);
  return text.replace(from, to);
};

function source(part: Part, edits: ShopEdits): string {
  let text = readFileSync(join(SHOP, part, "main.tf"), "utf8");
  if (part === "infra" && edits.servers)
    text = change(text, "count         = 2", `count         = ${String(edits.servers)}`);
  if (part === "infra" && edits.disk)
    text = change(text, "allocated_storage = 100", `allocated_storage = ${String(edits.disk)}`);
  if (part === "photos" && edits.overlap)
    text += '\nresource "aws_s3_bucket" "media" {\n  bucket = "shop-media"\n}\n';
  return text;
}

/** A zip of some folders of the shop. */
export function shopArchive(parts: Part[], edits: ShopEdits = {}): Buffer {
  return zip(
    parts.map((p) => ({ name: `${p}/main.tf`, data: Buffer.from(source(p, edits), "utf8") })),
  );
}

/** What its users do, with another number of users when one is given. */
export function shopLoad(users = 200_000): string {
  return change(
    readFileSync(join(SHOP, "load.yaml"), "utf8"),
    "users: {kind: count, value: 200000, unit: users}",
    `users: {kind: count, value: ${String(users)}, unit: users}`,
  );
}
