"use client";

import { useId } from "react";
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

/** A driver with a number field and a logarithmic slider. Rates also show the per-second total. */
export function DriverInput({ driver, value, perSecond, onChange }: DriverInputProps) {
  const id = useId();
  const [min, max] = RANGE[driver.kind];
  const unit =
    driver.kind === "rate" ? `per ${driver.per ?? "entity"} per ${driver.every ?? "second"}` : null;
  const label = driver.name.replaceAll("_", " ");
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="text-caption font-medium text-ink">
          {label}
        </label>
        {unit ? <span className="text-micro text-ink-3">{unit}</span> : null}
      </div>
      <NumberField id={id} value={value} min={0} onCommit={onChange} />
      <input
        type="range"
        aria-label={`${label}, logarithmic scale`}
        aria-valuetext={`${count(value)}${unit ? ` ${unit}` : ""}`}
        min={0}
        max={STEPS}
        value={toPosition(value || min, min, max)}
        onChange={(e) => {
          onChange(fromPosition(Number(e.target.value), min, max));
        }}
        className="w-full accent-[var(--accent)]"
      />
      <div className="flex justify-between text-micro text-ink-3" aria-hidden>
        <span>{count(min)}</span>
        <span>{count(max)}</span>
      </div>
      {perSecond !== null ? (
        <p className="text-caption text-ink-2" data-testid={`per-second-${driver.name}`}>
          <span className="tnum font-semibold text-ink">{count(perSecond)}</span> per second in
          total
        </p>
      ) : null}
    </div>
  );
}
