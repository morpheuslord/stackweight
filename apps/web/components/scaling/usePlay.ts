"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Timeline } from "@/lib/api/types";
import { lastStop, latelyOf, nextStop, stopsOf, toldOf, type Stop, type Told } from "@/lib/scaling";

/** How long the play stays at each change, so that people can read it. */
export const STAY_MS = 1500;

export interface Play {
  timeline: Timeline;
  /** Seconds into the load that was played; null at rest. */
  at: number | null;
  playing: boolean;
  told: Told[];
  stops: Stop[];
  /** How long a change is "just now". */
  lately: number;
  go: (at: number | null) => void;
  next: () => void;
  back: () => void;
  toggle: () => void;
}

/**
 * Moving through a played load from change to change. Everything that shows a moment reads it
 * from here, so all the views of a scan are at the same one.
 */
export function usePlay(timeline: Timeline | null | undefined): Play | null {
  const [state, setState] = useState<{ of: Timeline | null; at: number | null; playing: boolean }>({
    of: null,
    at: null,
    playing: false,
  });
  // Another result is another load: its map starts at rest.
  const mine = state.of === (timeline ?? null);
  const at = mine ? state.at : null;
  const playing = mine && state.playing;
  const told = useMemo(() => toldOf(timeline), [timeline]);
  const span = timeline?.profile.duration_s ?? 0;
  const stops = useMemo(() => stopsOf(told, span), [told, span]);
  const now = useRef(at);
  useEffect(() => {
    now.current = at;
  }, [at]);

  const set = useCallback(
    (to: number | null, run: boolean) => {
      setState({ of: timeline ?? null, at: to, playing: run });
    },
    [timeline],
  );
  const go = useCallback(
    (to: number | null) => {
      set(to === null ? null : Math.max(0, Math.min(span, to)), false);
    },
    [set, span],
  );
  const next = useCallback(() => {
    const to = nextStop(stops, now.current);
    if (to) set(to.at, false);
  }, [set, stops]);
  const back = useCallback(() => {
    set(lastStop(stops, now.current)?.at ?? null, false);
  }, [set, stops]);
  const toggle = useCallback(() => {
    if (playing) set(now.current, false);
    else set((nextStop(stops, now.current) ?? stops[0])?.at ?? 0, true);
  }, [playing, set, stops]);

  useEffect(() => {
    if (!playing) return;
    const timer = window.setTimeout(() => {
      const to = nextStop(stops, at);
      set(to?.at ?? at, to !== null);
    }, STAY_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [playing, at, stops, set]);

  return useMemo(
    () =>
      timeline?.scaling.length
        ? { timeline, at, playing, told, stops, lately: latelyOf(timeline), go, next, back, toggle }
        : null,
    [timeline, at, playing, told, stops, go, next, back, toggle],
  );
}
