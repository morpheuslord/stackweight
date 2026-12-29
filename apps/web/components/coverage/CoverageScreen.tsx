"use client";

import { ArrowRight } from "lucide-react";
import Link from "next/link";
import { useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Note } from "@/components/ui/Note";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { Ring } from "@/components/ui/Ring";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { useProject } from "@/lib/api/hooks/projects";
import { useCreateScenario, useEvaluation, useScenarios, useUnknowns } from "@/lib/api/hooks/scans";
import type { Scenario, ScenarioInput } from "@/lib/api/types";
import { withoutPrice } from "@/lib/coverage";
import { costTotal, count, percent, signedMoney } from "@/lib/format";
import { useSettle } from "@/lib/motion";
import { mergeUsage, review } from "@/lib/review";
import { toast } from "@/lib/toast";
import { buildFills, fillCount, type Fills } from "./fills";
import { ReviewSections } from "./ReviewSections";

function inputOf(s: Scenario): ScenarioInput {
  return {
    name: s.name,
    overrides: s.overrides,
    toggles: s.toggles,
    added_resources: s.added_resources,
    unknown_fills: s.unknown_fills,
    usage: s.usage ?? {},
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
    usage: mergeUsage(input.usage, fills.usage),
  };
}

/**
 * What there is to check in the latest scan: usage figures, values the code leaves open and what
 * has no price. Applying what was filled in saves it as a new scenario; the scan itself stays as
 * it was read.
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
  const before = useEvaluation(scanId, baseline?.id, input);
  const b = before.data?.estimate;
  const found = useMemo(() => review(items, b), [items, b]);
  const fills = useMemo(() => buildFills(items, values, found.figures), [items, values, found]);
  const n = fillCount(fills);
  const filled = useMemo(() => (input ? withFills(input, fills) : undefined), [input, fills]);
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
        lede="What the price rests on and what it leaves out. Give a figure or a value to see its effect at once."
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
            <QueryState
              query={unknowns}
              what="the coverage list"
              empty={
                b && found.count + found.notes.length + found.others.length === 0
                  ? "Everything in this scan is priced from code."
                  : null
              }
            >
              <ReviewSections
                review={found}
                estimate={b}
                values={values}
                onChange={(field, v) => {
                  setValues((prev) => ({ ...prev, [field]: v }));
                }}
                canFill={canSave}
              />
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
                    <dt>To review</dt>
                    <dd className="fig">{count(found.count)}</dd>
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
