import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { prices, searchReady, type PriceProvider, type PriceSearch } from "../prices-source";

export const priceKeys = {
  library: ["prices", "library"] as const,
  coverage: (provider: string, snapshot: string) =>
    ["prices", "coverage", provider, snapshot] as const,
  search: (filter: PriceSearch) => ["prices", "search", filter] as const,
  rows: (provider: string, sku: string, snapshot: string) =>
    ["prices", "rows", provider, sku, snapshot] as const,
};

/** Every kept snapshot; polls while a pull runs so the page follows it. */
export function usePriceLibrary(enabled = true) {
  return useQuery({
    queryKey: priceKeys.library,
    queryFn: () => prices.library(),
    enabled,
    refetchInterval: (q) => (q.state.data?.providers.some((p) => p.running) ? 10_000 : false),
  });
}

export function usePriceCoverage(provider: PriceProvider, snapshotId?: string, enabled = true) {
  return useQuery({
    queryKey: priceKeys.coverage(provider, snapshotId ?? ""),
    queryFn: () => prices.coverage(provider, snapshotId),
    enabled,
    retry: false,
  });
}

export function usePriceSearch(filter: PriceSearch | null) {
  return useQuery({
    queryKey: priceKeys.search(filter ?? { provider: "aws" }),
    queryFn: () => prices.search(filter ?? { provider: "aws" }),
    enabled: Boolean(filter && searchReady(filter)),
    placeholderData: keepPreviousData,
    retry: false,
  });
}

/** The rows of one SKU; fetched only when asked for (a "Price used" detail opened). */
export function usePriceRows(
  provider: PriceProvider | null,
  sku: string | null,
  snapshotId: string | null,
  enabled: boolean,
) {
  return useQuery({
    queryKey: priceKeys.rows(provider ?? "", sku ?? "", snapshotId ?? ""),
    queryFn: () => prices.rows(provider ?? "aws", sku ?? "", snapshotId ?? undefined),
    enabled: enabled && Boolean(provider && sku),
    staleTime: 10 * 60_000,
    retry: false,
  });
}
