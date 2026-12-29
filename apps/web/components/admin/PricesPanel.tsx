"use client";

import { useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Search } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Input, Select } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import { Tabs, panelId, tabId } from "@/components/ui/Tabs";
import { ScrollBox } from "@/components/ui/ScrollBox";
import { useRefreshPricing } from "@/lib/api/hooks/admin";
import { usePriceCoverage, usePriceLibrary, usePriceSearch } from "@/lib/api/hooks/prices";
import {
  searchReady,
  type PriceCoverage,
  type PriceProvider,
  type PriceRow,
  type PriceSearch,
  type PriceSnapshotDetail,
  type PriceTerm,
  type ProviderLibrary,
} from "@/lib/api/prices-source";
import { ago } from "@/lib/format";
import { now } from "@/lib/now";
import { PLATFORMS, PRICED_PROVIDERS, providerLabel } from "@/lib/providers";
import { AllOwnPrices } from "@/components/prices/OwnPrices";
import { PlatformPulls } from "./PlatformPulls";
import { State, providerState } from "./PriceState";
import { ImportSnapshotForm, RefreshForm } from "./PricingPanel";

const TERMS: { id: PriceTerm; label: string }[] = [
  { id: "on_demand", label: "On demand" },
  { id: "reserved", label: "Reserved" },
  { id: "savings_plan", label: "Savings plan" },
  { id: "spot", label: "Spot" },
];

const n = new Intl.NumberFormat("en-US");

/** Bytes in the largest unit that keeps the number at or above 1. */
export function bytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return "unknown";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = value;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toLocaleString("en-US", { maximumFractionDigits: v >= 100 || i === 0 ? 0 : 1 })} ${units[i] ?? "B"}`;
}

/** A price per unit with every significant digit a price list gives, up to ten. */
export function unitPrice(usd: string): string {
  const v = Number(usd);
  if (!Number.isFinite(v)) return usd;
  return `$${v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 10 })}`;
}

function tierText(row: Pick<PriceRow, "tier_start" | "tier_end" | "unit">): string | null {
  const start = row.tier_start === null ? 0 : Number(row.tier_start);
  const end = row.tier_end === null ? null : Number(row.tier_end);
  if (start === 0 && end === null) return null;
  const f = (x: number) => x.toLocaleString("en-US", { maximumFractionDigits: 2 });
  return end === null ? `over ${f(start)} ${row.unit}` : `${f(start)} to ${f(end)} ${row.unit}`;
}

function utc(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", {
    timeZone: "UTC",
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function local(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZoneName: "short",
  });
}

const short = (id: string) => id.slice(0, 8);

/** One provider: the snapshot prices come from, a pull in progress, and Pull now. */
function ProviderPulls({ p, onPull }: { p: ProviderLibrary; onPull: (p: PriceProvider) => void }) {
  const name = providerLabel(p.provider);
  const refresh = useRefreshPricing();
  const client = useQueryClient();
  const active = p.active;
  const newest = p.snapshots[0];
  const failed = newest?.status === "failed" ? newest : null;
  const pull = () => {
    refresh.mutate(
      { providers: [p.provider], force: false },
      {
        onSuccess: () => {
          void client.invalidateQueries({ queryKey: ["prices"] });
          onPull(p.provider);
        },
      },
    );
  };
  return (
    <article
      aria-label={`${name} prices`}
      className="relative flex flex-col gap-3 overflow-hidden rounded-panel border border-line bg-surface p-5"
    >
      <span aria-hidden className="absolute inset-x-0 top-0 h-1 canvas-grid" />
      <header className="flex items-baseline justify-between gap-3">
        <h3 className="type-heading text-h3 text-ink">{name}</h3>
        <State status={providerState(p)} />
      </header>
      {active ? (
        <>
          <div>
            <span className="type-figure block text-display leading-none text-ink">
              {n.format(active.row_count)}
            </span>
            <span className="text-caption text-ink-3">price rows in the active snapshot</span>
          </div>
          <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 border-t border-line pt-3 text-caption">
            <dt className="text-ink-3">Pulled</dt>
            <dd className="text-ink">
              <time dateTime={active.activated_at ?? active.started_at}>
                {utc(active.activated_at ?? active.started_at)} UTC
              </time>{" "}
              <span className="text-ink-3">
                ({ago(active.activated_at ?? active.started_at, now())})
              </span>
            </dd>
            <dt className="text-ink-3">Source</dt>
            <dd className="text-ink">{active.origin}</dd>
            <dt className="text-ink-3">Snapshot</dt>
            <dd className="font-mono text-ink" title={active.id}>
              {short(active.id)}
            </dd>
            <dt className="text-ink-3">Services</dt>
            <dd className="text-ink">{n.format(active.services)}</dd>
            <dt className="text-ink-3">Disk</dt>
            <dd className="text-ink">
              about {bytes(p.estimated_bytes)}{" "}
              <span className="text-ink-3">with {p.snapshots.length} kept</span>
            </dd>
            <dt className="text-ink-3">Regions</dt>
            <dd className="text-ink">
              {p.regions_limit ? `only ${p.regions_limit.join(", ")}` : "every region"}
            </dd>
            <dt className="text-ink-3">Schedule</dt>
            <dd className="text-ink">
              {p.schedule?.next_runs[0]
                ? `next on ${utc(p.schedule.next_runs[0])} UTC`
                : "only on demand"}
            </dd>
          </dl>
          <OlderPrices services={active.service_prices} />
        </>
      ) : (
        <p className="text-caption text-ink-2">
          {p.running
            ? `Pulling the first ${name} prices. Estimates show ${name} prices as unknown until it finishes, then update by themselves.`
            : `No active snapshot. Estimates show ${name} prices as unknown until a pull or an import finishes.`}
        </p>
      )}
      {p.not_configured ? <Note>{p.not_configured}</Note> : null}
      {p.running ? (
        <div
          role="status"
          className="rounded-node border border-dashed border-line-strong bg-surface-2 px-3 py-2 text-caption text-ink-2"
        >
          <p className="font-medium text-ink">
            Pulling from the {p.source}, started {ago(p.running.started_at, now())}.
          </p>
          <p className="mt-1">
            The worker does not report how far it has got. This page checks again every 10 seconds;
            the new prices replace the active ones only when the whole pull passes the row count
            check.
          </p>
          {p.running.stalled ? (
            <p className="mt-1 font-medium text-band-high">
              It has run for more than six hours, so the worker has likely stopped. The pricing
              worker log says why; the scheduler starts a new pull at the next run.
            </p>
          ) : null}
        </div>
      ) : null}
      {failed ? (
        <div className="rounded-node border border-band-high bg-band-high-weak px-3 py-2 text-caption">
          <p className="flex items-center justify-between gap-2">
            <span className="text-ink-2">Last pull, {ago(failed.started_at, now())}</span>
            <State status="failed" />
          </p>
          <p className="mt-1 text-ink-2">{failed.failure}</p>
          {active ? <p className="mt-1 text-ink-2">The active snapshot stays in use.</p> : null}
        </div>
      ) : null}
      <div className="mt-auto flex flex-wrap items-center gap-3 pt-1">
        <Button
          size="sm"
          onClick={pull}
          pending={refresh.isPending}
          disabled={Boolean(p.running) || !p.configured}
          aria-label={`Pull now: ${name} prices`}
        >
          <RefreshCw aria-hidden size={13} />
          Pull now
        </Button>
        {refresh.isSuccess ? (
          <span role="status" className="text-caption text-band-low">
            Queued on the pricing worker.
          </span>
        ) : null}
      </div>
      <ErrorNote error={refresh.error} />
    </article>
  );
}

/** Services whose prices are older than the snapshot, because the last pull could not read them. */
export function OlderPrices({ services }: { services: PriceSnapshotDetail["service_prices"] }) {
  const behind = services.filter((s) => !["read", "unchanged"].includes(s.state));
  if (!behind.length) return null;
  return (
    <details className="text-caption">
      <summary className="cursor-pointer font-medium text-band-mid">
        {behind.length} {behind.length === 1 ? "service was" : "services were"} not read in full
      </summary>
      <ul className="mt-1 flex flex-col gap-1">
        {behind.map((s) => (
          <li key={s.service} className="break-words text-ink-3">
            <span className="text-ink">{s.service}</span>:{" "}
            {s.read_at
              ? `prices of ${utc(s.read_at)} UTC stay in use`
              : "no prices yet, so its costs show as unknown"}
            {s.why ? ` (${s.why})` : null}
          </li>
        ))}
      </ul>
    </details>
  );
}

function SnapshotsTable({ providers }: { providers: ProviderLibrary[] }) {
  const all: PriceSnapshotDetail[] = providers.flatMap((p) => p.snapshots);
  if (!all.length)
    return (
      <p className="text-caption text-ink-3">
        No snapshots yet. The scheduler pulls each provider when it first starts.
      </p>
    );
  return (
    <ScrollBox label="Kept price snapshots" className="rounded-panel border border-line bg-surface">
      <table className="w-full min-w-[820px] text-left text-caption">
        <caption className="sr-only">Kept price snapshots, newest first</caption>
        <thead>
          <tr className="border-b border-line text-micro text-ink-3">
            {["Provider", "Snapshot", "State", "Source", "Started (UTC)", "Rows", "Disk"].map(
              (h) => (
                <th key={h} scope="col" className="px-3 py-2.5 font-medium first:pl-4">
                  {h}
                </th>
              ),
            )}
          </tr>
        </thead>
        <tbody>
          {all.map((s) => (
            <tr key={s.id} className="border-t border-line align-top">
              <td className="px-3 py-2.5 pl-4 font-medium text-ink">{providerLabel(s.provider)}</td>
              <td className="px-3 py-2.5 font-mono text-ink-2" title={s.id}>
                {short(s.id)}
              </td>
              <td className="px-3 py-2.5">
                <State status={s.status} />
                {s.failure ? <span className="mt-0.5 block text-ink-3">{s.failure}</span> : null}
                {s.problems.length ? (
                  <span className="mt-0.5 block text-ink-3">
                    {s.service_prices.length
                      ? `${s.problems.length} not read in full`
                      : `${s.problems.length} ${s.problems.length === 1 ? "price" : "prices"} not found on the page`}
                  </span>
                ) : null}
                {s.forced ? (
                  <span className="mt-0.5 block text-ink-3">Row count check skipped</span>
                ) : null}
              </td>
              <td className="px-3 py-2.5 text-ink-2">{s.origin}</td>
              <td className="px-3 py-2.5 text-ink-2">
                <time dateTime={s.started_at}>{utc(s.started_at)}</time>
              </td>
              <td className="tnum px-3 py-2.5 text-ink">{n.format(s.row_count)}</td>
              <td className="tnum px-3 py-2.5 text-ink-2">
                {s.estimated_bytes === null ? "-" : `about ${bytes(s.estimated_bytes)}`}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </ScrollBox>
  );
}

function CountTable({
  caption,
  first,
  countLabel,
  items,
  total,
  limit,
  onSearch,
}: {
  caption: string;
  first: string;
  countLabel: string;
  items: PriceCoverage["services"];
  total: number;
  limit?: string[] | null;
  onSearch: (name: string) => void;
}) {
  const max = Math.max(1, ...items.map((i) => i.rows));
  return (
    <div className="max-h-[420px] overflow-auto rounded-panel border border-line bg-surface">
      <table className="w-full text-left text-caption">
        <caption className="sr-only">{caption}</caption>
        <thead className="sticky top-0 bg-surface">
          <tr className="border-b border-line text-micro text-ink-3">
            <th scope="col" className="px-4 py-2 font-medium">
              {first}
            </th>
            <th scope="col" className="px-3 py-2 text-right font-medium">
              Rows
            </th>
            <th scope="col" className="px-3 py-2 text-right font-medium">
              {countLabel}
            </th>
          </tr>
        </thead>
        <tbody>
          {items.map((i) => (
            <tr key={i.name} className="border-t border-line">
              <td className="px-4 py-1.5">
                <button
                  type="button"
                  className="text-left font-mono text-ink underline decoration-line-strong underline-offset-2 hover:decoration-ink"
                  onClick={() => {
                    onSearch(i.name);
                  }}
                  aria-label={`Search ${i.name} prices`}
                >
                  {i.name}
                </button>
                {limit?.includes(i.name) ? (
                  <span className="badge ml-2">in PRICING_REGIONS</span>
                ) : null}
                <span aria-hidden className="mt-1 block h-1 rounded-full bg-surface-3">
                  <span
                    className="block h-1 rounded-full bg-ink-3"
                    ref={(el) => {
                      if (el) el.style.width = `${String(Math.max(1, (i.rows / max) * 100))}%`;
                    }}
                  />
                </span>
              </td>
              <td className="tnum px-3 py-1.5 text-right text-ink">
                {n.format(i.rows)}
                <span className="block text-micro text-ink-3">
                  {total ? `${((i.rows / total) * 100).toFixed(1)}%` : ""}
                </span>
              </td>
              <td className="tnum px-3 py-1.5 text-right text-ink-2">{n.format(i.count)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CoverageSection({
  provider,
  setProvider,
  library,
  onSearch,
}: {
  provider: PriceProvider;
  setProvider: (p: PriceProvider) => void;
  library: ProviderLibrary | undefined;
  onSearch: (filter: Partial<PriceSearch>) => void;
}) {
  const coverage = usePriceCoverage(provider, undefined, Boolean(library?.active));
  const c = coverage.data;
  return (
    <Panel
      title="Coverage"
      description="What the active snapshot of each provider holds, by service and by region. Choose a name to search its prices."
    >
      <div className="flex flex-col gap-4">
        <Tabs
          idBase="coverage"
          label="Provider"
          items={PRICED_PROVIDERS.map((id) => ({ id, label: providerLabel(id) }))}
          value={provider}
          onChange={setProvider}
          variant="chips"
        />
        <div
          role="tabpanel"
          id={panelId("coverage", provider)}
          aria-labelledby={tabId("coverage", provider)}
          className="flex flex-col gap-4"
        >
          {!library?.active ? (
            <p className="text-caption text-ink-3">
              There are no active {providerLabel(provider)} prices yet, so there is nothing to show.
              Pull them, or import a snapshot file.
            </p>
          ) : (
            <QueryState query={coverage} what="coverage">
              {c ? (
                <>
                  <p className="text-caption text-ink-2">
                    {n.format(c.row_count)} rows in {n.format(c.services.length)} services and{" "}
                    {n.format(c.regions.length)} regions, about {bytes(c.estimated_bytes)} on disk
                    with their indexes.
                  </p>
                  {c.regions_limit ? (
                    <Note tone="warn">
                      PRICING_REGIONS limits the pull to {c.regions_limit.join(", ")}. Stacks in
                      other regions show their prices as unknown. Remove the setting to price every
                      region.
                      {c.missing_regions.length
                        ? ` No rows came back for ${c.missing_regions.join(", ")}; check the region names.`
                        : ""}
                    </Note>
                  ) : null}
                  <div className="grid gap-4 lg:grid-cols-2">
                    <CountTable
                      caption={`${providerLabel(provider)} services in the active snapshot`}
                      first="Service"
                      countLabel="Regions"
                      items={c.services}
                      total={c.row_count}
                      onSearch={(service) => {
                        onSearch({ provider, service });
                      }}
                    />
                    <CountTable
                      caption={`${providerLabel(provider)} regions in the active snapshot`}
                      first="Region"
                      countLabel="Services"
                      items={c.regions}
                      total={c.row_count}
                      limit={c.regions_limit}
                      onSearch={(region) => {
                        onSearch({ provider, region });
                      }}
                    />
                  </div>
                </>
              ) : null}
            </QueryState>
          )}
        </div>
      </div>
    </Panel>
  );
}

function ResultRow({ r }: { r: PriceRow }) {
  const tier = tierText(r);
  return (
    <tr className="border-t border-line align-top" data-testid="price-row">
      <td className="px-3 py-2.5 pl-4">
        <span className="block font-mono text-ink">{r.sku}</span>
        <span className="block text-ink-3">
          {r.service} · {r.region}
        </span>
      </td>
      <td className="max-w-[340px] px-3 py-2.5">
        <span className="block text-ink">{r.description ?? "No description"}</span>
        {r.usage_type ? (
          <span className="block font-mono text-micro text-ink-3">{r.usage_type}</span>
        ) : null}
        {Object.keys(r.key_attributes).length ? (
          <span className="mt-1 flex flex-wrap gap-1">
            {Object.entries(r.key_attributes)
              .filter(([k]) => k !== "usagetype" && k !== "usageType")
              .slice(0, 6)
              .map(([k, v]) => (
                <span key={k} className="badge" title={k}>
                  {v}
                </span>
              ))}
          </span>
        ) : null}
        <details className="mt-1">
          <summary className="cursor-pointer text-micro text-ink-3">All attributes</summary>
          <dl className="mt-1 grid grid-cols-[max-content_1fr] gap-x-3 font-mono text-micro">
            {Object.entries(r.attributes).map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-ink-3">{k}</dt>
                <dd className="break-all text-ink-2">{String(v)}</dd>
              </div>
            ))}
          </dl>
        </details>
      </td>
      <td className="tnum px-3 py-2.5 text-right text-ink">
        {unitPrice(r.usd_per_unit)}
        <span className="block text-ink-3">per {r.unit}</span>
      </td>
      <td className="px-3 py-2.5 text-ink-2">{tier ?? "flat"}</td>
      <td className="px-3 py-2.5 text-ink-2">
        {TERMS.find((t) => t.id === r.term)?.label ?? r.term}
      </td>
      <td className="px-3 py-2.5 text-ink-2">
        {r.effective_from ? (
          <time dateTime={r.effective_from}>{r.effective_from.slice(0, 10)}</time>
        ) : (
          "-"
        )}
      </td>
    </tr>
  );
}

const EMPTY: PriceSearch = { provider: "aws" };

/** The search form and its result pages. `initial` comes from a "Price used" link. */
function SearchSection({
  initial,
  library,
}: {
  initial: PriceSearch | null;
  library: ProviderLibrary[];
}) {
  const [draft, setDraft] = useState<PriceSearch>(initial ?? EMPTY);
  const [filter, setFilter] = useState<PriceSearch | null>(initial);
  const [cursors, setCursors] = useState<string[]>([]);
  const coverage = usePriceCoverage(
    draft.provider,
    undefined,
    Boolean(library.find((p) => p.provider === draft.provider)?.active),
  );
  const page = { ...(filter ?? EMPTY), cursor: cursors.at(-1) };
  const search = usePriceSearch(filter ? page : null);
  const ready = searchReady(draft);
  const set = (change: Partial<PriceSearch>) => {
    setDraft((d) => ({ ...d, ...change }));
  };
  const submit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    if (!ready) return;
    setCursors([]);
    setFilter({ ...draft, cursor: undefined });
  };
  const snapshotNote =
    filter?.snapshot_id &&
    library.flatMap((p) => p.snapshots).find((s) => s.id === filter.snapshot_id);
  return (
    <Panel
      title="Search prices"
      description="Find the rows estimates are priced from: by service, region, SKU or any attribute text such as m6i.large or NatGateway-Bytes."
    >
      <div className="flex flex-col gap-4">
        <form
          onSubmit={submit}
          aria-label="Search prices"
          className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[repeat(3,minmax(0,1fr))_auto]"
        >
          <label className="flex flex-col gap-1 text-caption font-medium text-ink-2">
            Provider
            <Select
              value={draft.provider}
              onChange={(e) => {
                set({ provider: e.target.value as PriceProvider, service: "", region: "" });
              }}
            >
              {PRICED_PROVIDERS.map((id) => (
                <option key={id} value={id}>
                  {providerLabel(id)}
                </option>
              ))}
            </Select>
          </label>
          <label className="flex flex-col gap-1 text-caption font-medium text-ink-2">
            Service
            <Input
              list="price-services"
              value={draft.service ?? ""}
              placeholder="AmazonEC2"
              onChange={(e) => {
                set({ service: e.target.value });
              }}
            />
          </label>
          <label className="flex flex-col gap-1 text-caption font-medium text-ink-2">
            Region
            <Input
              list="price-regions"
              value={draft.region ?? ""}
              placeholder="ap-south-1"
              onChange={(e) => {
                set({ region: e.target.value });
              }}
            />
          </label>
          <div className="hidden lg:block" />
          <label className="flex flex-col gap-1 text-caption font-medium text-ink-2">
            SKU
            <Input
              value={draft.sku ?? ""}
              className="font-mono"
              onChange={(e) => {
                set({ sku: e.target.value });
              }}
            />
          </label>
          <label className="flex flex-col gap-1 text-caption font-medium text-ink-2">
            Text in an attribute
            <Input
              value={draft.q ?? ""}
              placeholder="m6i.large"
              onChange={(e) => {
                set({ q: e.target.value });
              }}
            />
          </label>
          <label className="flex flex-col gap-1 text-caption font-medium text-ink-2">
            Term
            <Select
              value={draft.term ?? ""}
              onChange={(e) => {
                set({ term: (e.target.value || undefined) as PriceTerm | undefined });
              }}
            >
              <option value="">Any term</option>
              {TERMS.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.label}
                </option>
              ))}
            </Select>
          </label>
          <div className="flex items-end">
            <Button type="submit" variant="primary" disabled={!ready} pending={search.isFetching}>
              <Search aria-hidden size={13} />
              Search
            </Button>
          </div>
          <datalist id="price-services">
            {coverage.data?.services.map((s) => (
              <option key={s.name} value={s.name} />
            ))}
          </datalist>
          <datalist id="price-regions">
            {coverage.data?.regions.map((r) => (
              <option key={r.name} value={r.name} />
            ))}
          </datalist>
        </form>
        {!ready ? (
          <p className="text-caption text-ink-3">
            Give a service, a region or a SKU as well as the provider. A search across every price
            of a provider would take too long; AWS alone has about nine million rows.
          </p>
        ) : null}
        {snapshotNote ? (
          <p className="text-caption text-ink-2">
            Searching snapshot <span className="font-mono">{short(snapshotNote.id)}</span>,{" "}
            {snapshotNote.status === "active" ? "the active one" : `a ${snapshotNote.status} one`}.
          </p>
        ) : null}
        {filter ? (
          search.error ? (
            <ErrorNote error={search.error} />
          ) : (
            <QueryState
              query={search}
              what="prices"
              empty={
                search.data && search.data.rows.length === 0
                  ? "No price rows match. Check the service and region names; the coverage tables above list them."
                  : null
              }
            >
              {search.data ? (
                <div className="flex flex-col gap-3">
                  <ScrollBox
                    label="Price rows found"
                    className="rounded-panel border border-line bg-surface"
                  >
                    <table className="w-full min-w-[900px] text-left text-caption">
                      <caption className="sr-only">Price rows found</caption>
                      <thead>
                        <tr className="border-b border-line text-micro text-ink-3">
                          <th scope="col" className="px-3 py-2.5 pl-4 font-medium">
                            SKU
                          </th>
                          <th scope="col" className="px-3 py-2.5 font-medium">
                            Description and attributes
                          </th>
                          <th scope="col" className="px-3 py-2.5 text-right font-medium">
                            Price per unit
                          </th>
                          <th scope="col" className="px-3 py-2.5 font-medium">
                            Tier
                          </th>
                          <th scope="col" className="px-3 py-2.5 font-medium">
                            Term
                          </th>
                          <th scope="col" className="px-3 py-2.5 font-medium">
                            Effective
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {search.data.rows.map((r) => (
                          <ResultRow key={r.id} r={r} />
                        ))}
                      </tbody>
                    </table>
                  </ScrollBox>
                  <div className="flex flex-wrap items-center gap-3 text-caption text-ink-3">
                    <span role="status">
                      Page {cursors.length + 1}, {search.data.rows.length} rows, in{" "}
                      {search.data.elapsed_ms} ms.
                    </span>
                    <Button
                      size="sm"
                      disabled={!cursors.length}
                      onClick={() => {
                        setCursors((c) => c.slice(0, -1));
                      }}
                    >
                      Previous page
                    </Button>
                    <Button
                      size="sm"
                      disabled={!search.data.next_cursor}
                      onClick={() => {
                        const next = search.data.next_cursor;
                        if (next) setCursors((c) => [...c, next]);
                      }}
                    >
                      Next page
                    </Button>
                  </div>
                </div>
              ) : null}
            </QueryState>
          )
        ) : null}
      </div>
    </Panel>
  );
}

/**
 * The price library: pulls per provider with Pull now, what each snapshot covers, and a
 * search over the price rows. `initial` opens the search on one row (from a "Price used"
 * link in a scan workspace).
 */
export function PricesPanel({ initial = null }: { initial?: PriceSearch | null }) {
  const library = usePriceLibrary();
  const [coverageOf, setCoverageOf] = useState<PriceProvider>(initial?.provider ?? "aws");
  const [jump, setJump] = useState<PriceSearch | null>(initial);
  const [jumps, setJumps] = useState(0);
  const providers = library.data?.providers ?? [];
  const clouds = providers.filter((p) => PLATFORMS[p.provider].kind === "cloud");
  const platforms = providers.filter((p) => PLATFORMS[p.provider].kind !== "cloud");
  const next = library.data?.schedule.next_runs[0];
  return (
    <div className="flex flex-col gap-6">
      <section aria-labelledby="prices-pulls" className="flex flex-col gap-4">
        <div className="flex flex-wrap items-baseline justify-between gap-3">
          <h2 id="prices-pulls" className="type-heading text-h3 text-ink">
            Pulls
          </h2>
          {library.data ? (
            <p className="text-caption text-ink-2" data-testid="next-pull">
              {next ? (
                <>
                  Next scheduled pull{" "}
                  <time dateTime={next} className="font-medium text-ink">
                    {utc(next)} UTC
                  </time>{" "}
                  ({local(next)} for you), on{" "}
                  <code className="font-mono">{library.data.schedule.cron}</code> from
                  PRICING_REFRESH_CRON.
                </>
              ) : (
                <>
                  PRICING_REFRESH_CRON{" "}
                  <code className="font-mono">{library.data.schedule.cron}</code> is not a schedule
                  the scheduler can read, so no pull is scheduled.
                </>
              )}{" "}
              {library.data.keep_snapshots} snapshots kept per provider; prices use{" "}
              {bytes(library.data.disk.total_bytes)} with indexes.
            </p>
          ) : null}
        </div>
        <QueryState query={library} what="the price library">
          <div className="grid gap-4 md:grid-cols-3">
            {clouds.map((p) => (
              <ProviderPulls
                key={p.provider}
                p={p}
                onPull={() => {
                  void library.refetch();
                }}
              />
            ))}
          </div>
          {platforms.length ? (
            <PlatformPulls
              providers={platforms}
              onPull={() => {
                void library.refetch();
              }}
            />
          ) : null}
          <h3 className="type-heading mt-2 text-body font-semibold text-ink">Kept snapshots</h3>
          <SnapshotsTable providers={providers} />
        </QueryState>
      </section>
      <CoverageSection
        provider={coverageOf}
        setProvider={setCoverageOf}
        library={providers.find((p) => p.provider === coverageOf)}
        onSearch={(f) => {
          setJump({ provider: coverageOf, ...f });
          setJumps((j) => j + 1);
          const target = document.getElementById("prices-search");
          if (target && typeof target.scrollIntoView === "function")
            target.scrollIntoView({ block: "start" });
        }}
      />
      <div id="prices-search">
        <SearchSection key={jumps} initial={jump} library={providers} />
      </div>
      <AllOwnPrices />
      <div className="grid gap-6 lg:grid-cols-2">
        <Panel
          title="Pull with options"
          description="Pull several providers at once, or skip the row count check after a provider changed its price list on purpose."
        >
          <RefreshForm />
        </Panel>
        <Panel
          title="Import a snapshot file"
          description="For instances without internet access: build the file elsewhere with stackweight pricing snapshot, then upload it here."
        >
          <ImportSnapshotForm />
        </Panel>
      </div>
    </div>
  );
}
