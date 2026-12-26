"use client";

import { useId, useState } from "react";
import { useWidth } from "@/components/history/useWidth";
import type { HandedOut, Scales, ScaleTrack, Timeline } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { percent } from "@/lib/format";
import { plural } from "@/lib/history/format";
import { spell } from "@/lib/overtime";
import {
  boundsText,
  costText,
  countText,
  doneText,
  isAmount,
  pointAt,
  rackOf,
  slotsOf,
  whenText,
  type Part,
  type Rack as RackState,
} from "@/lib/scaling";
import { ChangeTag, Rack } from "./Rack";
import { RackLegend } from "./RackLegend";
import { TimeBar, type Namer } from "./TimeBar";
import type { Play } from "./usePlay";

const FIRST = 6;

const HANDS: Record<string, string> = {
  random: "any instance at random",
  round_robin: "each instance in turn",
  least_requests: "the instance with the fewest requests",
  two_choices: "the better of two instances",
  two_draws: "the better of two draws, which may be the same instance",
  hash: "always the same instance for a client",
};

/** How requests reach the instances of a group, in a sentence or two. */
export function handedText(h: HandedOut): string {
  const out = [`${h.by}: ${HANDS[h.algorithm] ?? h.algorithm.replaceAll("_", " ")}`];
  if (h.sticky_s && h.algorithm !== "hash") out.push(`a client stays for ${spell(h.sticky_s)}`);
  if (h.busiest > 1.05) out.push(`the busiest gets ${countText(h.busiest)} times the average`);
  if (!h.cross_zone) out.push("each zone keeps its own share");
  if (h.drain_s) out.push(`one that leaves keeps its requests for up to ${spell(h.drain_s)}`);
  return out.join(", ");
}

/** The share of the instances in each zone, as a bar that is divided like they are. */
export function Zones({ zones }: { zones: Record<string, number> }) {
  const list = Object.entries(zones);
  const total = list.reduce((n, [, v]) => n + v, 0);
  if (list.length < 2 || !total) return null;
  return (
    <span
      className="flex max-w-[260px] gap-px"
      role="img"
      aria-label={`Zones: ${list.map(([z, v]) => `${z} ${percent(v / total)}`).join(", ")}`}
    >
      {list.map(([zone, v]) => (
        <span
          key={zone}
          className="truncate border-t-2 border-ink pt-0.5 text-[10.5px] text-ink-3"
          style={{ flexGrow: v, flexBasis: 0 }}
        >
          {zone} {percent(v / total)}
        </span>
      ))}
    </span>
  );
}

/** "Changes with CPU over 55%; every day at 23:00 UTC: sets 3." */
function causesText(s: Scales): string {
  if (!s.triggers.length) return "";
  if (s.triggers.every((x) => x.kind === "load")) return "It follows the load by itself. ";
  const shown = s.triggers.slice(0, 3).map((x) => x.text);
  const more = s.triggers.length - shown.length;
  return `Changes with ${shown.join("; ")}${more > 0 ? ` and ${String(more)} more` : ""}. `;
}

/** Whether requests come to one or another of them; nodes and units of throughput get none. */
const takesRequests = (unit: string): boolean =>
  !isAmount(unit) && unit !== "nodes" && unit !== "Jobs";

/** What each instance gets now: "each takes 24 requests a second and is 71% busy". */
function eachText(t: Timeline, track: ScaleTrack, rack: RackState, at: number): string {
  if (!rack.ready || !takesRequests(track.unit)) return "";
  const i = pointAt(t, at);
  const use = t.limits
    .filter((l) => l.address === track.address)
    .reduce((n, l) => Math.max(n, l.use[i] ?? 0), 0);
  const share = `each takes ${percent(1 / rack.ready)} of the requests`;
  return use > 0 ? `${share}, the fullest limit is at ${percent(use)}` : share;
}

/**
 * Every part that scales, through the load that was played: its rack at the chosen moment, the
 * count over the time, and each change with its reason and cost.
 */
export function ScalingView({
  play,
  parts,
  balancing,
  name,
  onSelect,
}: {
  play: Play;
  parts: Map<string, Part[]>;
  balancing: HandedOut[];
  name: Namer;
  onSelect: (address: string) => void;
}) {
  const [all, setAll] = useState(false);
  const { timeline: t } = play;
  const tracks = [...t.scaling].sort(
    (a, b) => b.events.length - a.events.length || a.address.localeCompare(b.address),
  );
  const shown = all ? tracks : tracks.slice(0, FIRST);
  const scalesOf = (track: ScaleTrack): Scales | null =>
    parts.get(track.members[0] ?? track.address)?.find((p) => p.track === track)?.scales ?? null;
  return (
    <section className="sheet overflow-hidden" aria-labelledby="scaling-heading">
      <div className="hx-tools">
        <h2 id="scaling-heading" className="font-semibold">
          What scales, and when
        </h2>
      </div>
      <TimeBar play={play} name={name} />
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-y border-line bg-surface-2 px-5 py-2 text-[11.5px] text-ink-2">
        <RackLegend moving />
      </div>
      {shown.map((track) => (
        <Group
          key={`${track.address}-${track.unit}`}
          play={play}
          track={track}
          scales={scalesOf(track)}
          handed={balancing.find((h) => h.address === track.address) ?? null}
          name={name}
          onSelect={onSelect}
        />
      ))}
      {tracks.length > shown.length ? (
        <div className="border-t border-line px-5 py-3">
          <button
            type="button"
            className="link text-control"
            onClick={() => {
              setAll(true);
            }}
          >
            Show {plural(tracks.length - shown.length, "more part")}
          </button>
        </div>
      ) : null}
    </section>
  );
}

function Group({
  play,
  track,
  scales,
  handed,
  name,
  onSelect,
}: {
  play: Play;
  track: ScaleTrack;
  scales: Scales | null;
  handed: HandedOut | null;
  name: Namer;
  onSelect: (address: string) => void;
}) {
  const { timeline: t, at, lately } = play;
  const rack = rackOf({ scales, track }, at, lately);
  if (!rack) return null;
  const label = name(track.address);
  const each = at === null ? "" : eachText(t, track, rack, at);
  const perSlot = slotsOf(rack).each;
  return (
    <article className="sg" aria-label={label}>
      <div className="sg-face">
        <h3 className="flex items-baseline gap-2">
          <button
            type="button"
            className="min-w-0 truncate text-left font-semibold hover:underline"
            title={track.address}
            onClick={() => {
              onSelect(track.members[0] ?? track.address);
            }}
          >
            {label}
          </button>
          <span className="shrink-0 text-caption text-ink-3">
            {boundsText(rack)} {track.unit}
          </span>
          <ChangeTag rack={rack} className="ml-auto self-center" />
        </h3>
        <div className="flex min-h-[56px] items-end gap-2">
          <Rack
            rack={rack}
            size={isAmount(track.unit) ? "md" : "lg"}
            feed={at !== null && takesRequests(track.unit)}
            label={label}
          />
        </div>
        <p className="text-caption text-ink-2">
          {rack.ready === null ? "" : `${countText(rack.ready)} ready`}
          {rack.starting ? `, ${countText(rack.starting)} starting` : ""}
          {rack.waiting ? `, ${countText(rack.waiting)} without a place` : ""}
          {rack.draining ? `, ${countText(rack.draining)} finishing` : ""}
          {rack.failed ? `, ${countText(rack.failed)} not working` : ""}
          {perSlot > 1 ? `. Each slot is ${String(perSlot)}` : ""}
          {each ? `. ${each.charAt(0).toUpperCase()}${each.slice(1)}.` : ""}
        </p>
      </div>
      <div className="min-w-0">
        <Skyline track={track} play={play} />
        <p className="mt-1 text-caption text-ink-3">
          {scales ? causesText(scales) : ""}
          {handed ? `Requests: ${handedText(handed)}.` : ""}
        </p>
        {handed ? (
          <div className="mt-2">
            <Zones zones={handed.zones} />
          </div>
        ) : null}
        <Events track={track} play={play} />
      </div>
    </article>
  );
}

const SKY = { top: 6, height: 74, foot: 6 };

/** The count over the time: solid is ready, hatched above it is on its way or leaving. */
function Skyline({ track, play }: { track: ScaleTrack; play: Play }) {
  const id = useId();
  const [box, w] = useWidth(600);
  const { timeline: t, at } = play;
  const span = t.profile.duration_s || 1;
  const phases = track.phases;
  const most = Math.max(1, ...phases.map((p) => p[3] + p[4] + p[5] + p[6] + p[8]));
  const cap = Math.max(0, ...phases.map((p) => p[2] ?? 0));
  // A maximum far above what is reached would flatten the rest, so it is only said then.
  const near = cap > 0 && cap <= most * 2.2;
  const top = (near ? Math.max(cap, most) : most) * 1.06;
  const x = (s: number) => (w * s) / span;
  const y = (n: number) => SKY.top + SKY.height * (1 - n / top);
  const line = (pick: (p: (typeof phases)[number]) => number) =>
    phases
      .map((p, i) => {
        const end = phases[i + 1]?.[0] ?? span;
        return `${i ? "V" : `M${x(p[0]).toFixed(1)} `}${y(pick(p)).toFixed(1)}H${x(end).toFixed(1)}`;
      })
      .join("");
  const under = (d: string) => `${d}V${String(y(0))}H0Z`;
  const ready = line((p) => p[3]);
  const every = line((p) => p[3] + p[4] + p[5] + p[6] + p[8]);
  const high = Math.max(...phases.map((p) => p[3]));
  const height = SKY.top + SKY.height + SKY.foot;
  return (
    <div ref={box} className="relative">
      <svg
        className="block w-full"
        height={height}
        viewBox={`0 0 ${String(w)} ${String(height)}`}
        role="img"
        aria-label={`${track.unit} over the time, from ${countText(Math.min(...phases.map((p) => p[3])))} to ${countText(high)}${cap ? `, most ${countText(cap)}` : ""}`}
      >
        <defs>
          <pattern
            id={`${id}p`}
            width="4"
            height="4"
            patternUnits="userSpaceOnUse"
            patternTransform="rotate(45)"
          >
            <line y2="4" stroke="var(--ink)" strokeWidth="2" />
          </pattern>
        </defs>
        <path d={under(every)} fill={`url(#${id}p)`} />
        <path d={under(ready)} fill="var(--surface)" />
        <path d={under(ready)} fill="var(--ink)" fillOpacity={0.12} />
        <path d={ready} fill="none" stroke="var(--ink)" strokeWidth={1.75} />
        {near ? (
          <path d={line((p) => p[2] ?? cap)} fill="none" stroke="var(--ink)" strokeWidth={1} />
        ) : null}
        <path
          d={line((p) => p[1])}
          fill="none"
          stroke="var(--ink-3)"
          strokeWidth={1}
          strokeDasharray="2 3"
        />
        <line x1={0} x2={w} y1={y(0)} y2={y(0)} stroke="var(--line-strong)" />
        {at === null ? null : (
          <line x1={x(at)} x2={x(at)} y1={0} y2={height} stroke="var(--ink)" strokeWidth={1.5} />
        )}
      </svg>
      <span
        aria-hidden
        className="absolute right-0 rounded-[3px] bg-surface px-1 text-[10.5px] text-ink-2"
        style={{ top: `${String(near ? Math.max(0, y(cap) + 2) : 0)}px` }}
      >
        {cap ? `most ${countText(cap)}${near ? "" : ", far above this"}` : "no limit"}
      </span>
    </div>
  );
}

const ROWS = 4;

function Events({ track, play }: { track: ScaleTrack; play: Play }) {
  const [open, setOpen] = useState(false);
  const { timeline: t, at, lately } = play;
  if (!track.events.length)
    return <p className="mt-2 text-caption text-ink-3">It keeps its size through all of it.</p>;
  const list = open ? track.events : track.events.slice(0, ROWS);
  return (
    <>
      <ol className="mt-2 text-caption">
        {list.map((e, i) => {
          const on = at !== null && at >= e.at_s && at < e.at_s + lately;
          const cost = costText(e);
          const done = doneText(e);
          return (
            <li key={`${String(e.at_s)}-${String(i)}`}>
              <button
                type="button"
                aria-pressed={on}
                className={cn(
                  "flex w-full flex-wrap items-baseline gap-x-2 rounded-[4px] px-1.5 py-[3px] text-left hover:bg-surface-3",
                  on && "bg-surface-3",
                )}
                onClick={() => {
                  play.go(e.at_s);
                }}
              >
                <span className="fig w-[74px] shrink-0 text-ink-3">{whenText(t, e.at_s)}</span>
                <span className="fig w-[86px] shrink-0 font-semibold">
                  {countText(e.before)} to {countText(e.after)}
                  {e.at_most ? " max" : ""}
                </span>
                <span className="min-w-0 flex-1 basis-40 text-ink-2">
                  {e.text}
                  {done ? <span className="text-ink-3">, {done}</span> : null}
                </span>
                {cost ? <span className="fig shrink-0 text-ink-2">{cost}</span> : null}
              </button>
            </li>
          );
        })}
      </ol>
      {track.events.length > ROWS ? (
        <button
          type="button"
          className="link mt-1 ml-1.5 text-caption"
          aria-expanded={open}
          onClick={() => {
            setOpen((o) => !o);
          }}
        >
          {open ? "Show fewer" : `Show all ${String(track.events.length)} changes`}
        </button>
      ) : null}
    </>
  );
}

/** The scaling of the selected part, for the inspector. */
export function PartScaling({
  parts,
  play,
  handed = null,
}: {
  parts: Part[];
  play: Play | null;
  /** How requests reach its instances, where something hands them out. */
  handed?: HandedOut | null;
}) {
  if (!parts.length && !handed) return null;
  return (
    <section aria-labelledby="part-scaling" className="border-b border-line pt-4 pb-4">
      <h3 id="part-scaling" className="text-[14.5px] font-semibold">
        {parts.length ? "Scaling" : "Between its instances"}
      </h3>
      {parts.map((p) => {
        const rack = rackOf(p, play?.at ?? null, play?.lately);
        const s = p.scales;
        if (!rack) return null;
        const most = slotsOf(rack).each;
        return (
          <div key={rack.unit} className="mt-3 flex flex-col gap-2">
            <div className="flex items-end gap-2">
              <Rack rack={rack} size="lg" feed={(play?.at ?? null) !== null} />
              <ChangeTag rack={rack} className="mb-2" />
            </div>
            <p className="text-caption text-ink-2">
              {rack.ready === null ? "" : `${countText(rack.ready)} now, `}
              {rack.added ? `${countText((rack.ready ?? 0) + rack.added)} at the peak, ` : ""}
              {boundsText(rack)} {rack.unit}
              {most > 1 ? `. Each slot is ${String(most)}` : ""}
            </p>
            {s ? (
              <ul className="flex flex-col gap-1 text-caption text-ink-2">
                {s.triggers.map((x) => (
                  <li key={x.text}>
                    {x.text}
                    {x.source ? (
                      <code className="block truncate text-[10.5px] text-ink-3" title={x.source}>
                        {x.source}
                      </code>
                    ) : null}
                  </li>
                ))}
                {s.warm ? <li>{countText(s.warm)} kept ready beside it</li> : null}
                {s.spot ? <li>{percent(s.spot)} of them are spot</li> : null}
                {s.unread.map((x) => (
                  <li key={x} className="text-warn">
                    Not followed: {x}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        );
      })}
      {handed ? (
        <div className="mt-3 flex flex-col gap-2 text-caption text-ink-2">
          <p>{handedText(handed)}.</p>
          <Zones zones={handed.zones} />
          {handed.unread.map((x) => (
            <p key={x} className="text-warn">
              Not followed: {x}
            </p>
          ))}
        </div>
      ) : null}
    </section>
  );
}
