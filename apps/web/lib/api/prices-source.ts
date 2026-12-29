/**
 * The price library: `GET /pricing/library`, `GET /pricing/coverage` and
 * `GET /pricing/search` for instance administrators, and `GET /pricing/rows/{provider}/{sku}`
 * for everyone signed in (a line item's "Price used").
 */
import { MOCK_MODE } from "../env";
import { MOCK_PRICE_ROWS, MOCK_SNAPSHOTS, mockCoverage, mockLibrary } from "../mocks/prices";
import { unwrap, type ApiClient } from "./client";
import { delay, problem } from "./mock-account";
import { providerLabel, type PricedProvider } from "../providers";
import type { Schema } from "./paths";
import { sideClient } from "./side-client";

export type PriceLibrary = Schema<"LibraryOut">;
export type ProviderLibrary = Schema<"ProviderLibraryOut">;
export type PriceSnapshotDetail = Schema<"SnapshotDetailOut">;
export type PriceCoverage = Schema<"CoverageOut">;
export type PriceRow = Schema<"PriceRowOut">;
export type PriceSearchPage = Schema<"PriceSearchOut">;
export type PriceRows = Schema<"PriceRowsOut">;
export type PriceTerm = PriceRow["term"];
export type PriceProvider = PricedProvider;

export interface PriceSearch {
  provider: PriceProvider;
  snapshot_id?: string;
  service?: string;
  region?: string;
  sku?: string;
  q?: string;
  term?: PriceTerm;
  limit?: number;
  cursor?: string;
}

export interface PricesSource {
  library(): Promise<PriceLibrary>;
  coverage(provider: PriceProvider, snapshotId?: string): Promise<PriceCoverage>;
  search(filter: PriceSearch): Promise<PriceSearchPage>;
  rows(provider: PriceProvider, sku: string, snapshotId?: string): Promise<PriceRows>;
}

/** Drop empty filters, so the query string carries only what was chosen. */
export function searchQuery(filter: PriceSearch): PriceSearch {
  return Object.fromEntries(
    Object.entries(filter).filter(([, v]) => v !== undefined && v !== null && v !== ""),
  ) as unknown as PriceSearch;
}

/** Whether a search names enough to run: a service, a region or a SKU besides the provider. */
export function searchReady(filter: PriceSearch): boolean {
  return Boolean(filter.service?.trim() || filter.region?.trim() || filter.sku?.trim());
}

export function createHttpPricesSource(base: () => ApiClient): PricesSource {
  return {
    library: () => unwrap(base().GET("/api/v1/pricing/library")),
    coverage: (provider, snapshotId) =>
      unwrap(
        base().GET("/api/v1/pricing/coverage", {
          params: { query: { provider, ...(snapshotId ? { snapshot_id: snapshotId } : {}) } },
        }),
      ),
    search: (filter) =>
      unwrap(base().GET("/api/v1/pricing/search", { params: { query: searchQuery(filter) } })),
    rows: (provider, sku, snapshotId) =>
      unwrap(
        base().GET("/api/v1/pricing/rows/{provider}/{sku}", {
          params: {
            path: { provider, sku },
            query: snapshotId ? { snapshot_id: snapshotId } : {},
          },
        }),
      ),
  };
}

const snapshotOf = (provider: PriceProvider) =>
  mockLibrary().providers.find((p) => p.provider === provider)?.active?.id ?? MOCK_SNAPSHOTS.aws;

/** The cursor mock mode hands out: the index of the next row, as text. */
function mockSearch(filter: PriceSearch): PriceSearchPage {
  if (!searchReady(filter))
    throw problem(
      422,
      "Unprocessable",
      "Choose a service or a region, or give a SKU, as well as the provider. A search across every price of a provider takes too long.",
      "search_too_broad",
    );
  const q = filter.q?.trim().toLowerCase();
  const found = MOCK_PRICE_ROWS.filter(
    (r) =>
      r.provider === filter.provider &&
      (!filter.service || r.service === filter.service) &&
      (!filter.region || r.region === filter.region) &&
      (!filter.sku || r.sku === filter.sku) &&
      (!filter.term || r.term === filter.term) &&
      (!q ||
        r.sku.toLowerCase().includes(q) ||
        JSON.stringify(r.attributes).toLowerCase().includes(q)),
  ).sort((a, b) => (a.sku === b.sku ? a.id.localeCompare(b.id) : a.sku.localeCompare(b.sku)));
  const start = filter.cursor ? Number(filter.cursor) || 0 : 0;
  const size = Math.min(Math.max(filter.limit ?? 50, 1), 100);
  const page = found.slice(start, start + size);
  return {
    snapshot_id: filter.snapshot_id ?? snapshotOf(filter.provider),
    rows: page,
    next_cursor: start + size < found.length ? String(start + size) : null,
    elapsed_ms: 4,
  };
}

export function createMockPricesSource(): PricesSource {
  return {
    library: () => delay(mockLibrary()),
    coverage: (provider) => {
      const found = mockCoverage(provider);
      return found
        ? delay(found)
        : Promise.reject(
            problem(404, "Not Found", `There are no active ${providerLabel(provider)} prices yet.`),
          );
    },
    search: async (filter) => {
      await delay(null);
      return mockSearch(filter);
    },
    rows: (provider, sku) => {
      const rows = MOCK_PRICE_ROWS.filter((r) => r.provider === provider && r.sku === sku);
      const library = mockLibrary().providers.find((p) => p.provider === provider);
      const active = library?.active;
      if (!rows.length || !active)
        return Promise.reject(
          problem(
            404,
            "Not Found",
            "That SKU is not in this snapshot. A newer download may have replaced it.",
            "price_not_found",
          ),
        );
      const {
        origin: _o,
        finished_at: _f,
        failure: _x,
        stalled: _s,
        forced: _g,
        services: _v,
        problems: _p,
        kept_rows: _k,
        service_prices: _y,
        estimated_bytes: _e,
        ...snapshot
      } = active;
      return delay({ snapshot, rows });
    },
  };
}

export const prices: PricesSource = MOCK_MODE
  ? createMockPricesSource()
  : createHttpPricesSource(sideClient);
