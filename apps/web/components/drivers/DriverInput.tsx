"use client";

import { useId, type CSSProperties } from "react";
import type { DriverDef } from "@/lib/definitions/yamlDoc";
import { NumberField } from "@/components/ui/NumberField";
import { count } from "@/lib/format";
import { fromPosition, STEPS, toPosition } from "./logScale";

interface DriverInputProps {
  driver: DriverDef;
  value: number;
  /** For rates: the resulting events per second across all entities. */
  perSecond: number | null;
  onChange: (value: number) => void;
}

const RANGE: Record<DriverDef["kind"], [number, number]> = {
  count: [10, 1_000_000],
  rate: [0.01, 100],
};

const short = (n: number) =>
  n >= 1_000_000 ? `${String(n / 1_000_000)}M` : n >= 1000 ? `${String(n / 1000)}k` : String(n);

/** Powers of ten from min to max, for the slider's scale. */
export function decades(min: number, max: number): number[] {
  const out: number[] = [];
  for (let e = Math.round(Math.log10(min)); 10 ** e <= max * 1.0001; e++) out.push(10 ** e);
  return out;
}

/**
 * A driver: its name and kind, a number field, and a logarithmic slider drawn as a scale with
 * a tick per decade. Rates also print the per-second total across every entity.
 */
export function DriverInput({ driver, value, perSecond, onChange }: DriverInputProps) {
  const id = useId();
  const [min, max] = RANGE[driver.kind];
  const unit =
    driver.kind === "rate" ? `per ${driver.per ?? "entity"} per ${driver.every ?? "second"}` : null;
  const label = driver.name.replaceAll("_", " ");
  const pos = toPosition(value || min, min, max);
  const fill = `${String((pos / STEPS) * 100)}%`;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-2">
        <span aria-hidden className="min-w-0 flex-1">
          <span className="font-mono text-[13px] font-medium break-words text-ink">
            {driver.name}
          </span>{" "}
          <span className="text-caption whitespace-nowrap text-ink-3">
            {driver.kind === "rate" ? `a ${driver.every ?? "second"}` : "count"}
          </span>
        </span>
        <NumberField
          id={id}
          aria-label={label}
          value={value}
          min={0}
          onCommit={onChange}
          className="sm h-[30px] w-[76px] text-right"
        />
      </div>
      <input
        type="range"
        aria-label={`${label}, logarithmic scale`}
        aria-valuetext={`${count(value)}${unit ? ` ${unit}` : ""}`}
        min={0}
        max={STEPS}
        value={pos}
        onChange={(e) => {
          onChange(fromPosition(Number(e.target.value), min, max));
        }}
        className="sw-range"
        style={{ "--fill": fill } as CSSProperties}
      />
      <div aria-hidden className="relative h-4 font-mono text-[10px] text-ink-3">
        {decades(min, max).map((d) => {
          const at = (toPosition(d, min, max) / STEPS) * 100;
          return (
            <span
              key={d}
              className="absolute top-0 -translate-x-1/2 before:mx-auto before:mb-0.5 before:block before:h-1 before:w-px before:bg-line-strong first:translate-x-0 last:-translate-x-full"
              style={{ left: `${String(at)}%` }}
            >
              {short(d)}
            </span>
          );
        })}
      </div>
      {perSecond !== null ? (
        <p className="text-caption text-ink-3" data-testid={`per-second-${driver.name}`}>
          Total <span className="fig font-semibold text-ink">{count(perSecond)}</span> per second
        </p>
      ) : null}
    </div>
  );
}
