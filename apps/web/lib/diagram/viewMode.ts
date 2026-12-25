"use client";

import { useCallback, useSyncExternalStore } from "react";
import type { ViewMode } from "./types";

export const VIEW_MODES: ViewMode[] = [
  "network",
  "flow",
  "loadflow",
  "overtime",
  "requests",
  "flat",
];
export const VIEW_LABEL: Record<ViewMode, string> = {
  network: "Network",
  flow: "Flow",
  loadflow: "Load flow",
  overtime: "Over time",
  requests: "Requests",
  flat: "Flat",
};

/** The localStorage key for a person's diagram view (one per signed-in user). */
export function viewModeKey(userId: string | null | undefined): string {
  return `stackweight-diagram-view:${userId ?? "anonymous"}`;
}

export function readViewMode(userId: string | null | undefined): ViewMode {
  try {
    const v = window.localStorage.getItem(viewModeKey(userId));
    return VIEW_MODES.includes(v as ViewMode) ? (v as ViewMode) : "network";
  } catch {
    return "network";
  }
}

const EVENT = "stackweight-diagram-view";

function subscribe(onChange: () => void): () => void {
  window.addEventListener(EVENT, onChange);
  window.addEventListener("storage", onChange);
  return () => {
    window.removeEventListener(EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
}

/** The diagram view, remembered per user in this browser. Network on the server. */
export function useViewMode(userId: string | null | undefined): [ViewMode, (m: ViewMode) => void] {
  const mode = useSyncExternalStore(
    subscribe,
    () => readViewMode(userId),
    (): ViewMode => "network",
  );
  const choose = useCallback(
    (m: ViewMode) => {
      try {
        window.localStorage.setItem(viewModeKey(userId), m);
      } catch {
        // Storage can be full or blocked; then the view does not change for long.
      }
      window.dispatchEvent(new Event(EVENT));
    },
    [userId],
  );
  return [mode, choose];
}
