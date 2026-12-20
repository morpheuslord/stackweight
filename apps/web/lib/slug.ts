/** The slug rule the server enforces: lower-case letters, digits and inner hyphens, 1 to 64. */
export const SLUG_PATTERN = /^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$/;

export const SLUG_HINT =
  "Lower-case letters, digits and hyphens, starting and ending with a letter or digit.";

/** Suggests a slug from a name: "Atlas Team" becomes "atlas-team". */
export function slugify(name: string): string {
  return name
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64)
    .replace(/-+$/, "");
}
