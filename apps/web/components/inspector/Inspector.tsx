"use client";

import { ChevronRight, X } from "lucide-react";
import { forwardRef, useState, type ReactNode } from "react";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { Switch } from "@/components/ui/Switch";
import { panelId, tabId, Tabs } from "@/components/ui/Tabs";
import { useClassSuggestion } from "@/lib/api/hooks/scans";
import type { Evaluation, GraphView, JSONValue, Project, ScenarioInput } from "@/lib/api/types";
import { CLASS_ATTRIBUTES } from "@/lib/diagram/classes";
import { serviceTag } from "@/lib/diagram/tag";
import { dimensionName } from "@/lib/dimensions";
import { costTotal, count, percent } from "@/lib/format";
import { bandOf } from "@/lib/lenses/bands";
import type { LensId } from "@/lib/lenses/types";
import { useDebouncedValue } from "@/lib/scenario/debounce";
import { EDIT_DEBOUNCE_MS } from "@/lib/scenario/useScenarioEditor";
import { mayPrice } from "@/components/prices/OwnPrices";
import { PartScaling } from "@/components/scaling/ScalingView";
import type { Play } from "@/components/scaling/usePlay";
import { countOf, countText, partsOf, startOf } from "@/lib/scaling";
import { resourceSummary } from "@/lib/summary";
import { AccessPanel } from "./AccessPanel";
import { SecurityPanel } from "./SecurityPanel";
import { AttributeRow } from "./AttributeRow";
import { ClassSuggestionCard } from "./ClassSuggestionCard";
import { LineItems } from "./LineItems";
import { LoadTable } from "./LoadTable";
import { Prose, StackSummary } from "./StackSummary";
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
  /** The diagram's active views, for the whole-stack summary. */
  lenses?: LensId[];
  /** Selects a resource named in the whole-stack summary. */
  onSelect?: (address: string) => void;
  /** The moment of the played load that the map shows. */
  play?: Play | null;
  /** The project of the scan, for the prices that people enter for it. */
  project?: Pick<Project, "id" | "my_permissions"> | undefined;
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

type Tab = "load" | "cost" | "access" | "security" | "attributes" | "why";

const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="pt-4">
    <h3 className="mb-2 text-caption font-medium text-ink-3">{title}</h3>
    {children}
  </section>
);

type Scope = "resource" | "stack";

/**
 * The inspector: the selected resource, or the whole stack in plain sentences for the
 * diagram's active view. With a selection, a switch moves between the two; a new selection
 * shows the resource again.
 */
export const Inspector = forwardRef<HTMLHeadingElement, InspectorProps>(
  function Inspector(props, headingRef) {
    const {
      view,
      evaluation,
      address,
      lenses = ["load"],
      onSelect,
      scanId,
      input,
      settled,
    } = props;
    const [scope, setScope] = useState<Scope>("resource");
    const [seen, setSeen] = useState(address);
    if (seen !== address) {
      setSeen(address);
      setScope("resource");
    }
    const selection =
      address !== null &&
      (view.resources.some((r) => r.address === address) ||
        view.externals.some((x) => x.id === address));
    const stack = !selection || scope === "stack";
    const summary = (
      <StackSummary
        ref={headingRef}
        view={view}
        evaluation={evaluation}
        lenses={lenses}
        {...(onSelect ? { onSelect } : {})}
        {...(scanId ? { scanId } : {})}
        {...(input ? { input } : {})}
        {...(settled !== undefined ? { settled } : {})}
      />
    );
    if (!selection) return <div className="px-[18px] pt-4 pb-6">{summary}</div>;
    return (
      <div>
        <div className="px-[18px] pt-3">
          <Tabs
            idBase="inspector-scope"
            label="What the inspector shows"
            items={[
              { id: "resource", label: "Selected resource" },
              { id: "stack", label: "Whole stack" },
            ]}
            value={scope}
            onChange={setScope}
            size="sm"
          />
        </div>
        <div
          role="tabpanel"
          id={panelId("inspector-scope", scope)}
          aria-labelledby={tabId("inspector-scope", scope)}
        >
          {stack ? (
            <div className="px-[18px] pt-4 pb-6">{summary}</div>
          ) : (
            <ResourceInspector ref={headingRef} {...props} />
          )}
        </div>
      </div>
    );
  },
);

const tabOf = (lens: LensId | undefined): Tab =>
  lens === "security" || lens === "cost" || lens === "access" ? lens : "load";

/** The selected resource: attributes with sources, include toggle, load, cost and the why tree. */
const ResourceInspector = forwardRef<HTMLHeadingElement, InspectorProps>(function ResourceInspector(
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
    onSelect,
    play = null,
    lenses = ["load"],
    project,
  },
  headingRef,
) {
  const [dimension, setDimension] = useState<string | null>(null);
  // The part of the map being looked at is the part of the resource asked about, until a tab
  // is picked.
  const lens = lenses[0];
  const [chosen, setChosen] = useState<{ lens: LensId | undefined; tab: Tab } | null>(null);
  const picked = chosen && chosen.lens === lens ? chosen.tab : tabOf(lens);
  const setTab = (next: Tab) => {
    setChosen({ lens, tab: next });
  };
  const tab = picked === "security" && !view.security ? "load" : picked;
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
  const scaling =
    partsOf(evaluation.scaling, evaluation.timeline, evaluation.load).get(r.address) ?? [];
  const grown = scaling.find((p) => p.peak && p.scales);
  const handed =
    evaluation.load.balancing?.find(
      (h) => h.address === r.address || h.members.includes(r.address),
    ) ?? null;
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
    { id: "access", label: "Access" },
    ...(view.security ? [{ id: "security" as const, label: "Security" }] : []),
    { id: "attributes", label: "Attributes" },
    { id: "why", label: "Why" },
  ];
  const region = r.placement.region.value;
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
        {chips.length ? (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {chips.map((c) => (
              <span key={c} className="badge">
                {c}
              </span>
            ))}
          </div>
        ) : null}
        <p className="mt-3 text-caption leading-relaxed text-ink-2" data-testid="resource-summary">
          {resourceSummary(view, evaluation, r.address).map((line, i) => (
            // Sentences keep their order, so the position is a stable key.
            <span key={i}>
              {i ? " " : null}
              <Prose text={line} onSelect={onSelect} />
            </span>
          ))}
        </p>
      </header>
      <Tabs
        idBase="inspector"
        label="Inspector sections"
        items={tabs}
        value={tab}
        onChange={setTab}
        variant="underline"
        className="mt-4 gap-3.5"
      />
      <div role="tabpanel" id={panelId("inspector", tab)} aria-labelledby={tabId("inspector", tab)}>
        {tab === "load" ? <PartScaling parts={scaling} play={play} handed={handed} /> : null}
        {tab === "load" ? (
          dims.length ? (
            <>
              <div className="flex flex-wrap items-end gap-x-5 gap-y-2 pt-4">
                <div>
                  <p className="readout-k">
                    Peak load
                    {grown?.peak && grown.scales
                      ? `, with ${countOf(grown.peak.count, grown.scales.unit)}`
                      : ""}
                  </p>
                  <p className="flex items-center gap-2.5">
                    <span className={`readout-v text-hero ${band ? `t-${band}` : ""}`}>
                      {peak === null ? "n/a" : percent(peak)}
                    </span>
                    {band ? <BandSwatch band={band} className="size-7" /> : null}
                  </p>
                </div>
                {grown?.peak?.atStart && grown.scales ? (
                  <div className="pb-1" data-testid="peak-at-start">
                    <p className="readout-k">
                      With the {countText(startOf(grown.scales, grown.peak) ?? grown.scales.low)} it
                      starts with
                    </p>
                    <p className="fig text-[19px] font-semibold">{percent(grown.peak.atStart)}</p>
                  </div>
                ) : null}
                {breaks?.saturation_driver_value ? (
                  <div className="pb-1">
                    <p className="readout-k">Breaks at</p>
                    <p className="fig text-[19px] font-semibold">
                      {count(breaks.saturation_driver_value)} users
                    </p>
                  </div>
                ) : null}
              </div>
              <Section title="Load at peak, limit by limit">
                <LoadTable
                  dimensions={dims}
                  selected={active?.dimension ?? null}
                  onSelect={setDimension}
                />
                {active?.capacity !== null && active?.benchmark ? (
                  <p className="mt-2 text-caption text-ink-3">
                    Capacity for {dimensionName(active.dimension)} from {active.benchmark.label}.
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
              resource={
                project
                  ? {
                      projectId: project.id,
                      type: r.type,
                      region: typeof region === "string" && region ? region : null,
                      canPrice: mayPrice(project),
                    }
                  : null
              }
            />
          </Section>
        ) : null}
        {tab === "access" ? (
          <AccessPanel view={view} evaluation={evaluation} address={owner} onSelect={onSelect} />
        ) : null}
        {tab === "security" && view.security ? (
          <SecurityPanel map={view.security} address={owner} />
        ) : null}
        {tab === "attributes" ? (
          <Section title="Settings, and where each value comes from">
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
            <details className="group mt-3 border-t border-line pt-2.5">
              <summary className="flex cursor-pointer list-none items-center gap-1.5 rounded-sm text-caption font-medium text-ink-2 [&::-webkit-details-marker]:hidden">
                <ChevronRight
                  aria-hidden
                  size={13}
                  className="transition-transform group-open:rotate-90 motion-reduce:transition-none"
                />
                The raw values, as the code names them
              </summary>
              <pre className="code mt-2 overflow-x-auto font-mono text-[11px] leading-relaxed">
                {Object.entries(r.attributes)
                  .map(
                    ([name, v]) =>
                      `${name} = ${JSON.stringify(overrides[owner]?.[name] ?? v.value)}`,
                  )
                  .join("\n")}
              </pre>
            </details>
          </Section>
        ) : null}
        {tab === "why" ? (
          active?.trace ? (
            <Section title={`Where the figure for ${dimensionName(active.dimension)} comes from`}>
              <ul
                aria-label={`Derivation of ${dimensionName(active.dimension)}`}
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
