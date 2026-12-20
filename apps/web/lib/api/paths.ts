/**
 * The one import site for the server's generated OpenAPI types. Today they come from the
 * interim export in schema.interim.d.ts. When the server's OpenAPI export lands, change the
 * line below to `./schema` (the `gen:api` output) and delete the interim file.
 */
export type { components, operations, paths } from "./schema.interim";

import type { components } from "./schema.interim";

/** A schema from the server's OpenAPI document, by name. */
export type Schema<Name extends keyof components["schemas"]> = components["schemas"][Name];
