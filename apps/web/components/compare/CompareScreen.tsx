"use client";

import { ArrowLeftRight } from "lucide-react";
import { useMemo, useRef } from "react";
import { Delta } from "@/components/history/parts";
import { ScalingChanges } from "@/components/scaling/ScalingChanges";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { PageHead } from "@/components/ui/PageHead";
import { EmptyMark, QueryState, Skeleton } from "@/components/ui/QueryState";
import { Switch } from "@/components/ui/Switch";
import { Tabs, panelId, tabId } from "@/components/ui/Tabs";
import { useBranches, useChange } from "@/lib/api/hooks/history";
import { useProject, useScans } from "@/lib/api/hooks/projects";
import type { Branch, Change, ScanSummary } from "@/lib/api/types";
import { listed, plural, scanOption } from "@/lib/history/format";
import { pickSides, type Side } from "@/lib/history/sides";
import { useUrlState } from "@/lib/history/useUrlState";
import { useSettle } from "@/lib/motion";
import { STACK_KIND_LABELS } from "@/lib/stack-kinds";
import { CodeTab } from "./CodeTab";
import { DiagramTab } from "./DiagramTab";
import { LoadHead, LoadTab } from "./LoadTab";
import { PriceHead, PriceTab } from "./PriceTab";
import { ResourcesTab } from "./ResourcesTab";

const TABS = ["price", "resources", "diagram", "code", "load"] as const;
type Tab = (typeof TABS)[number];
const isTab = (t: string | null): t is Tab => TABS.some((x) => x === t);

/** Two scans, branches or tags side by side: the price, the parts, the code and the load. */
export function CompareScreen({ org, slug }: { org: string; slug: string }) {
  const base = `/${org}/p/${slug}`;
  const project = useProject(org, slug);
  const p = project.data;
  const scans = useScans(p?.id);
  const branches = useBranches(p?.id);
  const [q, setQ] = useUrlState();
  const wanted = q.get("tab");
  const tab: Tab = isTab(wanted) ? wanted : "price";
  const same = q.get("same") === "1";
  const askedFrom = q.get("from");
  const askedTo = q.get("to");
  const { from, to } = useMemo(
    () => pickSides(askedFrom, askedTo, scans.data ?? [], branches.data ?? []),
    [askedFrom, askedTo, scans.data, branches.data],
  );
  const change = useChange(p?.id, from?.ref ?? "", to?.ref ?? "", same);
  const answer = change.data;
  const ref = useRef<HTMLElement>(null);
  const done = answer?.state === "done" ? answer.change : null;
  useSettle(ref, [Boolean(done)]);
  const ready = (scans.data ?? []).filter((s) => s.status === "done");
  const waiting = project.isError
    ? project
    : scans.isError
      ? scans
      : branches.isError
        ? branches
        : scans.isPending
          ? scans
          : branches;

  return (
    <main id="main" ref={ref} className="page">
      <PageHead title="What changed" className="!mb-4" />
      <QueryState query={waiting} what="the scans" rows={5}>
        {ready.length < 2 ? (
          <section className="sheet flex flex-col items-start gap-4 px-8 py-10 sm:flex-row sm:items-center">
            <EmptyMark />
            <div>
              <h2 className="text-h3 font-semibold">Nothing to compare yet</h2>
              <p className="mt-1 max-w-[60ch] text-control text-ink-2">
                It takes two scans. Send the next one after your next change, and this page shows
                what it did to the price and the load.
              </p>
            </div>
          </section>
        ) : (
          <>
            <div className="hx-vs">
              <SidePicker
                label="From"
                value={from?.ref ?? askedFrom ?? ""}
                scans={ready}
                branches={branches.data ?? []}
                onChange={(v) => {
                  setQ({ from: v, to: to?.ref ?? askedTo });
                }}
              />
              <Button
                aria-label="Swap the two sides"
                title="Swap the two sides"
                onClick={() => {
                  setQ({ from: to?.ref ?? askedTo, to: from?.ref ?? askedFrom });
                }}
              >
                <ArrowLeftRight aria-hidden size={15} />
              </Button>
              <SidePicker
                label="To"
                value={to?.ref ?? askedTo ?? ""}
                scans={ready}
                branches={branches.data ?? []}
                onChange={(v) => {
                  setQ({ from: from?.ref ?? askedFrom, to: v });
                }}
              />
              <Switch
                label="Same prices and load"
                checked={same}
                onChange={(on) => {
                  setQ({ same: on ? "1" : null });
                }}
              />
            </div>
            {!from || !to ? (
              <Note tone="warn">
                {`"${(from ? askedTo : askedFrom) ?? ""}" isn't a scan or a branch of this project any more. Choose another one above.`}
              </Note>
            ) : change.isError ? (
              <QueryState query={change} what="the comparison">
                {null}
              </QueryState>
            ) : answer?.state === "pending" ? (
              <Working progress={answer.progress} />
            ) : done ? (
              <Difference
                base={base}
                projectId={p?.id ?? ""}
                change={done}
                from={from}
                to={to}
                tab={tab}
                same={same}
                scenario={Number(q.get("scenario")) || 0}
                set={setQ}
              />
            ) : (
              <Skeleton label="Comparing the two scans" rows={6} />
            )}
          </>
        )}
      </QueryState>
    </main>
  );
}

function SidePicker({
  label,
  value,
  scans,
  branches,
  onChange,
}: {
  label: string;
  value: string;
  scans: ScanSummary[];
  branches: Branch[];
  onChange: (ref: string) => void;
}) {
  const known = branches.filter((b) => b.head);
  const found =
    known.some((b) => b.name === value) || scans.some((s) => String(s.number) === value);
  return (
    <Select
      aria-label={label}
      value={value}
      onChange={(e) => {
        onChange(e.target.value);
      }}
    >
      {found ? null : <option value={value}>{value || "Choose a scan"}</option>}
      <optgroup label="Branches, latest scan">
        {known.map((b) => (
          <option key={b.id} value={b.name}>
            {b.name}
            {b.head?.base_framework ? ` (base in ${STACK_KIND_LABELS[b.head.base_framework]})` : ""}
          </option>
        ))}
      </optgroup>
      <optgroup label="Scans">
        {scans.map((s) => (
          <option key={s.id} value={String(s.number)}>
            {scanOption(s)}
          </option>
        ))}
      </optgroup>
    </Select>
  );
}

function Working({ progress }: { progress: number | null }) {
  const p = progress === null ? null : Math.round(progress * 100);
  return (
    <section className="sheet px-7 py-8" role="status">
      <p className="font-medium">Comparing the two scans{p === null ? "" : `, ${String(p)}%`}</p>
      <p className="mt-1 text-control text-ink-2">
        Each change is priced by itself, so this takes a moment the first time. The answer is kept.
      </p>
      <span className="hx-track mt-4">
        <i className="bg-ink" style={{ width: `${String(p ?? 8)}%` }} />
      </span>
    </section>
  );
}

/** Which deployments switched framework between the two sides, and how the parts matched. */
function FrameworkNote({
  change,
  from,
  to,
  onSee,
}: {
  change: Change;
  from: Side;
  to: Side;
  onSee: () => void;
}) {
  const switched = change.deployments.filter(
    (d) => d.framework_before && d.framework_after && d.framework_before !== d.framework_after,
  );
  if (!switched.length) return null;
  const m = change.match;
  return (
    <Note className="mb-4">
      <b className="font-semibold">
        {listed(
          switched.map(
            (d) =>
              `${d.name} is ${d.framework_before ? STACK_KIND_LABELS[d.framework_before] : ""} on one side and ${d.framework_after ? STACK_KIND_LABELS[d.framework_after] : ""} on the other`,
          ),
        )}
        .
      </b>{" "}
      Parts are matched by what they are and what they connect to, not by their names in the code.{" "}
      {plural(m.matched, "part matches", "parts match")}, {m.only_after} exist only in {to.short}{" "}
      and {m.only_before} only in {from.short}.{" "}
      <button type="button" className="link" onClick={onSee}>
        See them
      </button>
    </Note>
  );
}

function Difference({
  base,
  projectId,
  change,
  from,
  to,
  tab,
  same,
  scenario,
  set,
}: {
  base: string;
  projectId: string;
  change: Change;
  from: Side;
  to: Side;
  tab: Tab;
  same: boolean;
  scenario: number;
  set: (patch: Record<string, string | null>) => void;
}) {
  const scene = change.scenes[scenario] ?? change.scenes[0];
  const at = change.scenes[scenario] ? scenario : 0;
  const show = (t: Tab) => {
    set({ tab: t === "price" ? null : t });
  };
  const labels: Record<Tab, React.ReactNode> = {
    price: (
      <>
        Price <Delta value={change.delta_usd} className="ml-1 text-[12.5px]" />
      </>
    ),
    resources: "Resources",
    diagram: "Diagram",
    code: "Code",
    load: "Load",
  };
  return (
    <>
      <FrameworkNote
        change={change}
        from={from}
        to={to}
        onSee={() => {
          show("resources");
        }}
      />
      {change.grouped ? (
        <Note className="mb-4">
          There are more edits here than can be priced one by one, so some rows stand for several of
          them. The rows still add up to the difference.
        </Note>
      ) : null}
      {tab === "load" && scene ? (
        <LoadHead
          change={change}
          scene={scene}
          at={at}
          from={from}
          to={to}
          onScene={(i) => {
            set({ scenario: i ? String(i) : null });
          }}
        />
      ) : (
        <PriceHead change={change} from={from} to={to} />
      )}
      <Tabs
        idBase="compare"
        label="Views of the difference"
        variant="underline"
        className="hx-tabs"
        items={TABS.map((id) => ({ id, label: labels[id] }))}
        value={tab}
        onChange={show}
      />
      <div
        role="tabpanel"
        id={panelId("compare", tab)}
        aria-labelledby={tabId("compare", tab)}
        className="mt-[18px]"
      >
        {tab === "price" ? (
          <PriceTab base={base} change={change} from={from} to={to} same={same} />
        ) : tab === "resources" ? (
          <ResourcesTab base={base} change={change} />
        ) : tab === "diagram" ? (
          <DiagramTab base={base} projectId={projectId} change={change} from={from} to={to} />
        ) : tab === "code" ? (
          <CodeTab projectId={projectId} from={from} to={to} />
        ) : (
          <LoadTab
            base={base}
            projectId={projectId}
            change={change}
            scene={scene}
            from={from}
            to={to}
          />
        )}
        {(tab === "price" || tab === "load") && change.scaling?.length ? (
          <div className="mt-[18px]">
            <ScalingChanges changes={change.scaling} />
          </div>
        ) : null}
      </div>
    </>
  );
}
