"use client";

import { forwardRef, useState, type ReactNode } from "react";
import { Switch } from "@/components/ui/Switch";
import type { Evaluation, GraphView, JSONValue } from "@/lib/api/types";
import { CLASS_ATTRIBUTES } from "@/lib/diagram/classes";
import { costTotal } from "@/lib/format";
import { AttributeRow } from "./AttributeRow";
import { LineItems } from "./LineItems";
import { LoadTable } from "./LoadTable";
import { WhyTree } from "./WhyTree";

interface InspectorProps {
  view: GraphView;
  evaluation: Evaluation;
  address: string | null;
  overrides: Record<string, Record<string, JSONValue>>;
  canEdit: boolean;
  onOverride: (address: string, attribute: string, value: JSONValue) => void;
  onToggle: (address: string, on: boolean) => void;
}

const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="border-t border-line px-4 py-3">
    <h3 className="mb-1.5 text-caption font-semibold text-ink-2">{title}</h3>
    {children}
  </section>
);

/** The selected resource: attributes with sources, include toggle, load, cost and the why tree. */
export const Inspector = forwardRef<HTMLHeadingElement, InspectorProps>(function Inspector(
  { view, evaluation, address, overrides, canEdit, onOverride, onToggle },
  headingRef,
) {
  const [dimension, setDimension] = useState<string | null>(null);
  const r = view.resources.find((x) => x.address === address);
  if (!r) {
    const ext = view.externals.find((x) => x.id === address);
    return (
      <div className="p-5 text-caption text-ink-3">
        <h2 ref={headingRef} tabIndex={-1} className="type-heading mb-2 text-h3 text-ink">
          {ext ? ext.label : "Inspector"}
        </h2>
        {ext
          ? "Outside the stack. It sends or receives load but has no cost or capacity here."
          : "Select a resource on the diagram, or move to one with the arrow keys, to see its attributes, load and cost."}
      </div>
    );
  }
  const owner = r.derived?.parent ?? r.address;
  const load = evaluation.load.resources[r.address];
  const cost = evaluation.estimate.resources[owner];
  const items = r.derived
    ? []
    : evaluation.estimate.line_items.filter((i) => i.address === r.address);
  const included = cost?.state !== "excluded";
  const dims = load?.dimensions ?? [];
  const active =
    dims.find((d) => d.dimension === dimension) ??
    [...dims].sort((a, b) => (b.utilisation ?? -1) - (a.utilisation ?? -1))[0];
  const classAttr = CLASS_ATTRIBUTES[r.type];
  return (
    <div>
      <header className="flex items-start justify-between gap-3 px-4 py-3">
        <div className="min-w-0">
          <h2 ref={headingRef} tabIndex={-1} className="type-heading text-h2 text-ink">
            {r.label}
          </h2>
          <p className="truncate font-mono text-caption text-ink-3">{r.address}</p>
          {r.derived ? (
            <p className="mt-1 text-caption text-ink-2">
              Derived from {r.derived.parent}. Its cost stays in the parent.
            </p>
          ) : null}
        </div>
        {!r.derived && !r.free ? (
          <Switch
            checked={included}
            disabled={!canEdit}
            onChange={(on) => {
              onToggle(r.address, on);
            }}
            label={included ? "Included" : "Excluded"}
          />
        ) : null}
      </header>
      <Section title="Settings">
        <dl>
          {Object.entries(r.attributes).map(([name, value]) => (
            <AttributeRow
              key={name}
              type={r.type}
              name={name}
              value={value}
              override={overrides[owner]?.[name]}
              editableClass={canEdit && !r.derived && name === classAttr}
              onChange={(v) => {
                onOverride(owner, name, v);
              }}
            />
          ))}
        </dl>
      </Section>
      {dims.length ? (
        <Section title="Load at peak">
          <LoadTable
            dimensions={dims}
            selected={active?.dimension ?? null}
            onSelect={setDimension}
          />
          {active?.capacity !== null && active?.benchmark ? (
            <p className="mt-1.5 text-caption text-ink-3">
              Capacity from {active.benchmark.label}.
            </p>
          ) : null}
        </Section>
      ) : null}
      {active?.trace ? (
        <Section title={`Why ${active.dimension} is at this level`}>
          <ul
            aria-label={`Derivation of ${active.dimension}`}
            className="rounded-control bg-code-bg px-3 py-2.5 font-mono text-[11.5px] leading-relaxed"
          >
            <WhyTree node={active.trace} />
          </ul>
        </Section>
      ) : null}
      <Section
        title={`Monthly cost${
          cost
            ? `, ${costTotal(cost.monthly, items.filter((i) => i.monthly === null).length).text.toLowerCase()}`
            : ""
        }`}
      >
        <LineItems items={items} />
      </Section>
    </div>
  );
});
