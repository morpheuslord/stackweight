"use client";

import { ChevronRight } from "lucide-react";
import { forwardRef } from "react";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { ScrollBox } from "@/components/ui/ScrollBox";
import { useClassSuggestion } from "@/lib/api/hooks/scans";
import type { Evaluation, GraphView, ScenarioInput } from "@/lib/api/types";
import { CLASS_ATTRIBUTES } from "@/lib/diagram/classes";
import { LENS_LABEL, LENS_ORDER, type LensId } from "@/lib/lenses/types";
import { useDebouncedValue } from "@/lib/scenario/debounce";
import { EDIT_DEBOUNCE_MS } from "@/lib/scenario/useScenarioEditor";
import { plain, summaryFor, type Point, type Sentence, type Summary } from "@/lib/summary";

interface StackSummaryProps {
  view: GraphView;
  evaluation: Evaluation;
  /** The active views of the diagram; one summary each, in the switcher's order. */
  lenses: LensId[];
  /** Selects a resource named in the text. */
  onSelect?: (address: string) => void;
  /** For the bigger-class suggestion on the first bottleneck. */
  scanId?: string;
  input?: ScenarioInput;
  settled?: boolean;
}

/** A sentence, with each resource it names as a button that selects that resource. */
export function Prose({
  text,
  onSelect,
}: {
  text: Sentence;
  onSelect?: ((address: string) => void) | undefined;
}) {
  return (
    <>
      {text.map((p, i) =>
        typeof p === "string" ? (
          p
        ) : onSelect ? (
          <button
            // Parts of one sentence never reorder, so the position is a stable key.
            key={i}
            type="button"
            className="link font-medium"
            onClick={() => {
              onSelect(p.ref);
            }}
          >
            {p.text}
          </button>
        ) : (
          <span key={i} className="font-medium text-ink">
            {p.text}
          </span>
        ),
      )}
    </>
  );
}

const TONE_LABEL = { error: "Needs attention: ", warn: "Check: " } as const;

function PointItem({
  point,
  onSelect,
}: {
  point: Point;
  onSelect?: StackSummaryProps["onSelect"];
}) {
  const tone = point.tone ?? "plain";
  return (
    <li className="flex gap-2.5 py-1">
      {tone === "plain" ? (
        <span aria-hidden className="mt-[9px] h-px w-2 shrink-0 bg-ink-3" />
      ) : (
        <BandSwatch
          band={tone === "error" ? "high" : "mid"}
          className="mt-[5px] size-2.5 shrink-0"
        />
      )}
      <span className="min-w-0">
        {tone === "plain" ? null : <span className="sr-only">{TONE_LABEL[tone]}</span>}
        <Prose text={point.text} onSelect={onSelect} />
      </span>
    </li>
  );
}

function SummaryBlock({
  summary,
  onSelect,
  level,
}: {
  summary: Summary;
  onSelect?: StackSummaryProps["onSelect"];
  level: "h2" | "h3";
}) {
  const Heading = level;
  const Sub = level === "h2" ? "h3" : "h4";
  return (
    <section aria-label={`${summary.title} summary`} className="pt-4 first:pt-0">
      {level === "h3" ? (
        <Heading className="mb-1.5 text-[15px] font-semibold text-ink">{summary.title}</Heading>
      ) : null}
      <p
        className="text-body leading-relaxed text-ink"
        data-testid={`summary-lead-${summary.title}`}
      >
        <Prose text={summary.lead} onSelect={onSelect} />
      </p>
      {summary.sections.map((s) => (
        <div key={s.title} className="pt-4">
          <Sub className="mb-1 text-caption font-medium text-ink-3">{s.title}</Sub>
          <ul className="text-caption leading-relaxed text-ink-2">
            {s.points.map((p) => (
              <PointItem key={plain(p.text)} point={p} onSelect={onSelect} />
            ))}
          </ul>
        </div>
      ))}
      {summary.details.map((d) =>
        d.rows.length ? (
          <details key={d.caption} className="group mt-4 border-t border-line pt-2.5">
            <summary className="flex cursor-pointer list-none items-center gap-1.5 rounded-sm text-caption font-medium text-ink-2 [&::-webkit-details-marker]:hidden">
              <ChevronRight
                aria-hidden
                size={13}
                className="transition-transform group-open:rotate-90 motion-reduce:transition-none"
              />
              The figures behind this: {d.caption.toLowerCase()}
            </summary>
            <ScrollBox label={d.caption} className="mt-2">
              <table className="w-full font-mono text-[11px] text-ink-2">
                <caption className="sr-only">{d.caption}</caption>
                <thead>
                  <tr className="text-left text-ink-3">
                    {d.headers.map((h) => (
                      <th key={h} scope="col" className="py-1 pr-2 font-medium">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {d.rows.map((row) => (
                    <tr key={row.join("|")} className="border-t border-line">
                      {row.map((c, i) => (
                        <td key={i} className="py-1 pr-2 align-top break-all">
                          {c}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollBox>
          </details>
        ) : null,
      )}
    </section>
  );
}

/**
 * The whole stack in plain sentences for the diagram's active view: Load, Cost, Bottlenecks
 * or Division (several when views are combined). Raw figures sit behind an expander.
 */
export const StackSummary = forwardRef<HTMLHeadingElement, StackSummaryProps>(function StackSummary(
  { view, evaluation, lenses, onSelect, scanId, input, settled = true },
  headingRef,
) {
  const active = LENS_ORDER.filter((l) => lenses.includes(l));
  const shown = active.length ? active : (["load"] as LensId[]);
  // The first bottleneck may have a bigger class to suggest.
  const first = evaluation.load.bottlenecks[0];
  const firstType = view.resources.find((r) => r.address === first?.address)?.type;
  const wantSuggestion =
    shown.includes("bottlenecks") &&
    Boolean(scanId && input && first && firstType && CLASS_ATTRIBUTES[firstType]);
  const debounced = useDebouncedValue(input, EDIT_DEBOUNCE_MS);
  const suggestion = useClassSuggestion(
    scanId ?? "",
    first?.address ?? "",
    debounced,
    wantSuggestion && settled,
  );
  const title =
    shown.length === 1 ? `${LENS_LABEL[shown[0] ?? "load"]} across the stack` : "The whole stack";
  return (
    <div data-testid="stack-summary">
      <p className="text-caption text-ink-3">Whole stack</p>
      <h2 ref={headingRef} tabIndex={-1} className="mt-0.5 mb-3 text-[21px] font-semibold text-ink">
        {title}
      </h2>
      {shown.map((lens) => (
        <SummaryBlock
          key={lens}
          level={shown.length > 1 ? "h3" : "h2"}
          summary={summaryFor(
            lens,
            view,
            evaluation,
            wantSuggestion ? (suggestion.data ?? null) : null,
          )}
          onSelect={onSelect}
        />
      ))}
    </div>
  );
});
