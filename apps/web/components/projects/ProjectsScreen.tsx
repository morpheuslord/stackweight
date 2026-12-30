"use client";

import { Search, Upload } from "lucide-react";
import { useRouter } from "next/navigation";
import { useMemo, useRef, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import { Menu, MenuContent, MenuItem, MenuLabel, MenuTrigger } from "@/components/ui/Menu";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { RangeRule } from "@/components/ui/RangeRule";
import { Ring } from "@/components/ui/Ring";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { useOrg } from "@/lib/api/hooks/org";
import { useProjects } from "@/lib/api/hooks/projects";
import type { Project } from "@/lib/api/types";
import { costTotal, percent } from "@/lib/format";
import { useSettle } from "@/lib/motion";
import { NewProject } from "./NewProject";
import { bottleneckBand, ProjectTable } from "./ProjectTable";

type Show = "all" | "mine" | "risk";
type Sort = "monthly" | "name" | "coverage" | "recent";

const SORTS: { id: Sort; label: string }[] = [
  { id: "monthly", label: "Monthly, high first" },
  { id: "coverage", label: "Coverage, low first" },
  { id: "recent", label: "Latest scan first" },
  { id: "name", label: "Name, A to Z" },
];

/** True when the baseline's first bottleneck is over 90%. */
export const atRisk = (p: Project) =>
  p.baseline?.first_bottleneck
    ? bottleneckBand(p.baseline.first_bottleneck.util) === "high"
    : false;

/**
 * Filters and sorts the project list the way the toolbar says. "Mine" keeps the projects the
 * signed-in user created or holds a grant on in their own name (the server's `mine`).
 */
export function arrangeProjects(list: Project[], q: string, show: Show, sort: Sort): Project[] {
  const needle = q.trim().toLowerCase();
  const kept = list
    .filter((p) => !needle || `${p.name} ${p.summary}`.toLowerCase().includes(needle))
    .filter((p) => (show === "mine" ? p.mine : show === "risk" ? atRisk(p) : true));
  const by: Record<Sort, (a: Project, b: Project) => number> = {
    monthly: (a, b) => (b.baseline?.monthly ?? -1) - (a.baseline?.monthly ?? -1),
    coverage: (a, b) => (a.baseline?.coverage ?? 2) - (b.baseline?.coverage ?? 2),
    recent: (a, b) =>
      (b.latest_scan?.created_at ?? "").localeCompare(a.latest_scan?.created_at ?? ""),
    name: (a, b) => a.name.localeCompare(b.name),
  };
  return [...kept].sort(by[sort]);
}

export function ProjectsScreen({ org }: { org: string }) {
  const router = useRouter();
  const projects = useProjects(org);
  const detail = useOrg(org);
  const canCreate = detail.data?.my_permissions.includes("project.create") ?? false;
  const list = useMemo(() => projects.data ?? [], [projects.data]);
  const [q, setQ] = useState("");
  const [show, setShow] = useState<Show>("all");
  const [sort, setSort] = useState<Sort>("monthly");
  const shown = useMemo(() => arrangeProjects(list, q, show, sort), [list, q, show, sort]);
  const uploadable = list.filter((p) => p.my_permissions.includes("scan.create"));
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [list.length > 0]);

  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        eyebrow={org}
        title="Projects"
        lede="Each figure is the project's baseline scenario at its latest scan."
        actions={
          <>
            {uploadable.length ? (
              <Menu>
                <MenuTrigger asChild>
                  <Button>
                    <Upload aria-hidden size={14} />
                    Upload a stack
                  </Button>
                </MenuTrigger>
                <MenuContent align="end">
                  <MenuLabel>upload to</MenuLabel>
                  {uploadable.map((p) => (
                    <MenuItem
                      key={p.id}
                      onSelect={() => {
                        router.push(`/${org}/p/${p.slug}#upload`);
                      }}
                    >
                      {p.name}
                    </MenuItem>
                  ))}
                </MenuContent>
              </Menu>
            ) : null}
            {canCreate && detail.data ? <NewProject org={org} orgId={detail.data.id} /> : null}
          </>
        }
      />
      <QueryState
        query={projects}
        what="projects"
        empty={
          list.length === 0
            ? canCreate
              ? "No projects you can open yet. Create one, then upload a stack or connect an agent. To see somebody else's, ask them for access."
              : "No projects you can open yet. Ask an owner or an admin to give you access to one."
            : null
        }
      >
        <Summary projects={list} />
        <section className="sheet mt-5 overflow-hidden" data-settle aria-label="Projects">
          <div className="flex flex-wrap items-center gap-2.5 border-b border-line px-[18px] py-3">
            <label className="input-wrap sm w-[280px] max-w-full">
              <Search aria-hidden size={14} />
              <span className="sr-only">Filter projects</span>
              <input
                value={q}
                placeholder="Filter projects"
                onChange={(e) => {
                  setQ(e.target.value);
                }}
              />
            </label>
            <div className="seg sm" role="group" aria-label="Show">
              {(
                [
                  ["all", "All"],
                  ["mine", "Mine"],
                  ["risk", "At risk"],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  aria-pressed={show === id}
                  onClick={() => {
                    setShow(id);
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
            <span className="flex-1" />
            <label className="flex items-center gap-2 text-caption text-ink-3">
              Sort
              <Select
                compact
                value={sort}
                className="w-[180px]"
                onChange={(e) => {
                  setSort(e.target.value as Sort);
                }}
              >
                {SORTS.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.label}
                  </option>
                ))}
              </Select>
            </label>
          </div>
          {shown.length ? (
            <ProjectTable org={org} projects={shown} />
          ) : (
            <p className="px-[18px] py-8 text-center text-control text-ink-3">
              No project matches. Clear the filter to see all {list.length}.
            </p>
          )}
        </section>
        <div className="legend mt-4" data-settle>
          <span>
            <span className="swatch fill-low" /> under 60%
          </span>
          <span>
            <span className="swatch fill-mid" /> 60 to 90%
          </span>
          <span>
            <span className="swatch fill-high" /> over 90%
          </span>
          <span className="flex-1" />
          <span>
            <span aria-hidden className="inline-block size-[9px] rotate-45 bg-ink" /> expected,
            between the low and high estimate
          </span>
        </div>
      </QueryState>
      <SheetFoot sheet="02" title="Projects" extra={[{ k: "ref", v: org }]}>
        <span className="eyebrow">stackweight</span>
      </SheetFoot>
    </main>
  );
}

/** Four readouts across every project's baseline. */
function Summary({ projects }: { projects: Project[] }) {
  const priced = projects.filter((p) => p.baseline);
  if (priced.length === 0) return null;
  const sum = (f: (b: NonNullable<Project["baseline"]>) => number) =>
    priced.reduce((s, p) => s + (p.baseline ? f(p.baseline) : 0), 0);
  const monthly = sum((b) => b.monthly);
  const unpriced = sum((b) => b.unpriced);
  const total = costTotal(monthly, unpriced);
  const weighted = monthly > 0 ? sum((b) => b.coverage * b.monthly) / monthly : null;
  const risky = projects.filter(atRisk);
  return (
    <section
      aria-label="Across projects"
      className="sheet grid grid-cols-1 overflow-hidden sm:grid-cols-2 lg:grid-cols-[1.4fr_1fr_1fr_1fr]"
      data-settle
    >
      <div className="border-line px-6 py-5 lg:border-r">
        <p className="readout-k">Monthly across projects</p>
        <div className="mt-1 flex flex-wrap items-end gap-5">
          <p className="readout-v">
            {total.text}
            {total.text !== "Unknown" ? <small>/mo</small> : null}
          </p>
          <RangeRule
            low={sum((b) => b.range.low)}
            expected={monthly}
            high={sum((b) => b.range.high)}
            className="w-[200px] pb-0.5"
          />
        </div>
        {total.note ? (
          <Badge tone="mid" dashed className="mt-2">
            {total.note}
          </Badge>
        ) : null}
      </div>
      <div className="border-t border-line px-6 py-5 sm:border-t-0 lg:border-r">
        <p className="readout-k">Hidden costs found</p>
        <p className="readout-v mt-1">
          {
            costTotal(
              sum((b) => b.hidden_monthly),
              0,
            ).text
          }
          <small>/mo</small>
        </p>
        <p className="mt-1 text-caption text-ink-3">
          NAT, cross-zone transfer, public IPv4 and logs, in {priced.length}{" "}
          {priced.length === 1 ? "project" : "projects"}
        </p>
      </div>
      <div className="border-t border-line px-6 py-5 lg:border-t-0 lg:border-r">
        <p className="readout-k">Coverage, weighted</p>
        <div className="mt-1 flex items-center gap-3">
          <Ring
            value={weighted ?? 0}
            size={34}
            showValue={false}
            label={`Coverage ${percent(weighted)}`}
          />
          <p className="readout-v">{percent(weighted)}</p>
        </div>
      </div>
      <div className="border-t border-line px-6 py-5 sm:border-t lg:border-t-0">
        <p className="readout-k">Saturated at baseline</p>
        <div className="mt-1 flex items-center gap-2.5">
          <p className="readout-v">{risky.length}</p>
          {risky.length ? (
            <Badge tone="high">
              <span aria-hidden className="swatch fill-high size-[9px]" /> over 90%
            </Badge>
          ) : null}
        </div>
        <p className="mt-1 text-caption text-ink-3">
          {risky.length
            ? risky.map((p) => `${p.name}, ${p.baseline?.first_bottleneck?.label ?? ""}`).join("; ")
            : "Nothing passes 90% at baseline load"}
        </p>
      </div>
    </section>
  );
}
