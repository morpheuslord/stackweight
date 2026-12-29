/**
 * The platforms a stack can use, as the server names them (packages/core providers.py):
 * their names, what sort of platform each is, and the resource types that belong to it.
 */
import type { Schema } from "./api/paths";

export type ProviderName = Schema<"ProviderName">;
/** The providers whose prices the server downloads. */
export type PricedProvider = Schema<"PricedProvider">;
export type PlatformKind = "cloud" | "edge" | "hosting" | "data" | "access" | "cluster" | "outside";

interface Platform {
  label: string;
  kind: PlatformKind;
  /** Resource type prefixes, as in Terraform. */
  prefixes: string[];
}

export const PLATFORMS: Record<ProviderName, Platform> = {
  aws: { label: "AWS", kind: "cloud", prefixes: ["aws_"] },
  azure: { label: "Azure", kind: "cloud", prefixes: ["azurerm_", "azapi_"] },
  gcp: { label: "Google Cloud", kind: "cloud", prefixes: ["google_"] },
  cloudflare: { label: "Cloudflare", kind: "edge", prefixes: ["cloudflare_"] },
  vercel: { label: "Vercel", kind: "hosting", prefixes: ["vercel_"] },
  netlify: { label: "Netlify", kind: "hosting", prefixes: ["netlify_"] },
  supabase: { label: "Supabase", kind: "data", prefixes: ["supabase_"] },
  neon: { label: "Neon", kind: "data", prefixes: ["neon_"] },
  mongodbatlas: { label: "MongoDB Atlas", kind: "data", prefixes: ["mongodbatlas_"] },
  upstash: { label: "Upstash", kind: "data", prefixes: ["upstash_"] },
  rediscloud: { label: "Redis Cloud", kind: "data", prefixes: ["rediscloud_"] },
  snowflake: { label: "Snowflake", kind: "data", prefixes: ["snowflake_"] },
  databricks: { label: "Databricks", kind: "data", prefixes: ["databricks_"] },
  twingate: { label: "Twingate", kind: "access", prefixes: ["twingate_"] },
  tailscale: { label: "Tailscale", kind: "access", prefixes: ["tailscale_"] },
  kubernetes: {
    label: "Kubernetes",
    kind: "cluster",
    prefixes: ["kubernetes_", "helm_", "kubectl_"],
  },
  outside: { label: "Outside services", kind: "outside", prefixes: ["outside_"] },
};

export const PROVIDER_NAMES = Object.keys(PLATFORMS) as ProviderName[];

/** Providers with prices to download, clouds first. */
export const PRICED_PROVIDERS: PricedProvider[] = [
  "aws",
  "azure",
  "gcp",
  "cloudflare",
  "vercel",
  "netlify",
  "supabase",
  "neon",
  "mongodbatlas",
  "upstash",
  "twingate",
  "tailscale",
];

export function isPriced(provider: string | null | undefined): provider is PricedProvider {
  return (PRICED_PROVIDERS as string[]).includes(provider ?? "");
}

/** The name people see for a provider; the name itself when it is not known. */
export function providerLabel(provider: string): string {
  return (PLATFORMS as Record<string, Platform | undefined>)[provider]?.label ?? provider;
}

/** The provider a resource type belongs to, from its prefix. */
export function providerOfType(type: string): ProviderName | null {
  return (
    PROVIDER_NAMES.find((name) => PLATFORMS[name].prefixes.some((p) => type.startsWith(p))) ?? null
  );
}

/** A resource type without its provider's prefix: `db_instance` for `aws_db_instance`. */
export function shortType(type: string): string {
  const provider = providerOfType(type);
  const prefix = provider && PLATFORMS[provider].prefixes.find((p) => type.startsWith(p));
  return prefix ? type.slice(prefix.length) : type;
}

/** The provider of a line item or resource, from its address (`module.x.aws_...`, `adjustment.aws`). */
export function providerOfAddress(address: string): ProviderName | null {
  if (address.startsWith("adjustment.")) {
    const name = address.slice("adjustment.".length);
    return name in PLATFORMS ? (name as ProviderName) : null;
  }
  if (address.startsWith("service.")) return "outside";
  // The place of a root comes before a colon: "infra/network.yaml:aws_vpc.Main".
  for (const part of address.split(/[.:]/)) {
    const found = providerOfType(part);
    if (found) return found;
  }
  return null;
}
