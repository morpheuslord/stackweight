"use client";

import { FileCode2, Info, RotateCcw } from "lucide-react";
import Link from "next/link";
import { useId, type ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import { NumberField } from "@/components/ui/NumberField";
import type { LoadInputs, LoadResult } from "@/lib/api/types";
import type { DriverDef } from "@/lib/definitions/yamlDoc";
import { count } from "@/lib/format";
import {
  HOURS,
  profileFor,
  profileId,
  profileValues,
  TIME_PROFILES,
} from "@/lib/scenario/timeProfiles";
import { DriverInput } from "./DriverInput";

interface DriversPanelProps {
  /** Which environment the code was read for, above the drivers. */
  environment?: ReactNode;
  drivers: DriverDef[];
  inputs: LoadInputs;
  load: LoadResult | undefined;
  definitionsHref: string;
  definitionLabel: string;
  onDriver: (name: string, value: number) => void;
  onLoad: (patch: Partial<Omit<LoadInputs, "drivers">>) => void;
  /** Throws away the edits; shown once there are any. */
  onReset?: (() => void) | undefined;
  dirty?: boolean;
  scenarioName?: string;
}

/** The 24 hourly multipliers in effect: the scenario's own, a named shape's, or flat. */
function hourly(values: readonly number[] | null): number[] {
  if (values?.length === HOURS) return [...values];
  return Array.from({ length: HOURS }, () => 1);
}

/** Business inputs for the scenario, from the definition set. */
export function DriversPanel({
  environment,
  drivers,
  inputs,
  load,
  definitionsHref,
  definitionLabel,
  onDriver,
  onLoad,
  onReset,
  dirty = false,
  scenarioName = "this scenario",
}: DriversPanelProps) {
  const business = drivers.filter((d) => d.name !== "peak_factor");
  const definedPeak = drivers.find((d) => d.name === "peak_factor")?.value ?? 1;
  const profile = profileId(inputs.time_profile);
  const peakId = useId();
  const profileSelect = useId();
  const hours = hourly(
    inputs.time_profile ??
      (profile && profile !== "custom"
        ? (() => {
            const shape = TIME_PROFILES.find((t) => t.id === profile);
            return shape ? profileValues(shape) : null;
          })()
        : null),
  );
  const top = Math.max(...hours);
  const low = Math.min(...hours);
  const peakHour = hours.indexOf(top);
  return (
    <div className="flex flex-col">
      {environment}
      <section
        aria-labelledby="drivers-heading"
        className="flex flex-col gap-5 border-b border-line p-[18px]"
      >
        <div className="flex items-center gap-2">
          <h2 id="drivers-heading" className="text-[14.5px] font-semibold">
            Drivers
          </h2>
          <span className="flex-1" />
          <Link
            href={definitionsHref}
            className="rounded-chip bg-surface-3 px-2 py-0.5 font-mono text-[11px] text-ink-2 no-underline hover:text-ink"
            title="Definition set"
          >
            {definitionLabel}
          </Link>
        </div>
        {business.map((d) => (
          <DriverInput
            key={d.name}
            driver={d}
            value={inputs.drivers[d.name] ?? d.value}
            perSecond={
              d.kind === "rate"
                ? (load?.drivers.find((x) => x.name === d.name)?.per_second ?? null)
                : null
            }
            onChange={(v) => {
              onDriver(d.name, v);
            }}
          />
        ))}
        <div className="flex flex-col gap-2">
          <div className="flex items-center gap-2">
            <span aria-hidden className="min-w-0 flex-1">
              <span className="font-mono text-[13px] font-medium">peak_factor</span>
              <span className="ml-1.5 text-caption text-ink-3">×</span>
            </span>
            <NumberField
              id={peakId}
              aria-label="Peak factor"
              aria-describedby={`${peakId}-hint`}
              value={inputs.peak_factor ?? definedPeak}
              min={1}
              max={20}
              onCommit={(v) => {
                onLoad({ peak_factor: v });
              }}
              className="sm h-[30px] w-[76px]"
            />
          </div>
          <p id={`${peakId}-hint`} className="text-caption text-ink-3">
            Sets utilisation and bottlenecks. Monthly cost uses average load.
          </p>
        </div>
      </section>
      <section
        aria-labelledby="profile-heading"
        className="flex flex-col gap-3 border-b border-line p-[18px]"
      >
        <div className="flex items-center gap-2">
          <h2 id="profile-heading" className="flex-1 text-[14.5px] font-semibold">
            <label htmlFor={profileSelect}>Time profile</label>
          </h2>
          <Select
            id={profileSelect}
            compact
            value={profile}
            className="w-[128px]"
            onChange={(e) => {
              if (e.target.value === "custom") return;
              onLoad({ time_profile: profileFor(e.target.value) });
            }}
          >
            <option value="">Flat</option>
            {TIME_PROFILES.map((shape) => (
              <option key={shape.id} value={shape.id}>
                {shape.label}
              </option>
            ))}
            {profile === "custom" ? <option value="custom">From the scenario</option> : null}
          </Select>
        </div>
        <div aria-hidden className="flex h-11 items-end gap-px">
          {hours.map((h, i) => (
            <span
              key={i}
              className={i === peakHour ? "flex-1 bg-ink" : "flex-1 bg-line-strong/60"}
              style={{ height: `${String(Math.max(6, (h / top) * 100))}%` }}
            />
          ))}
        </div>
        <div aria-hidden className="flex justify-between font-mono text-[10px] text-ink-3">
          <span>00</span>
          <span>06</span>
          <span>12</span>
          <span>18</span>
          <span>23</span>
        </div>
        <p className="text-caption text-ink-3">
          {top === low
            ? "Flat: every hour carries the average load."
            : `Peak hour ${String(peakHour).padStart(2, "0")}:00 carries ${count(top)}× the average, the night trough ${String(Math.round(low * 100) / 100)}×.`}
        </p>
      </section>
      <div className="flex flex-col gap-3 p-[18px]">
        <div className="note">
          <Info aria-hidden size={14} />
          <span>
            {dirty
              ? `These edits are a draft of ${scenarioName}. Save it as a scenario to keep or share it.`
              : `Edits make a draft of ${scenarioName}. Save it as a scenario to keep or share it.`}
          </span>
        </div>
        <div className="flex items-center gap-2">
          {onReset ? (
            <Button variant="ghost" size="sm" onClick={onReset} disabled={!dirty}>
              <RotateCcw aria-hidden size={13} />
              Reset
            </Button>
          ) : null}
          <span className="flex-1" />
          <Link href={definitionsHref} className="btn sm no-underline">
            <FileCode2 aria-hidden size={13} />
            Edit definitions
          </Link>
        </div>
      </div>
    </div>
  );
}
