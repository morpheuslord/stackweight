"use client";

import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Drawer } from "@/components/ui/Drawer";
import type { Evaluation, UnknownGroupReason, UnknownItem } from "@/lib/api/types";
import { money } from "@/lib/format";
import { CoverageScore } from "./CoverageScore";
import { FillField } from "./FillField";
import { buildFills, fillCount, type Fills } from "./fills";

const GROUPS: { key: UnknownGroupReason; title: string }[] = [
  { key: "variable_without_value", title: "Variables without a value" },
  { key: "usage_not_provided", title: "Usage not provided" },
  { key: "not_priced", title: "Not priced" },
  { key: "assumption", title: "Assumptions" },
];

interface UnknownsDrawerProps {
  open: boolean;
  onClose: () => void;
  items: UnknownItem[];
  evaluation: Evaluation;
  scenarioName: string;
  onApply: (fills: Fills) => void;
}

/** Every unpriced or assumed item, grouped by reason, with fields to fill it in. */
export function UnknownsDrawer({
  open,
  onClose,
  items,
  evaluation,
  scenarioName,
  onApply,
}: UnknownsDrawerProps) {
  const [values, setValues] = useState<Record<string, string>>({});
  const fills = useMemo(() => buildFills(items, values), [items, values]);
  const n = fillCount(fills);
  const hidden = evaluation.estimate.hidden;
  return (
    <Drawer
      open={open}
      onClose={onClose}
      title="Coverage and unknowns"
      description={`Values you fill here are saved to the scenario "${scenarioName}".`}
      actions={
        <Button
          variant="primary"
          disabled={n === 0}
          onClick={() => {
            onApply(fills);
            setValues({});
          }}
        >
          {n === 0 ? "Apply fills" : `Apply ${String(n)} ${n === 1 ? "fill" : "fills"}`}
        </Button>
      }
    >
      <CoverageScore coverage={evaluation.estimate.coverage} />
      {GROUPS.map((g) => {
        const group = items.filter((i) => i.group === g.key);
        if (group.length === 0) return null;
        return (
          <section key={g.key} aria-labelledby={`unknowns-${g.key}`} className="mt-7">
            <h3 id={`unknowns-${g.key}`} className="type-heading text-h2">
              {g.title} <span className="text-ink-3">({group.length})</span>
            </h3>
            <ul className="mt-3 flex flex-col divide-y divide-line border-y border-line">
              {group.map((item) => (
                <li key={item.id} className="flex flex-col gap-2 py-3">
                  <div className="flex flex-wrap items-baseline gap-2">
                    <span className="font-medium text-ink">{item.title}</span>
                    {item.address ? (
                      <code className="text-caption text-ink-3">{item.address}</code>
                    ) : null}
                  </div>
                  <p className="max-w-[72ch] text-caption text-ink-2">{item.detail}</p>
                  {item.rescan_hint ? (
                    <p className="max-w-[72ch] text-caption text-ink-3">{item.rescan_hint}</p>
                  ) : null}
                  <FillField
                    item={item}
                    value={values[item.id] ?? ""}
                    onChange={(v) => {
                      setValues((prev) => ({ ...prev, [item.id]: v }));
                    }}
                  />
                </li>
              ))}
            </ul>
          </section>
        );
      })}
      {hidden.length > 0 ? (
        <section aria-labelledby="unknowns-hidden" className="mt-7">
          <h3 id="unknowns-hidden" className="type-heading text-h2">
            Hidden costs found
          </h3>
          <ul className="mt-3 flex flex-col divide-y divide-line border-y border-line">
            {hidden.map((h) => (
              <li key={h.rule_id} className="flex flex-wrap items-baseline gap-2 py-3">
                <span className="font-medium text-ink">{h.title}</span>
                <span className="type-figure text-ink">{money(h.monthly)}</span>
                {h.included_in ? <Badge>Included in {h.included_in}</Badge> : null}
                <p className="w-full max-w-[72ch] text-caption text-ink-2">{h.detail}</p>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </Drawer>
  );
}
