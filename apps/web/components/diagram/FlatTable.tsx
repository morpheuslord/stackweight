"use client";

import { ArrowDown, ArrowUp } from "lucide-react";
import { useMemo, useState } from "react";
import { Meter } from "@/components/ui/Meter";
import { ChangeTag, Rack, RackCount } from "@/components/scaling/Rack";
import { shownRack } from "@/components/scaling/RackRow";
import type { Play } from "@/components/scaling/usePlay";
import { peakWords, type Part } from "@/lib/scaling";
import type { Evaluation, GraphView } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { serviceTag } from "@/lib/diagram/tag";
import { money, percent } from "@/lib/format";
import { bandOf } from "@/lib/lenses/bands";
import type { LensId, LensStyles } from "@/lib/lenses/types";

type SortKey = "name" | "type" | "zone" | "load" | "cost";

interface Row {
  address: string;
  label: string;
  tag: string;
  zone: string;
  load: number | null;
  cost: number;
  state: string;
  free: boolean;
  derived: boolean;
}

const HEADERS: { key: SortKey; label: string; num?: boolean }[] = [
  { key: "name", label: "Resource" },
  { key: "type", label: "Type" },
  { key: "zone", label: "Zone" },
  { key: "load", label: "Load at peak", num: true },
  { key: "cost", label: "Monthly", num: true },
];

function compare(a: Row, b: Row, key: SortKey): number {
  switch (key) {
    case "name":
      return a.label.localeCompare(b.label);
    case "type":
      return a.tag.localeCompare(b.tag) || a.label.localeCompare(b.label);
    case "zone":
      return a.zone.localeCompare(b.zone) || a.label.localeCompare(b.label);
    case "load":
      return (a.load ?? -1) - (b.load ?? -1);
    default:
      return a.cost - b.cost;
  }
}

/**
 * The Flat view: every resource in one sortable table with its type, zone, load meter and
 * monthly cost with its share. A row press selects the resource, as a node press does.
 */
export function FlatTable({
  view,
  evaluation,
  lenses,
  styles,
  selected,
  onSelect,
  parts,
  play = null,
}: {
  view: GraphView;
  evaluation: Evaluation;
  lenses: LensId[];
  styles: LensStyles;
  selected: string | null;
  onSelect: (address: string) => void;
  parts?: Map<string, Part[]>;
  play?: Play | null;
}) {
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>(() =>
    lenses.includes("cost") ? { key: "cost", desc: true } : { key: "load", desc: true },
  );
  const scaled = (address: string) => {
    const words = play?.at == null ? peakWords(parts?.get(address)) : "";
    return words ? `, ${words}` : "";
  };
  const [showFree, setShowFree] = useState(false);
  const rows = useMemo<Row[]>(
    () =>
      view.resources.map((r) => {
        const c = evaluation.estimate.resources[r.address];
        const zone = r.placement.zone.value;
        return {
          address: r.address,
          label: r.label,
          tag: serviceTag(r.type),
          zone:
            typeof zone === "string" && zone
              ? (view.labels[zone] ?? zone)
              : r.placement.region.value
                ? "regional"
                : "global",
          load: evaluation.load.resources[r.address]?.peak_utilisation ?? null,
          cost: c?.monthly ?? 0,
          state: c?.state ?? "unpriced",
          free: r.free,
          derived: r.derived !== null,
        };
      }),
    [view, evaluation],
  );
  const freeCount = rows.filter((r) => r.free).length;
  const shown = useMemo(() => {
    const list = rows.filter((r) => showFree || !r.free);
    list.sort((a, b) => compare(a, b, sort.key) * (sort.desc ? -1 : 1));
    return list;
  }, [rows, sort, showFree]);
  const max = Math.max(1, ...rows.map((r) => r.cost));

  return (
    <div className="mx-3 mb-14 min-h-0 flex-1 overflow-auto rounded-panel border border-line bg-surface shadow-[var(--shadow-1)]">
      <table className="sw-table compact">
        <caption className="sr-only">
          Resources in this scan. Sorted by {HEADERS.find((h) => h.key === sort.key)?.label},{" "}
          {sort.desc ? "descending" : "ascending"}.
        </caption>
        <thead className="sticky top-0 z-[1]">
          <tr>
            {HEADERS.map((h) => {
              const on = sort.key === h.key;
              return (
                <th
                  key={h.key}
                  scope="col"
                  aria-sort={on ? (sort.desc ? "descending" : "ascending") : "none"}
                  className={h.num ? "text-right" : undefined}
                >
                  <button
                    type="button"
                    onClick={() => {
                      setSort((s) => ({
                        key: h.key,
                        desc: s.key === h.key ? !s.desc : h.num === true,
                      }));
                    }}
                    className={cn(
                      "inline-flex items-center gap-1 rounded-chip hover:text-ink focus-visible:shadow-[var(--ring)] focus-visible:outline-none",
                      on && "text-ink",
                    )}
                  >
                    {h.key === "load" && play?.at != null ? "Load now" : h.label}
                    {on ? (
                      sort.desc ? (
                        <ArrowDown aria-hidden size={12} />
                      ) : (
                        <ArrowUp aria-hidden size={12} />
                      )
                    ) : null}
                  </button>
                </th>
              );
            })}
            {parts?.size ? <th scope="col">Scales</th> : null}
          </tr>
        </thead>
        <tbody>
          {shown.map((r) => {
            const style = styles.nodes[r.address];
            const band = r.load === null ? undefined : bandOf(r.load);
            const isSel = r.address === selected;
            const unknown = r.state === "unpriced" && r.cost <= 0;
            return (
              <tr
                key={r.address}
                aria-selected={isSel}
                className={cn(style?.faded && "text-ink-2")}
              >
                <td>
                  <button
                    type="button"
                    data-flat-row={r.address}
                    onClick={(e) => {
                      e.stopPropagation();
                      onSelect(r.address);
                    }}
                    className="flex min-w-0 flex-col items-start rounded-chip text-left focus-visible:shadow-[var(--ring)] focus-visible:outline-none"
                  >
                    <span className="flex items-center gap-1.5 text-[13px] font-semibold text-ink">
                      {r.label}
                      {style?.rank ? (
                        <span
                          className="grid size-4 place-items-center rounded-full bg-ink text-[9.5px] font-semibold text-paper"
                          aria-label={`Bottleneck rank ${String(style.rank)}`}
                        >
                          {style.rank}
                        </span>
                      ) : null}
                    </span>
                    <span className="max-w-[240px] truncate font-mono text-[10.5px] text-ink-3">
                      {r.derived ? "derived · " : ""}
                      {r.address}
                    </span>
                  </button>
                </td>
                <td>
                  <span className="tag">{r.tag}</span>
                </td>
                <td className="font-mono text-[12px] text-ink-2">{r.zone}</td>
                <td
                  className={parts?.size ? "w-[120px]" : "w-[200px]"}
                  title={scaled(r.address).replace(/^, /, "") || undefined}
                >
                  {r.load === null ? (
                    <span className="block text-right text-caption text-ink-3">no capacity</span>
                  ) : (
                    <Meter
                      value={r.load}
                      band={band}
                      label={percent(r.load)}
                      name={`${r.label} utilisation ${play?.at != null ? "now" : "at peak"}${scaled(r.address)}`}
                      thickness={6}
                      labelClassName="text-[12px] font-semibold"
                    />
                  )}
                </td>
                <td className={cn("text-right", parts?.size ? "w-[110px]" : "w-[170px]")}>
                  {r.free ? (
                    <span className="text-caption text-ink-3">free</span>
                  ) : r.derived && !evaluation.estimate.resources[r.address] ? (
                    <span className="text-caption text-ink-3">in its parent</span>
                  ) : unknown ? (
                    <span className="text-caption font-semibold text-warn">Unknown</span>
                  ) : (
                    <div className="flex items-center justify-end gap-2">
                      <span
                        aria-hidden
                        className={cn(
                          "h-[3px] overflow-hidden rounded-[2px] bg-surface-3",
                          parts?.size ? "w-6" : "w-14",
                        )}
                      >
                        <i
                          className="block h-full bg-ink"
                          style={{ width: `${String(Math.round((r.cost / max) * 100))}%` }}
                        />
                      </span>
                      <span className="type-figure min-w-[52px] text-[13px] font-semibold">
                        {r.cost > 0 && r.cost < 10 ? money(r.cost, { cents: true }) : money(r.cost)}
                      </span>
                    </div>
                  )}
                </td>
                {parts?.size ? (
                  <td className="w-[150px]">
                    <FlatRack parts={parts.get(r.address)} play={play} label={r.label} />
                  </td>
                ) : null}
              </tr>
            );
          })}
        </tbody>
      </table>
      {freeCount ? (
        <div className="flex items-center justify-between border-t border-line px-[18px] py-2 text-caption text-ink-3">
          <span>
            {showFree
              ? `${String(freeCount)} free resources listed`
              : `${String(freeCount)} free resources not listed`}
          </span>
          <button
            type="button"
            className="link"
            onClick={() => {
              setShowFree((v) => !v);
            }}
          >
            {showFree ? "Hide free resources" : "Show free resources"}
          </button>
        </div>
      ) : null}
    </div>
  );
}

function FlatRack({
  parts,
  play,
  label,
}: {
  parts: Part[] | undefined;
  play: Play | null;
  label: string;
}) {
  const rack = parts ? shownRack(parts, play) : null;
  if (!rack) return null;
  return (
    <span className="flex items-center gap-2 whitespace-nowrap">
      <Rack rack={rack} label={label} />
      <RackCount rack={rack} className="text-[12px]" />
      <ChangeTag rack={rack} />
    </span>
  );
}
