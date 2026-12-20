"use client";

import { Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Input, Select } from "@/components/ui/Field";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import { Readout } from "@/components/ui/Readout";
import { Tabs, panelId, tabId } from "@/components/ui/Tabs";
import {
  useBenchmarkLibrary,
  useProjectBenchmarks,
  useRemoveProjectBenchmark,
} from "@/lib/api/hooks/benchmarks";
import { useProject } from "@/lib/api/hooks/projects";
import { dateText } from "@/lib/benchmarks/format";
import {
  METHOD_LABEL,
  overrides,
  splitMatch,
  type BenchmarkEntry,
  type BenchmarkMethod,
} from "@/lib/benchmarks/types";
import { EntryTable } from "./EntryTable";
import { ImportForm } from "./ImportForm";
import { MethodMark } from "./MethodMark";

type View = "library" | "project";

interface Filters {
  text: string;
  provider: string;
  dimension: string;
  method: string;
}

const NO_FILTERS: Filters = { text: "", provider: "", dimension: "", method: "" };

/** Entries that pass every filter; text matches id, type, dimension and source title. */
export function filterEntries(entries: BenchmarkEntry[], f: Filters): BenchmarkEntry[] {
  const q = f.text.trim().toLowerCase();
  return entries.filter((e) => {
    const { provider, type } = splitMatch(e.match);
    if (f.provider && provider !== f.provider) return false;
    if (f.dimension && e.dimension !== f.dimension) return false;
    if (f.method && e.method !== f.method) return false;
    if (!q) return true;
    return [e.id, type ?? "", e.dimension, e.source.title, ...Object.values(e.match).map(String)]
      .join(" ")
      .toLowerCase()
      .includes(q);
  });
}

function FilterBar({
  entries,
  value,
  onChange,
}: {
  entries: BenchmarkEntry[];
  value: Filters;
  onChange: (f: Filters) => void;
}) {
  const providers = [...new Set(entries.map((e) => splitMatch(e.match).provider ?? ""))]
    .filter(Boolean)
    .sort();
  const dimensions = [...new Set(entries.map((e) => e.dimension))].sort();
  const active = JSON.stringify(value) !== JSON.stringify(NO_FILTERS);
  return (
    <div
      role="search"
      aria-label="Filter benchmark entries"
      className="flex flex-wrap items-center gap-2"
    >
      <div className="relative min-w-[220px] flex-1">
        <Search
          aria-hidden
          size={14}
          className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-ink-3"
        />
        <label htmlFor="bench-search" className="sr-only">
          Search entries
        </label>
        <Input
          id="bench-search"
          type="search"
          value={value.text}
          placeholder="Search type, dimension or source"
          className="pl-8"
          onChange={(e) => {
            onChange({ ...value, text: e.target.value });
          }}
        />
      </div>
      <label htmlFor="bench-provider" className="sr-only">
        Filter by provider
      </label>
      <Select
        id="bench-provider"
        value={value.provider}
        className="w-auto"
        onChange={(e) => {
          onChange({ ...value, provider: e.target.value });
        }}
      >
        <option value="">All providers</option>
        {providers.map((p) => (
          <option key={p} value={p}>
            {p}
          </option>
        ))}
      </Select>
      <label htmlFor="bench-dimension" className="sr-only">
        Filter by dimension
      </label>
      <Select
        id="bench-dimension"
        value={value.dimension}
        className="w-auto"
        onChange={(e) => {
          onChange({ ...value, dimension: e.target.value });
        }}
      >
        <option value="">All dimensions</option>
        {dimensions.map((d) => (
          <option key={d} value={d}>
            {d}
          </option>
        ))}
      </Select>
      <label htmlFor="bench-method" className="sr-only">
        Filter by method
      </label>
      <Select
        id="bench-method"
        value={value.method}
        className="w-auto"
        onChange={(e) => {
          onChange({ ...value, method: e.target.value });
        }}
      >
        <option value="">All methods</option>
        {(Object.keys(METHOD_LABEL) as BenchmarkMethod[]).map((m) => (
          <option key={m} value={m}>
            {METHOD_LABEL[m]}
          </option>
        ))}
      </Select>
      {active ? (
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            onChange(NO_FILTERS);
          }}
        >
          Clear filters
        </Button>
      ) : null}
    </div>
  );
}

/** A drawing of an empty title block: what shows before a project has imported anything. */
function EmptyDrawing() {
  return (
    <svg aria-hidden viewBox="0 0 120 64" className="h-16 w-28 text-line-strong">
      <rect x="1" y="1" width="118" height="62" rx="3" fill="none" stroke="currentColor" />
      <path d="M1 44h118M70 44v19M8 12h46M8 22h34M8 32h40" stroke="currentColor" />
      <path d="M86 10 98 22 86 34 74 22Z" fill="none" stroke="var(--series-4)" strokeWidth="1.5" />
    </svg>
  );
}

function SkeletonRows() {
  return (
    <div
      role="status"
      aria-label="Loading benchmark entries"
      className="flex flex-col gap-px overflow-hidden rounded-panel border border-line bg-line"
    >
      {Array.from({ length: 6 }, (_, i) => (
        <div key={i} className="flex items-center gap-4 bg-surface px-4 py-4">
          <span className="h-3 w-1/4 animate-pulse rounded-chip bg-surface-3" />
          <span className="h-3 w-1/6 animate-pulse rounded-chip bg-surface-3" />
          <span className="ml-auto h-4 w-16 animate-pulse rounded-chip bg-surface-3" />
          <span className="h-3 w-1/5 animate-pulse rounded-chip bg-surface-3" />
        </div>
      ))}
    </div>
  );
}

/** The benchmark library with its sources, this project's own results and their import. */
export function BenchmarksScreen({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const p = project.data;
  const library = useBenchmarkLibrary();
  const own = useProjectBenchmarks(p?.id);
  const remove = useRemoveProjectBenchmark(p?.id ?? "");
  const [view, setView] = useState<View>("library");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const canImport = p?.my_permissions.includes("benchmarks.import") ?? false;

  const lib = useMemo(() => library.data ?? [], [library.data]);
  const mine = useMemo(() => own.data ?? [], [own.data]);
  const shown = useMemo(
    () => filterEntries(view === "library" ? lib : mine, filters),
    [view, lib, mine, filters],
  );
  const sources = new Set(lib.map((e) => e.source.url ?? e.source.title)).size;
  const newest = lib
    .map((e) => e.source.retrieved)
    .sort()
    .at(-1);
  const replaced = lib.filter((l) => mine.some((m) => overrides(m, l))).length;
  const replacedBy = (e: BenchmarkEntry) => lib.filter((l) => overrides(e, l));

  return (
    <main id="main" className="mx-auto w-full max-w-[1280px] px-6 py-8">
      <QueryState query={project} what="the project">
        {p ? (
          <div className="flex flex-col gap-6">
            <div className="flex flex-col gap-2">
              <h1 className="type-heading text-display leading-none">Benchmarks</h1>
              <p className="max-w-[72ch] text-ink-2">
                The capacity figures the load engine divides demand by. Every figure carries its
                source. Results this project measures itself replace library entries for the
                configuration that was tested.
              </p>
            </div>

            <ul
              aria-label="Summary"
              className="grid grid-cols-2 gap-px overflow-hidden rounded-panel border border-line bg-line sm:grid-cols-4"
            >
              {[
                {
                  label: "Library entries",
                  value: library.isSuccess ? String(lib.length) : "–",
                  detail: "Shipped with this release",
                },
                {
                  label: "Sources",
                  value: library.isSuccess ? String(sources) : "–",
                  detail: "Documents and runs cited",
                },
                {
                  label: "Newest source",
                  value: newest ? dateText(newest) : "–",
                  detail: "Retrieval date",
                },
                {
                  label: "Project entries",
                  value: own.isSuccess ? String(mine.length) : "–",
                  detail:
                    replaced === 1
                      ? "Replace 1 library entry"
                      : `Replace ${String(replaced)} library entries`,
                },
              ].map((r) => (
                <li key={r.label} className="bg-surface px-5 py-4">
                  <Readout label={r.label} value={r.value} detail={r.detail} />
                </li>
              ))}
            </ul>

            <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_380px]">
              <section aria-label="Entries" className="flex min-w-0 flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <Tabs
                    idBase="bench"
                    label="Benchmark entries"
                    items={[
                      { id: "library", label: `Library (${String(lib.length)})` },
                      { id: "project", label: `This project (${String(mine.length)})` },
                    ]}
                    value={view}
                    onChange={setView}
                  />
                  <ul aria-label="Method key" className="flex flex-wrap gap-x-3 gap-y-1">
                    {(Object.keys(METHOD_LABEL) as BenchmarkMethod[]).map((m) => (
                      <li key={m}>
                        <MethodMark method={m} className="text-micro" />
                      </li>
                    ))}
                  </ul>
                </div>
                <FilterBar
                  entries={view === "library" ? lib : mine}
                  value={filters}
                  onChange={setFilters}
                />
                <div
                  role="tabpanel"
                  id={panelId("bench", view)}
                  aria-labelledby={tabId("bench", view)}
                >
                  {view === "library" ? (
                    library.isPending ? (
                      <SkeletonRows />
                    ) : (
                      <QueryState
                        query={library}
                        what="the benchmark library"
                        empty={
                          shown.length === 0 ? "No library entries match these filters." : null
                        }
                      >
                        <EntryTable
                          entries={shown}
                          caption="Library benchmark entries"
                          note={(e) =>
                            mine.some((m) => overrides(m, e)) ? (
                              <span className="mt-1 block text-micro text-ink-3">
                                Replaced in this project by its own measurement
                              </span>
                            ) : null
                          }
                        />
                      </QueryState>
                    )
                  ) : own.isPending ? (
                    <SkeletonRows />
                  ) : (
                    <QueryState query={own} what="this project's entries">
                      {mine.length === 0 ? (
                        <div className="flex flex-col items-start gap-3 rounded-panel border border-dashed border-line-strong p-8">
                          <EmptyDrawing />
                          <p className="font-medium text-ink">No measurements of its own yet</p>
                          <p className="max-w-[60ch] text-caption text-ink-2">
                            Run pgbench, sysbench, k6 or JMeter against the configuration you deploy
                            and import the output. The figures then replace the library entries for
                            that configuration.
                          </p>
                        </div>
                      ) : shown.length === 0 ? (
                        <div className="rounded-panel border border-dashed border-line-strong p-8 text-ink-2">
                          No project entries match these filters.
                        </div>
                      ) : (
                        <EntryTable
                          entries={shown}
                          caption="This project's benchmark entries"
                          note={(e) => {
                            const lines = replacedBy(e);
                            return lines.length ? (
                              <span className="mt-1 block text-micro text-ink-3">
                                Replaces <code>{lines.map((l) => l.id).join(", ")}</code>
                              </span>
                            ) : null;
                          }}
                          trailing={
                            canImport
                              ? (e) => (
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    aria-label={`Remove ${e.id}`}
                                    pending={remove.isPending && remove.variables === e.id}
                                    onClick={() => {
                                      remove.mutate(e.id);
                                    }}
                                  >
                                    Remove
                                  </Button>
                                )
                              : undefined
                          }
                        />
                      )}
                    </QueryState>
                  )}
                </div>
              </section>

              <aside
                aria-label="Import results"
                className="flex flex-col gap-4 lg:sticky lg:top-[76px] lg:h-fit"
              >
                <Panel
                  title="Import results"
                  description="Figures from your own runs, scoped to this project."
                >
                  {canImport ? (
                    <ImportForm projectId={p.id} />
                  ) : (
                    <p className="text-caption text-ink-2">
                      You are a {p.my_role}. Importing results needs editor access; ask a
                      maintainer.
                    </p>
                  )}
                </Panel>
                <p className="px-1 text-caption text-ink-3">
                  When no entry matches a resource and dimension, its capacity stays unknown and the
                  bottleneck view says &ldquo;not assessable: no benchmark&rdquo; rather than
                  guessing.
                </p>
              </aside>
            </div>
          </div>
        ) : null}
      </QueryState>
    </main>
  );
}
