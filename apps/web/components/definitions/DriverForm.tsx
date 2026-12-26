"use client";

import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import { NumberField } from "@/components/ui/NumberField";
import { Panel } from "@/components/ui/Panel";
import type { DriverDef } from "@/lib/definitions/yamlDoc";

interface DriverFormProps {
  drivers: DriverDef[];
  onField: (
    name: string,
    field: "kind" | "value" | "per" | "every",
    value: string | number,
  ) => void;
  onAdd: () => void;
}

/** Drivers as rows. Each change edits that node of the YAML document. */
export function DriverForm({ drivers, onField, onAdd }: DriverFormProps) {
  return (
    <Panel
      ruled
      title="Drivers"
      actions={
        <Button size="sm" onClick={onAdd}>
          Add driver
        </Button>
      }
    >
      <table className="w-full text-caption">
        <caption className="sr-only">Drivers</caption>
        <thead>
          <tr className="text-left text-ink-3">
            <th scope="col" className="pb-1 font-medium">
              Name
            </th>
            <th scope="col" className="pb-1 font-medium">
              Kind
            </th>
            <th scope="col" className="pb-1 font-medium">
              Value
            </th>
            <th scope="col" className="pb-1 font-medium max-sm:hidden">
              Per, every
            </th>
          </tr>
        </thead>
        <tbody>
          {drivers.map((d) => (
            <tr key={d.name} className="border-t border-line">
              <th scope="row" className="py-1.5 pr-2 text-left font-mono font-normal text-ink">
                {d.name}
                {/* A phone has no room for a column of its own. */}
                {d.kind === "rate" ? (
                  <span className="block font-sans text-ink-3 sm:hidden">
                    {rateBasis(d.per, d.every)}
                  </span>
                ) : null}
              </th>
              <td className="py-1.5 pr-2">
                <Select
                  aria-label={`${d.name} kind`}
                  value={d.kind}
                  onChange={(e) => {
                    onField(d.name, "kind", e.target.value);
                  }}
                  className="h-8 min-w-[78px] text-caption"
                >
                  <option value="count">count</option>
                  <option value="rate">rate</option>
                </Select>
              </td>
              <td className="w-[92px] py-1.5 sm:w-[110px] sm:pr-2">
                <NumberField
                  aria-label={`${d.name} value`}
                  value={d.value}
                  onCommit={(v) => {
                    onField(d.name, "value", v);
                  }}
                  className="h-8 text-body"
                />
              </td>
              <td className="py-1.5 text-ink-2 max-sm:hidden">
                {d.kind === "rate" ? rateBasis(d.per, d.every) : "n/a"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

/** "per daily_active_users, every day", or "every second" for a rate with no base driver. */
export function rateBasis(per: string | null, every: string | null): string {
  const each = `every ${every ?? "second"}`;
  return per ? `per ${per}, ${each}` : each;
}
