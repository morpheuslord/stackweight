"use client";

import { useId, useState } from "react";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { Button } from "@/components/ui/Button";
import { Meter } from "@/components/ui/Meter";
import type { ClassSuggestion } from "@/lib/api/types";
import { dimensionName } from "@/lib/dimensions";
import { count, money, percent } from "@/lib/format";
import { bandOf } from "@/lib/lenses/bands";

/** "+$118/mo", "−$40/mo", or "price unknown" when either price is missing. Never $0 for unknown. */
export function CostDelta({ delta }: { delta: number | null }) {
  if (delta === null) return <span className="text-caption text-ink-3">price unknown</span>;
  const rounded = Math.round(delta);
  if (rounded === 0) return <span className="fig font-semibold text-ink-2">±$0/mo</span>;
  return (
    <span className={`fig font-semibold ${rounded > 0 ? "up" : "down"}`}>
      {rounded > 0 ? "+" : "−"}
      {money(Math.abs(rounded))}/mo
    </span>
  );
}

/** Band swatch (pattern and colour) with the printed percentage, compact for the table. */
function UtilCell({ util, title }: { util: number | null; title?: string | null }) {
  if (util === null)
    return (
      <span className="text-caption text-ink-3" title={title ?? undefined}>
        unknown
      </span>
    );
  const band = bandOf(util);
  return (
    <span className="inline-flex items-center gap-1.5">
      <BandSwatch band={band} className="size-2.5 flex-none" />
      <span className={`fig font-semibold t-${band}`}>{percent(util)}</span>
    </span>
  );
}

/** A table cell's cost change: "+$130", or "unknown" in words, never $0 for unknown. */
function DeltaCell({ delta }: { delta: number | null }) {
  if (delta === null) return <span className="text-caption text-ink-3">unknown</span>;
  const rounded = Math.round(delta);
  if (rounded === 0) return <span className="fig text-ink-2">±$0</span>;
  return (
    <span className={`fig font-semibold ${rounded > 0 ? "up" : "down"}`}>
      {rounded > 0 ? "+" : "−"}
      {money(Math.abs(rounded))}
    </span>
  );
}

/** Bigger classes with their capacity, resulting utilisation and cost, cheapest fit marked. */
export function ClassTable({ suggestion, id }: { suggestion: ClassSuggestion; id?: string }) {
  const dimension = suggestion.dimension ? dimensionName(suggestion.dimension) : "load";
  return (
    <table id={id} className="mt-3 w-full text-control">
      <caption className="sr-only">
        Classes compared on {dimension} at peak, with the monthly cost now and the change for each
        class
      </caption>
      <thead>
        <tr className="text-left text-caption text-ink-3">
          <th scope="col" className="py-1 font-medium">
            Class
          </th>
          <th scope="col" className="py-1 text-right font-medium">
            Capacity
          </th>
          <th scope="col" className="py-1 pl-3 font-medium">
            Peak
          </th>
          <th scope="col" className="py-1 text-right font-medium">
            Monthly
          </th>
        </tr>
      </thead>
      <tbody>
        {suggestion.current_class ? (
          <tr className="border-t border-line">
            <th scope="row" className="py-2 text-left font-normal">
              <span className="font-mono text-[12px]">{suggestion.current_class}</span>
              <span className="block text-caption text-ink-3">now</span>
            </th>
            <td className="fig py-2 text-right text-ink-3">{count(suggestion.current_capacity)}</td>
            <td className="py-2 pl-3">
              <UtilCell util={suggestion.current_util_peak} />
            </td>
            <td className="fig py-2 text-right text-ink-2">
              {suggestion.current_monthly === null ? (
                <span className="text-caption text-ink-3">unknown</span>
              ) : (
                money(suggestion.current_monthly)
              )}
            </td>
          </tr>
        ) : null}
        {suggestion.options.map((o) => {
          const picked = suggestion.suggested?.instance_class === o.instance_class;
          return (
            <tr
              key={o.instance_class}
              className={`border-t border-line ${picked ? "bg-select" : ""}`}
            >
              <th scope="row" className="py-2 text-left font-normal">
                <span className="font-mono text-[12px]">{o.instance_class}</span>
                {picked ? <span className="block text-caption text-ink-2">suggested</span> : null}
              </th>
              <td className="fig py-2 text-right text-ink-3">
                {o.capacity === null ? (
                  <span className="text-caption">unknown</span>
                ) : (
                  count(o.capacity)
                )}
              </td>
              <td className="py-2 pl-3">
                <UtilCell util={o.util_peak} title={o.reason} />
              </td>
              <td className="py-2 text-right">
                <DeltaCell delta={o.delta} />
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

interface ClassSuggestionCardProps {
  suggestion: ClassSuggestion;
  canApply: boolean;
  /** Sets the class as a scenario override, the same edit the attribute picker makes. */
  onApply: (attribute: string, instanceClass: string) => void;
}

/**
 * "Try a bigger class": the cheapest class that brings the busiest dimension under the target,
 * with its cost change and resulting load, or why there is none. The table compares the rest.
 */
export function ClassSuggestionCard({ suggestion, canApply, onApply }: ClassSuggestionCardProps) {
  const [open, setOpen] = useState(false);
  const tableId = useId();
  const s = suggestion.suggested;
  const dimension = suggestion.dimension ? dimensionName(suggestion.dimension) : "load";
  const attribute = suggestion.attribute;
  const compare = suggestion.options.length ? (
    <button
      type="button"
      className="link text-caption"
      aria-expanded={open}
      aria-controls={open ? tableId : undefined}
      onClick={() => {
        setOpen((v) => !v);
      }}
    >
      {open ? "Hide classes" : "Compare classes"}
    </button>
  ) : null;
  return (
    <section
      aria-label="Try a bigger class"
      className="mt-4 rounded-[10px] border border-line-2 bg-surface-2 px-3.5 py-3"
    >
      {s ? (
        <>
          <div className="flex items-center gap-2">
            <h3 className="text-[15px] font-semibold text-ink">
              Try <span className="font-mono text-[13.5px]">{s.instance_class}</span>
            </h3>
            <span className="flex-1" />
            <CostDelta delta={s.delta} />
          </div>
          <div className="mt-2.5 flex items-center gap-2.5">
            <span className="w-[76px] shrink-0 text-caption leading-tight text-ink-3">
              {dimension}
            </span>
            <div className="min-w-0 flex-1">
              {s.util_peak === null ? null : (
                <Meter
                  value={s.util_peak}
                  band={bandOf(s.util_peak)}
                  label={percent(s.util_peak)}
                  name={`${dimension} at peak on ${s.instance_class}`}
                />
              )}
            </div>
          </div>
          {s.monthly === null ? (
            <p className="mt-2 text-caption text-ink-3">
              No price was found for {s.instance_class}, so its cost is unknown.
            </p>
          ) : null}
          <div className="mt-3 flex items-center gap-3">
            {canApply && attribute ? (
              <Button
                size="sm"
                onClick={() => {
                  onApply(attribute, s.instance_class);
                }}
              >
                Apply as a scenario
              </Button>
            ) : null}
            <span className="flex-1" />
            {compare}
          </div>
        </>
      ) : (
        <>
          <h3 className="text-[15px] font-semibold text-ink">No bigger class suggested</h3>
          <p className="mt-1.5 text-caption text-ink-2">{suggestion.reason}</p>
          {compare ? <div className="mt-2 flex justify-end">{compare}</div> : null}
        </>
      )}
      {open ? <ClassTable suggestion={suggestion} id={tableId} /> : null}
    </section>
  );
}
