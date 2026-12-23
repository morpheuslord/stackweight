"use client";

import { X } from "lucide-react";
import { forwardRef, useState, type ReactNode } from "react";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { Switch } from "@/components/ui/Switch";
import { panelId, tabId, Tabs } from "@/components/ui/Tabs";
import { useClassSuggestion } from "@/lib/api/hooks/scans";
import type { Evaluation, GraphView, JSONValue, ScenarioInput } from "@/lib/api/types";
import { CLASS_ATTRIBUTES } from "@/lib/diagram/classes";
import { serviceTag } from "@/lib/diagram/tag";
import { costTotal, count, percent } from "@/lib/format";
import { bandOf } from "@/lib/lenses/bands";
import { useDebouncedValue } from "@/lib/scenario/debounce";
import { EDIT_DEBOUNCE_MS } from "@/lib/scenario/useScenarioEditor";
import { AttributeRow } from "./AttributeRow";
import { ClassSuggestionCard } from "./ClassSuggestionCard";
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
  /** Clears the selection. */
  onClose?: () => void;
  /** The scan and the scenario as edited, for the "try a bigger class" card. */
  scanId?: string;
  input?: ScenarioInput;
  /** False while an edit waits for its evaluation; the card then keeps its last answer. */
  settled?: boolean;
}

/** Peak utilisation above which the inspector suggests a bigger class. */
const SUGGEST_ABOVE = 0.9;

/** Fetches and shows the class suggestion for a saturated resource. */
function SuggestionSlot({
  scanId,
  address,
  input,
  settled,
  canApply,
  onApply,
}: {
  scanId: string;
  address: string;
  input: ScenarioInput;
  settled: boolean;
  canApply: boolean;
  onApply: (attribute: string, value: string) => void;
}) {
  const debounced = useDebouncedValue(input, EDIT_DEBOUNCE_MS);
  const query = useClassSuggestion(scanId, address, debounced, settled);
  if (query.error)
    return (
      <p role="status" className="mt-4 text-caption text-ink-3">
        A bigger class could not be worked out just now.
      </p>
    );
  if (!query.data)
    return (
      <p role="status" className="mt-4 text-caption text-ink-3">
        Looking for a bigger class
      </p>
    );
  return <ClassSuggestionCard suggestion={query.data} canApply={canApply} onApply={onApply} />;
}

type Tab = "load" | "cost" | "attributes" | "why";

const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="pt-4">
    <h3 className="mb-2 text-caption font-medium text-ink-3">{title}</h3>
    {children}
  </section>
);

/** The selected resource: attributes with sources, include toggle, load, cost and the why tree. */
export const Inspector = forwardRef<HTMLHeadingElement, InspectorProps>(function Inspector(
  {
    view,
    evaluation,
    address,
    overrides,
    canEdit,
    onOverride,
    onToggle,
    onClose,
    scanId,
    input,
    settled = true,
  },
  headingRef,
) {
  const [dimension, setDimension] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("load");
  const r = view.resources.find((x) => x.address === address);
  if (!r) {
    const ext = view.externals.find((x) => x.id === address);
    return (
      <div className="p-5 text-caption text-ink-3">
        <h2 ref={headingRef} tabIndex={-1} className="mb-2 text-h2 font-semibold text-ink">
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
  const peak = load?.peak_utilisation ?? null;
  const band = peak === null ? null : bandOf(peak);
  const breaks = evaluation.load.bottlenecks.find((b) => b.address === r.address);
  const first = evaluation.load.bottlenecks[0]?.address === r.address;
  const suggest =
    Boolean(scanId && input && classAttr && !r.derived && included) &&
    (first || (peak !== null && peak > SUGGEST_ABOVE));
  const sgLabels = Object.fromEntries(view.security_groups.map((g) => [g.address, g.label]));
  const chips = [
    ...["availability_zone", "subnet", classAttr ?? "", "multi_az"]
      .map((a) => {
        const v = r.attributes[a]?.value;
        if (a === "multi_az") return v === true ? "multi-AZ" : null;
        return typeof v === "string" && v ? v : null;
      })
      .filter((v): v is string => v !== null),
    ...r.security_groups.map((g) => sgLabels[g] ?? g),
  ];
  const tabs: { id: Tab; label: string }[] = [
    { id: "load", label: "Load" },
    { id: "cost", label: "Cost" },
    { id: "attributes", label: "Attributes" },
    { id: "why", label: "Why" },
  ];
  const unpricedItems = items.filter((i) => i.monthly === null).length;
  return (
    <div className="px-[18px] pt-4 pb-6">
      <header>
        <div className="flex items-center gap-2">
          <span className="tag">{serviceTag(r.type)}</span>
          <span className="min-w-0 flex-1 truncate font-mono text-[12px] text-ink-3">
            {r.address}
          </span>
          {onClose ? (
            <button
              type="button"
              aria-label="Close the inspector"
              className="icon-btn -mr-2 size-7"
              onClick={onClose}
            >
              <X aria-hidden size={14} />
            </button>
          ) : null}
        </div>
        <div className="mt-2 flex items-start justify-between gap-3">
          <h2 ref={headingRef} tabIndex={-1} className="text-[21px] font-semibold text-ink">
            {r.label}
          </h2>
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
        </div>
        {r.derived ? (
          <p className="mt-1 text-caption text-ink-2">
            Derived from {r.derived.parent}. Its cost stays in the parent.
          </p>
        ) : null}
        {chips.length ? (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {chips.map((c) => (
              <span key={c} className="badge">
                {c}
              </span>
            ))}
          </div>
        ) : null}
      </header>
      <Tabs
        idBase="inspector"
        label="Inspector sections"
        items={tabs}
        value={tab}
        onChange={setTab}
        variant="underline"
        className="mt-4"
      />
      <div role="tabpanel" id={panelId("inspector", tab)} aria-labelledby={tabId("inspector", tab)}>
        {tab === "load" ? (
          dims.length ? (
            <>
              <div className="flex items-end gap-5 pt-4">
                <div>
                  <p className="readout-k">Peak load</p>
                  <p className={`readout-v text-hero ${band ? `t-${band}` : ""}`}>
                    {peak === null ? "n/a" : percent(peak)}
                  </p>
                </div>
                {breaks?.saturation_driver_value ? (
                  <div className="pb-1">
                    <p className="readout-k">Breaks at</p>
                    <p className="fig text-[19px] font-semibold">
                      {count(breaks.saturation_driver_value)} users
                    </p>
                  </div>
                ) : null}
                <span className="flex-1" />
                {band ? <BandSwatch band={band} className="mb-1.5 size-7" /> : null}
              </div>
              <Section title="Load at peak, by dimension">
                <LoadTable
                  dimensions={dims}
                  selected={active?.dimension ?? null}
                  onSelect={setDimension}
                />
                {active?.capacity !== null && active?.benchmark ? (
                  <p className="mt-2 text-caption text-ink-3">
                    Capacity for {active.dimension} from {active.benchmark.label}.
                  </p>
                ) : null}
              </Section>
              {suggest && scanId && input ? (
                <SuggestionSlot
                  key={r.address}
                  scanId={scanId}
                  address={r.address}
                  input={input}
                  settled={settled}
                  canApply={canEdit}
                  onApply={(attribute, value) => {
                    onOverride(r.address, attribute, value);
                  }}
                />
              ) : null}
            </>
          ) : (
            <p className="pt-4 text-caption text-ink-3">
              No load reaches this resource, or it has no capacity figure.
            </p>
          )
        ) : null}
        {tab === "cost" ? (
          <Section
            title={`Monthly cost${
              cost ? `, ${costTotal(cost.monthly, unpricedItems).text.toLowerCase()}` : ""
            }`}
          >
            <LineItems
              items={items}
              note={evaluation.estimate.unpriced_notes.find(
                (n) => n.address === r.address && n.component_id === null,
              )}
            />
          </Section>
        ) : null}
        {tab === "attributes" ? (
          <Section title="Settings, with where each value comes from">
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
        ) : null}
        {tab === "why" ? (
          active?.trace ? (
            <Section title={`Why ${active.dimension} is at this level`}>
              <ul
                aria-label={`Derivation of ${active.dimension}`}
                className="code font-mono text-[11.5px] leading-relaxed whitespace-normal"
              >
                <WhyTree node={active.trace} />
              </ul>
            </Section>
          ) : (
            <p className="pt-4 text-caption text-ink-3">No load derivation for this resource.</p>
          )
        ) : null}
      </div>
    </div>
  );
});
