"use client";

import { ArrowRight, Upload } from "lucide-react";
import Link from "next/link";
import { useMemo, useRef, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Note } from "@/components/ui/Note";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { Ring } from "@/components/ui/Ring";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { useProject } from "@/lib/api/hooks/projects";
import { useCreateScenario, useEvaluation, useScenarios, useUnknowns } from "@/lib/api/hooks/scans";
import type {
  LeftOut,
  Scenario,
  ScenarioInput,
  UnknownGroupReason,
  UnknownItem,
  UnpricedNote,
} from "@/lib/api/types";
import { withoutPrice } from "@/lib/coverage";
import { costTotal, count, percent, signedMoney } from "@/lib/format";
import { useSettle } from "@/lib/motion";
import { toast } from "@/lib/toast";
import { FillField } from "./FillField";
import { buildFills, fillCount, type Fills } from "./fills";

const GROUPS: { key: UnknownGroupReason; title: string; aside: string }[] = [
  { key: "variable_without_value", title: "Variables without a value", aside: "Blocks a price" },
  { key: "usage_not_provided", title: "Usage not provided", aside: "Priced once you enter it" },
  { key: "not_priced", title: "Not priced", aside: "Shown in the diagram, left out of the total" },
  { key: "assumption", title: "Assumptions", aside: "Priced, check they hold" },
];

function inputOf(s: Scenario): ScenarioInput {
  return {
    name: s.name,
    overrides: s.overrides,
    toggles: s.toggles,
    added_resources: s.added_resources,
    unknown_fills: s.unknown_fills,
    load_inputs: s.load_inputs,
    pricing_adjustments: s.pricing_adjustments,
  };
}

/** The input with the typed fills merged into the scenario's own. */
export function withFills(input: ScenarioInput, fills: Fills): ScenarioInput {
  return {
    ...input,
    unknown_fills: {
      attributes: { ...input.unknown_fills.attributes, ...fills.attributes },
      variables: { ...input.unknown_fills.variables, ...fills.variables },
    },
  };
}

/**
 * What the latest scan could not price or had to assume, grouped by reason, with a field to
 * fill each one. Applying saves the fills as a new scenario; the scan itself stays as it was
 * read.
 */
export function CoverageScreen({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const p = project.data;
  const scanId = p?.latest_scan?.id ?? "";
  const scenarios = useScenarios(scanId);
  const unknowns = useUnknowns(scanId);
  const baseline = scenarios.data?.find((s) => s.is_baseline) ?? scenarios.data?.[0];
  const input = useMemo(() => (baseline ? inputOf(baseline) : undefined), [baseline]);
  const [values, setValues] = useState<Record<string, string>>({});
  const items = useMemo(() => unknowns.data?.items ?? [], [unknowns.data]);
  const fills = useMemo(() => buildFills(items, values), [items, values]);
  const n = fillCount(fills);
  const filled = useMemo(() => (input ? withFills(input, fills) : undefined), [input, fills]);
  const before = useEvaluation(scanId, baseline?.id, input);
  const after = useEvaluation(scanId, baseline?.id, n > 0 ? filled : undefined);
  const create = useCreateScenario(scanId);
  const canSave = p?.my_permissions.includes("scenario.write") ?? false;
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [items.length > 0]);
  const workspace = p?.latest_scan ? `/${org}/p/${slug}/scans/${p.latest_scan.id}` : null;

  const apply = () => {
    if (!filled || !baseline || n === 0) return;
    const name = `${baseline.name} with ${String(n)} ${n === 1 ? "fill" : "fills"}`;
    create.mutate(
      { name, input: { ...filled, name } },
      {
        onSuccess: (s) => {
          setValues({});
          toast({
            title: `Saved as the scenario “${s.name}”`,
            description: `Open scan ${String(p?.latest_scan?.number ?? "")} and pick it to see its figures.`,
          });
        },
      },
    );
  };

  const b = before.data?.estimate;
  const a = n > 0 ? after.data?.estimate : undefined;
  const totalBefore = b ? costTotal(b.total_monthly, withoutPrice(b.coverage)) : null;
  return (
    <main id="main" ref={ref} className="page max-w-[1400px]">
      <PageHead
        eyebrow={
          p?.latest_scan
            ? `scan ${String(p.latest_scan.number)} · ${baseline?.name ?? "baseline"}`
            : slug
        }
        title="Coverage"
        lede="What Stackweight could not price or had to assume. Fill a value to price it now, or scan again with the variable set."
        actions={
          <>
            <a
              href="https://morpheuslord.github.io/stackweight/catalog/report-a-price/"
              target="_blank"
              rel="noreferrer"
              className="btn no-underline"
            >
              Report a wrong price
            </a>
            {workspace ? (
              <Link href={workspace} className="btn no-underline">
                Open scan {p?.latest_scan?.number}
                <ArrowRight aria-hidden size={14} />
              </Link>
            ) : null}
            {canSave ? (
              <Button
                variant="primary"
                disabled={n === 0}
                pending={create.isPending}
                onClick={apply}
              >
                {n === 0 ? "Apply fills" : `Apply ${String(n)} ${n === 1 ? "fill" : "fills"}`}
              </Button>
            ) : null}
          </>
        }
      />
      <QueryState query={project} what="the project">
        {p && !p.latest_scan ? (
          <Note>No scans yet. Upload a stack to see its coverage.</Note>
        ) : null}
      </QueryState>
      {p?.latest_scan ? (
        <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
          <div className="flex min-w-0 flex-col gap-6">
            {b?.coverage.left_out.length ? <LeftOutOfTotal items={b.coverage.left_out} /> : null}
            {b?.unpriced_notes.length ? <WhyUnpriced notes={b.unpriced_notes} /> : null}
            <QueryState
              query={unknowns}
              what="the coverage list"
              empty={
                items.length === 0 && !b?.unpriced_notes.length && !b?.coverage.left_out.length
                  ? "Everything in this scan is priced from code."
                  : null
              }
            >
              {GROUPS.map((g) => {
                const group = items.filter((i) => i.group === g.key);
                if (group.length === 0) return null;
                return (
                  <section key={g.key} aria-labelledby={`cov-${g.key}`} data-settle>
                    <div className="mb-2.5 flex items-center gap-2">
                      <h2 id={`cov-${g.key}`} className="text-[14.5px] font-semibold">
                        {g.title}
                      </h2>
                      <Badge tone={g.key === "not_priced" ? "mid" : "soft"}>{group.length}</Badge>
                      <span className="flex-1" />
                      <span className="text-caption text-ink-3">{g.aside}</span>
                    </div>
                    <ul className="sheet divide-y divide-line overflow-hidden">
                      {group.map((item) => (
                        <Row
                          key={item.id}
                          item={item}
                          value={values[item.id] ?? ""}
                          onChange={(v) => {
                            setValues((prev) => ({ ...prev, [item.id]: v }));
                          }}
                          uploadHref={`/${org}/p/${slug}#upload`}
                        />
                      ))}
                    </ul>
                  </section>
                );
              })}
            </QueryState>
          </div>
          <div className="flex flex-col gap-5 lg:sticky lg:top-[110px]">
            {b ? (
              <section aria-label="Coverage score" className="sheet p-[18px]" data-settle>
                <div className="flex items-center gap-4">
                  <Ring
                    value={b.coverage.score}
                    size={64}
                    label={`Coverage ${percent(b.coverage.score)}`}
                  />
                  <div>
                    <p className="text-[17px] font-semibold">{percent(b.coverage.score)} priced</p>
                    <p className="text-caption text-ink-3">by expected monthly cost</p>
                  </div>
                </div>
                <dl className="mt-4 flex flex-col gap-2 text-control">
                  <div className="flex justify-between">
                    <dt>Not priced</dt>
                    <dd className="fig">{count(b.coverage.unpriced)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt>To review in this list</dt>
                    <dd className="fig">{count(items.length)}</dd>
                  </div>
                </dl>
              </section>
            ) : null}
            <section aria-labelledby="effect-heading" className="sheet" data-settle>
              <h2
                id="effect-heading"
                className="border-b border-line px-[18px] py-3.5 text-h3 font-semibold"
              >
                {n > 0
                  ? `If you apply ${String(n)} ${n === 1 ? "fill" : "fills"}`
                  : "Fill a value to see its effect"}
              </h2>
              <div className="flex flex-col gap-3 px-[18px] py-4 text-control">
                <dl className="flex flex-col gap-3">
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-ink-3">Monthly</dt>
                    <dd className="fig flex items-center gap-2">
                      <span className={a ? "text-ink-3 line-through" : "font-semibold"}>
                        {totalBefore
                          ? `${totalBefore.text}${totalBefore.note && totalBefore.text !== "Unknown" ? " + ?" : ""}`
                          : "…"}
                      </span>
                      {a && b ? (
                        <>
                          <ArrowRight aria-hidden size={12} />
                          <span className="text-[15px] font-semibold">
                            {costTotal(a.total_monthly, withoutPrice(a.coverage)).text}
                          </span>
                          <span
                            className={`text-caption font-semibold ${a.total_monthly > b.total_monthly ? "up" : "down"}`}
                          >
                            {signedMoney(a.total_monthly - b.total_monthly)}
                          </span>
                        </>
                      ) : null}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-ink-3">Coverage</dt>
                    <dd className="fig flex items-center gap-2">
                      <span className={a ? "text-ink-3" : "font-semibold"}>
                        {b ? percent(b.coverage.score) : "…"}
                      </span>
                      {a ? (
                        <>
                          <ArrowRight aria-hidden size={12} />
                          <span className="font-semibold">{percent(a.coverage.score)}</span>
                        </>
                      ) : null}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-ink-3">Unpriced items</dt>
                    <dd className="fig flex items-center gap-2">
                      <span className={a ? "text-ink-3" : "font-semibold"}>
                        {b ? b.coverage.unpriced : "…"}
                      </span>
                      {a ? (
                        <>
                          <ArrowRight aria-hidden size={12} />
                          <span className="font-semibold">{a.coverage.unpriced}</span>
                        </>
                      ) : null}
                    </dd>
                  </div>
                </dl>
                <p className="text-caption text-ink-3">
                  Fills are saved as a new scenario. The scan stays as it was read.
                </p>
              </div>
            </section>
          </div>
        </div>
      ) : null}
      <SheetFoot sheet="10" title="Coverage" extra={[{ k: "ref", v: slug }]} />
    </main>
  );
}

/** What the code asks for that is no resource of the scan: a missing module, an unknown type. */
export function LeftOutOfTotal({ items }: { items: LeftOut[] }) {
  return (
    <section aria-labelledby="cov-left-out" data-settle>
      <div className="mb-2.5 flex items-center gap-2">
        <h2 id="cov-left-out" className="text-[14.5px] font-semibold">
          In the code but not in this scan
        </h2>
        <Badge tone="mid">{items.reduce((n, x) => n + x.count, 0)}</Badge>
        <span className="flex-1" />
        <span className="text-caption text-ink-3">Left out of the total</span>
      </div>
      <ul className="sheet divide-y divide-line overflow-hidden">
        {items.map((x) => (
          <li key={`${x.what} ${x.file ?? ""} ${String(x.line)}`} className="px-[18px] py-3">
            <p className="text-control text-ink">{x.reason}</p>
            <p className="mt-1 font-mono text-[11.5px] break-all text-ink-3">
              {x.count > 1 ? `${String(x.count)} × ${x.what}` : x.what}
              {x.file ? ` · ${x.file}${x.line ? `:${String(x.line)}` : ""}` : ""}
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * Why each unpriced item has no price, from the latest estimate. Items with the same reason
 * share one row, so three instances missing the same usage figure read as one line.
 */
export function WhyUnpriced({ notes }: { notes: UnpricedNote[] }) {
  const groups = new Map<string, UnpricedNote[]>();
  for (const n of notes) groups.set(n.message, [...(groups.get(n.message) ?? []), n]);
  return (
    <section aria-labelledby="cov-why" data-settle>
      <div className="mb-2.5 flex items-center gap-2">
        <h2 id="cov-why" className="text-[14.5px] font-semibold">
          Why some items have no price
        </h2>
        <Badge tone="mid">{notes.length}</Badge>
        <span className="flex-1" />
        <span className="text-caption text-ink-3">Left out of the total</span>
      </div>
      <ul className="sheet divide-y divide-line overflow-hidden">
        {[...groups.entries()].map(([message, group]) => (
          <li key={message} className="px-[18px] py-3">
            <p className="text-control text-ink">{message}</p>
            <p className="mt-1 font-mono text-[11.5px] break-all text-ink-3">
              {group
                .map((n) =>
                  n.component_id
                    ? `${n.address} · ${n.component_id.replaceAll("_", " ")}`
                    : n.address,
                )
                .join(", ")}
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The mono line naming the item: its variable, or its address and attribute. */
const nameOf = (item: UnknownItem) =>
  `${item.variable ? `var.${item.variable}` : (item.address ?? "")}${item.attribute ? ` · ${item.attribute}` : ""}`;

/** True when the title only repeats the address or variable shown above it. */
function titleRepeatsName(item: UnknownItem): boolean {
  const title = item.title.replace(/[, ]+/g, " ");
  const names = [item.address, item.variable, item.variable ? `var.${item.variable}` : null];
  return names.some((n) => n !== null && title.includes(n));
}

function Row({
  item,
  value,
  onChange,
  uploadHref,
}: {
  item: UnknownItem;
  value: string;
  onChange: (v: string) => void;
  uploadHref: string;
}) {
  return (
    <li className="flex flex-wrap items-start gap-x-6 gap-y-3 px-[18px] py-4">
      <div className="min-w-[260px] flex-1">
        <p className="font-mono text-[13px] font-medium [overflow-wrap:anywhere]">{nameOf(item)}</p>
        {titleRepeatsName(item) ? null : (
          <p className="mt-0.5 text-control font-medium">{item.title}</p>
        )}
        <p className="mt-0.5 max-w-[72ch] text-caption break-words text-ink-3">{item.detail}</p>
        {item.rescan_hint ? (
          <p className="code mt-2 inline-block text-[11.5px] whitespace-normal">
            {item.rescan_hint}
          </p>
        ) : null}
      </div>
      <div className="w-[240px]">
        {item.fill ? (
          <FillField item={item} value={value} onChange={onChange} />
        ) : item.depends_on_vars.length > 0 ? (
          <span className="text-caption text-ink-3">Fills with the variable above</span>
        ) : item.group === "not_priced" ? (
          <Link href={uploadHref} className="btn sm no-underline">
            <Upload aria-hidden size={12} />
            Upload again
          </Link>
        ) : (
          <span className="text-caption text-ink-3">Nothing to fill</span>
        )}
      </div>
    </li>
  );
}
