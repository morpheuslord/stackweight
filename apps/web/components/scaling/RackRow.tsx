"use client";

import { plural } from "@/lib/history/format";
import {
  countText,
  rackOf,
  togetherOf,
  way,
  type Part,
  type Rack as RackState,
} from "@/lib/scaling";
import { ChangeTag, Rack, RackCount, Tag, type RackSize } from "./Rack";
import type { Play } from "./usePlay";

/** The rack to draw on a part: of several, the one that is changing, else the first. */
export function shownRack(parts: readonly Part[], play: Play | null): RackState | null {
  const racks = parts.flatMap((p) => rackOf(p, play?.at ?? null, play?.lately) ?? []);
  return racks.find((r) => way(r)) ?? racks.find((r) => r.ready !== null) ?? racks[0] ?? null;
}

/** The last row of a part on a map: its rack and how many there are. */
export function RackRow({
  parts,
  play,
  label,
  feed = false,
  size = "sm",
}: {
  parts: readonly Part[];
  play: Play | null;
  label: string;
  feed?: boolean;
  size?: RackSize;
}) {
  const rack = shownRack(parts, play);
  if (!rack) return null;
  return (
    <div className="mt-[7px] flex items-end justify-between gap-1" data-rack>
      <Rack rack={rack} size={size} label={label} feed={feed} />
      <RackCount rack={rack} className="text-[11.5px] leading-none" />
    </div>
  );
}

/** The same for a folded frame: all that scales inside it as one rack. */
export function TogetherRow({ parts, play }: { parts: readonly Part[]; play: Play | null }) {
  const all = togetherOf(parts, play?.at ?? null, play?.lately);
  if (!all) return null;
  return (
    <span className="mt-1.5 flex w-full items-end justify-between gap-1" data-rack>
      {all.rack ? (
        <Rack rack={all.rack} label={`${plural(all.parts, "part")} inside`} />
      ) : (
        <span className="text-[10.5px] leading-none text-ink-3">
          {all.parts === 1 ? "1 scales" : `${String(all.parts)} scale`}
        </span>
      )}
      {all.rack ? <RackCount rack={all.rack} className="text-[11.5px] leading-none" /> : null}
      {all.up !== null || all.down !== null ? (
        <span className="absolute -top-2.5 -left-2 z-[3] flex gap-0.5">
          {all.up !== null ? <Tag to="up" text={all.up ? `+${countText(all.up)}` : ""} /> : null}
          {all.down !== null ? (
            <Tag to="down" text={all.down ? `\u2212${countText(all.down)}` : ""} />
          ) : null}
        </span>
      ) : null}
    </span>
  );
}

/** The change that is on its way, on the corner of the part. */
export function RackTag({ parts, play }: { parts: readonly Part[]; play: Play | null }) {
  const rack = shownRack(parts, play);
  if (!rack || play?.at == null) return null;
  return <ChangeTag rack={rack} className="absolute -top-2.5 -left-2 z-[3]" />;
}

/** A rack in a line of text, with its count and the change that is on its way. */
export function RackInline({
  parts,
  play,
  label,
}: {
  parts: readonly Part[] | undefined;
  play: Play | null;
  label: string;
}) {
  const rack = parts ? shownRack(parts, play) : null;
  if (!rack) return null;
  return (
    <>
      <Rack rack={rack} label={label} className="ml-1" />
      <RackCount rack={rack} className="text-[11px]" />
      <ChangeTag rack={rack} />
    </>
  );
}
