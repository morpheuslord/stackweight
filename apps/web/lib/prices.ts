import type { Provider, ProviderStatus } from "./api/admin-source";

const NAMES: Record<Provider, string> = { aws: "AWS", azure: "Azure", gcp: "Google Cloud" };

/**
 * A sentence when some provider has no prices yet because its first download is running,
 * so an "Unknown" total reads as temporary. Null when every provider that is downloading
 * already has prices to answer from.
 */
export function downloadingNote(status: ProviderStatus[] | undefined): string | null {
  const names = (status ?? [])
    .filter((s) => s.active === null && s.latest?.status === "building")
    .map((s) => NAMES[s.provider]);
  if (!names.length) return null;
  const who =
    names.length === 1 ? names[0] : `${names.slice(0, -1).join(", ")} and ${names.at(-1) ?? ""}`;
  return `${who ?? ""} prices are still downloading. The totals update by themselves when they finish.`;
}
