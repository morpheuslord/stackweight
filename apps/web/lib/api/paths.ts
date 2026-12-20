/**
 * The one import site for the server's generated OpenAPI types. lib/api/schema.d.ts is
 * written by `pnpm gen:api` from lib/api/openapi.json; `pnpm check:api` fails when it is stale.
 */
export type { components, operations, paths } from "./schema";

import type { components } from "./schema";

/** A schema from the server's OpenAPI document, by name. */
export type Schema<Name extends keyof components["schemas"]> = components["schemas"][Name];
