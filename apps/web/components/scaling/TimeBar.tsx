"use client";

import { ChevronLeft, ChevronRight, Pause, Play as PlayIcon } from "lucide-react";
import { useMemo, type KeyboardEvent } from "react";
import { useWidth } from "@/components/history/useWidth";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import { dollars } from "@/lib/history/format";
import { offered, spell } from "@/lib/overtime";
import type { Timeline } from "@/lib/api/types";
import {
  countText,
  doneText,
  eventText,
  hourlyAt,
  rackAt,
  way,
  whenText,
  type Told,
} from "@/lib/scaling";
import type { Play } from "./usePlay";

const H = 40;
/** The line that the marks of growing stand on and those of shrinking hang from. */
const MID = 21;
const MARK = 7;

export type Namer = (address: string) => string;

/** What to say of the changes of a moment: the first one whole, the others by name. */
export function saidOf(told: readonly Told[], name: Namer): string {
  const [first, ...more] = told;
  if (!first) return "";
  const text = eventText(first.event, name(first.track.address));
  if (!more.length) {
    const done = doneText(first.event);
    return done ? `${text}, ${done}` : text;
  }
  const others = more
    .slice(0, 2)
    .map(
      (t) => `${name(t.track.address)} ${countText(t.event.before)} to ${countText(t.event.after)}`,
    );
  const rest = more.length - others.length;
  return `${text}. Also ${others.join(", ")}${rest > 0 ? ` and ${String(rest)} more` : ""}`;
}

/** What goes on between two changes: "receipts still grows", or nothing. */
export function stillOf(t: Timeline, at: number, name: Namer): string {
  const on = t.scaling.flatMap((track) => {
    const to = way(rackAt(track, at, 0));
    return to ? [`${name(track.address)} still ${to === "up" ? "grows" : "shrinks"}`] : [];
  });
  const rest = on.length - 3;
  if (!on.length) return "Nothing changes at this moment.";
  return `${on.slice(0, 3).join(", ")}${rest > 0 ? ` and ${String(rest)} more` : ""}.`;
}

interface Bin {
  x: number;
  up: number;
  down: number;
  full: boolean;
  broken: boolean;
}

/**
 * The time of a played load under a map: every change of a count is a mark, up where something
 * grows and down where it shrinks, over the load of the day. The arrow keys go from change to
 * change, so do the buttons, and pointing picks any moment.
 */
export function TimeBar({ play, name }: { play: Play; name: Namer }) {
  const [box, w] = useWidth(600);
  const { timeline: t, at, stops, told } = play;
  const span = t.profile.duration_s || 1;
  const x = (s: number) => (w * s) / span;
  const asked = useMemo(() => offered(t).asked, [t]);
  const top = Math.max(...asked, 0.001);
  const load = asked
    .map((v, i) => {
      const y = MID - (v / top) * (MID - 3);
      return `${i ? "L" : "M"}${x(t.times_s[i] ?? 0).toFixed(1)} ${y.toFixed(1)}`;
    })
    .join("");
  const bins = useMemo(() => {
    const out = new Map<number, Bin>();
    for (const { event } of told) {
      const n = Math.round((w * event.at_s) / span / (MARK + 1));
      const bin = out.get(n) ?? { x: n * (MARK + 1), up: 0, down: 0, full: false, broken: false };
      if (event.reason === "failure") bin.broken = true;
      else if (event.after > event.before) bin.up += 1;
      else bin.down += 1;
      bin.full ||= event.at_most;
      out.set(n, bin);
    }
    return [...out.values()];
  }, [told, w, span]);
  const here =
    at === null ? [] : (stops.findLast((s) => s.at <= at && s.at > at - play.lately)?.told ?? []);
  const cost = at === null ? null : hourlyAt(t, at);
  const said = here.length
    ? saidOf(here, name)
    : at === null
      ? `At rest. ${told.length ? `${String(told.length)} changes when the load is played through ${t.profile.duration_s === 86_400 ? "a day" : spell(t.profile.duration_s)}.` : "Nothing changes when the load is played."}`
      : stillOf(t, at, name);
  const point = (clientX: number, el: HTMLElement) => {
    const r = el.getBoundingClientRect();
    const s = ((clientX - r.left) / Math.max(1, r.width)) * span;
    // Close to a mark people mean the change, whose own moment may be between two pixels.
    const near = stops.reduce<number | null>(
      (best, stop) => (Math.abs(stop.at - s) < Math.abs((best ?? Infinity) - s) ? stop.at : best),
      null,
    );
    play.go(near !== null && Math.abs(x(near) - x(s)) < 5 ? near : s);
  };
  const onKeyDown = (e: KeyboardEvent) => {
    const step = span / 48;
    const act: Record<string, () => void> = {
      ArrowRight: play.next,
      ArrowUp: play.next,
      ArrowLeft: play.back,
      ArrowDown: play.back,
      PageUp: () => {
        play.go((at ?? 0) + step);
      },
      PageDown: () => {
        play.go((at ?? 0) - step);
      },
      Home: () => {
        play.go(0);
      },
      End: () => {
        play.go(span);
      },
      Escape: () => {
        play.go(null);
      },
      " ": play.toggle,
    };
    const run = act[e.key];
    if (!run) return;
    e.preventDefault();
    e.stopPropagation();
    run();
  };
  return (
    <section className="tb" aria-label="Moments of the load">
      <div className="tb-keys">
        <Button
          size="sm"
          icon
          onClick={play.back}
          disabled={at === null}
          aria-label="The change before"
          title="The change before"
        >
          <ChevronLeft aria-hidden size={14} />
        </Button>
        <Button
          size="sm"
          icon
          onClick={play.toggle}
          disabled={!stops.length}
          aria-label={play.playing ? "Pause" : "Play the load, change by change"}
          title={play.playing ? "Pause" : "Play the load, change by change"}
        >
          {play.playing ? <Pause aria-hidden size={13} /> : <PlayIcon aria-hidden size={13} />}
        </Button>
        <Button
          size="sm"
          icon
          onClick={play.next}
          disabled={!stops.some((s) => at === null || s.at > at)}
          aria-label="The next change"
          title="The next change"
        >
          <ChevronRight aria-hidden size={14} />
        </Button>
        <Button
          size="sm"
          aria-pressed={at === null}
          onClick={() => {
            play.go(null);
          }}
        >
          At rest
        </Button>
      </div>
      <p className="tb-say" role="status" aria-live={play.playing ? "off" : "polite"}>
        {at === null ? null : <b>{whenText(t, at)}</b>}
        <span title={said}>{said}</span>
        {cost === null ? null : (
          <span className="ml-auto shrink-0 text-ink-3" title="What all that scales costs now">
            {dollars(cost)} an hour
          </span>
        )}
      </p>
      <div
        ref={box}
        className="tb-strip"
        role="slider"
        tabIndex={0}
        aria-label="Moment of the load"
        aria-valuemin={0}
        aria-valuemax={span}
        aria-valuenow={Math.round(at ?? 0)}
        aria-valuetext={at === null ? "At rest" : `${whenText(t, at)}. ${said}`}
        onKeyDown={onKeyDown}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          point(e.clientX, e.currentTarget);
        }}
        onPointerMove={(e) => {
          if (e.buttons & 1) point(e.clientX, e.currentTarget);
        }}
      >
        <svg height={H} viewBox={`0 0 ${String(w)} ${String(H)}`} aria-hidden>
          <path
            d={`${load}L${String(w)} ${String(MID)}L0 ${String(MID)}Z`}
            fill="var(--ink)"
            fillOpacity={0.08}
          />
          <line x1={0} x2={w} y1={MID} y2={MID} stroke="var(--line-strong)" />
          {bins.map((b) => (
            <Mark key={b.x} bin={b} />
          ))}
          {at === null ? null : (
            <g>
              <line x1={x(at)} x2={x(at)} y1={0} y2={H} stroke="var(--ink)" strokeWidth={1.5} />
              <circle
                cx={x(at)}
                cy={H - 4}
                r={4.5}
                fill="var(--surface)"
                stroke="var(--ink)"
                strokeWidth={2}
              />
            </g>
          )}
        </svg>
      </div>
    </section>
  );
}

/** In place of the time, when no load over time is set: the way to one. */
export function PlayADay({ parts, onPlay }: { parts: number; onPlay: () => void }) {
  return (
    <section className="tb-ask" aria-label="Moments of the load">
      <span>
        {parts === 1 ? "1 part scales" : `${String(parts)} parts scale`}. Play a day of load to see
        when each grows and shrinks.
      </span>
      <Button size="sm" onClick={onPlay}>
        <PlayIcon aria-hidden size={13} /> Play a day
      </Button>
    </section>
  );
}

/** The changes of a few pixels: a triangle for each way, on a stem that is longer for several. */
function Mark({ bin }: { bin: Bin }) {
  const stem = (n: number) => Math.min(9, 2 + 2.4 * Math.log2(n));
  const half = MARK / 2;
  const up = MID - 1 - (bin.up ? stem(bin.up) : 0);
  const down = MID + 1 + (bin.down ? stem(bin.down) : 0);
  return (
    <g transform={`translate(${String(bin.x)} 0)`} className={cn(bin.broken && "broken")}>
      {bin.up ? (
        <>
          <line y1={MID} y2={up} stroke="var(--ink)" strokeWidth={1.25} />
          <path
            d={`M0 ${String(up - 6)}L${String(half)} ${String(up)}H${String(-half)}Z`}
            fill="var(--ink)"
          />
          {bin.full ? (
            <path
              d={`M${String(-half)} ${String(up - 8)}h${String(MARK)}`}
              stroke="var(--ink)"
              strokeWidth={1.5}
            />
          ) : null}
        </>
      ) : null}
      {bin.down ? (
        <>
          <line y1={MID} y2={down} stroke="var(--ink)" strokeWidth={1.25} />
          <path
            d={`M0 ${String(down + 6)}L${String(half)} ${String(down)}H${String(-half)}Z`}
            fill="var(--surface)"
            stroke="var(--ink)"
            strokeWidth={1.1}
          />
        </>
      ) : null}
      {bin.broken ? (
        <path
          d={`M-3 ${String(MID - 3)}l6 6m0 -6l-6 6`}
          stroke="var(--band-high)"
          strokeWidth={2}
        />
      ) : null}
    </g>
  );
}
