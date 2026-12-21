"use client";

import Link from "next/link";
import { Field, Select } from "@/components/ui/Field";
import { NumberField } from "@/components/ui/NumberField";
import type { LoadInputs, LoadResult } from "@/lib/api/types";
import type { DriverDef } from "@/lib/definitions/yamlDoc";
import { profileFor, profileId, TIME_PROFILES } from "@/lib/scenario/timeProfiles";
import { DriverInput } from "./DriverInput";

interface DriversPanelProps {
  drivers: DriverDef[];
  inputs: LoadInputs;
  load: LoadResult | undefined;
  definitionsHref: string;
  definitionLabel: string;
  onDriver: (name: string, value: number) => void;
  onLoad: (patch: Partial<Omit<LoadInputs, "drivers">>) => void;
}

/** Business inputs for the scenario, from the definition set. */
export function DriversPanel({
  drivers,
  inputs,
  load,
  definitionsHref,
  definitionLabel,
  onDriver,
  onLoad,
}: DriversPanelProps) {
  const business = drivers.filter((d) => d.name !== "peak_factor");
  const definedPeak = drivers.find((d) => d.name === "peak_factor")?.value ?? 1;
  const profile = profileId(inputs.time_profile);
  return (
    <div className="flex flex-col gap-5 p-4">
      <div>
        <h2 className="type-heading text-h3">Load drivers</h2>
        <p className="mt-0.5 text-caption text-ink-3">
          Definition set{" "}
          <Link
            href={definitionsHref}
            className="font-medium text-accent underline underline-offset-4"
          >
            {definitionLabel}
          </Link>
        </p>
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
      <Field
        label="Peak factor"
        hint="Sets utilisation and bottlenecks. Monthly cost uses average load."
      >
        {({ id, describedBy }) => (
          <NumberField
            id={id}
            aria-describedby={describedBy}
            value={inputs.peak_factor ?? definedPeak}
            min={1}
            max={20}
            onCommit={(v) => {
              onLoad({ peak_factor: v });
            }}
          />
        )}
      </Field>
      <Field label="Time profile">
        {({ id }) => (
          <Select
            id={id}
            value={profile}
            onChange={(e) => {
              if (e.target.value === "custom") return;
              onLoad({ time_profile: profileFor(e.target.value) });
            }}
          >
            <option value="">Flat across the day</option>
            {TIME_PROFILES.map((shape) => (
              <option key={shape.id} value={shape.id}>
                {shape.label}
              </option>
            ))}
            {profile === "custom" ? (
              <option value="custom">Hourly values from the scenario</option>
            ) : null}
          </Select>
        )}
      </Field>
    </div>
  );
}
