"use client";

import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Drawer } from "@/components/ui/Drawer";
import type { Evaluation, UnknownItem } from "@/lib/api/types";
import { money } from "@/lib/format";
import { review } from "@/lib/review";
import { CoverageScore } from "./CoverageScore";
import { buildFills, fillCount, type Fills } from "./fills";
import { ReviewSections } from "./ReviewSections";

interface UnknownsDrawerProps {
  open: boolean;
  onClose: () => void;
  items: UnknownItem[];
  evaluation: Evaluation;
  scenarioName: string;
  onApply: (fills: Fills) => void;
}

/** What there is to check in the scan and the scenario, with fields to fill it in. */
export function UnknownsDrawer({
  open,
  onClose,
  items,
  evaluation,
  scenarioName,
  onApply,
}: UnknownsDrawerProps) {
  const [values, setValues] = useState<Record<string, string>>({});
  const found = useMemo(() => review(items, evaluation.estimate), [items, evaluation.estimate]);
  const fills = useMemo(() => buildFills(items, values, found.figures), [items, values, found]);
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
      <div className="mt-7 flex flex-col gap-6">
        <ReviewSections
          review={found}
          estimate={evaluation.estimate}
          values={values}
          onChange={(field, v) => {
            setValues((prev) => ({ ...prev, [field]: v }));
          }}
          canFill
          level={3}
        />
      </div>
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
