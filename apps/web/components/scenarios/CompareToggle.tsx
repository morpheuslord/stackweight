"use client";

import { Select } from "@/components/ui/Field";
import { Switch } from "@/components/ui/Switch";
import type { Scenario } from "@/lib/api/types";

interface CompareToggleProps {
  scenarios: Scenario[];
  value: string | null;
  onChange: (id: string | null) => void;
}

/** Turns compare mode on against another scenario of the same scan. */
export function CompareToggle({ scenarios, value, onChange }: CompareToggleProps) {
  return (
    <div className="flex items-center gap-2 pb-1.5">
      <Switch
        checked={value !== null}
        onChange={(on) => {
          onChange(on ? (scenarios[0]?.id ?? null) : null);
        }}
        label="Compare"
        disabled={!scenarios.length}
      />
      {value !== null ? (
        <Select
          aria-label="Compare with"
          value={value}
          onChange={(e) => {
            onChange(e.target.value);
          }}
          className="h-8 w-[180px] text-caption"
        >
          {scenarios.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </Select>
      ) : null}
    </div>
  );
}
