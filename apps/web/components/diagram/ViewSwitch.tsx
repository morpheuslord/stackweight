"use client";

import { useRef, type KeyboardEvent } from "react";
import { VIEW_LABEL, VIEW_MODES } from "@/lib/diagram/viewMode";
import type { ViewMode } from "@/lib/diagram/types";

const HINT: Record<ViewMode, string> = {
  network: "Containment: provider, region, network, zone, subnet",
  flow: "Request flow only, no frames",
  loadflow: "Traffic from where it enters, through your services, to where it ends",
  overtime: "The load played hour by hour: what breaks, when, why and what helps",
  requests: "Each request step by step: time, data, cost and whether the rules allow it",
  flat: "A sortable list of the resources",
};

/**
 * Network, Flow, Load flow, Requests or Flat: a radio group drawn as a segmented control. Arrow keys move the
 * choice, as in any radio group; only the chosen button is in the tab order.
 */
export function ViewSwitch({
  value,
  onChange,
}: {
  value: ViewMode;
  onChange: (m: ViewMode) => void;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step =
      e.key === "ArrowRight" || e.key === "ArrowDown"
        ? 1
        : e.key === "ArrowLeft" || e.key === "ArrowUp"
          ? -1
          : 0;
    const home = e.key === "Home" ? 0 : e.key === "End" ? VIEW_MODES.length - 1 : null;
    if (!step && home === null) return;
    e.preventDefault();
    e.stopPropagation();
    const i = VIEW_MODES.indexOf(value);
    const next = home ?? (i + step + VIEW_MODES.length) % VIEW_MODES.length;
    const mode = VIEW_MODES[next];
    if (!mode) return;
    onChange(mode);
    refs.current[next]?.focus();
  };
  return (
    <div
      role="radiogroup"
      aria-label="Diagram view"
      onKeyDown={onKeyDown}
      className="seg sm max-w-full overflow-x-auto bg-surface shadow-[var(--shadow-1)]"
    >
      {VIEW_MODES.map((m, i) => (
        <button
          key={m}
          ref={(el) => {
            refs.current[i] = el;
          }}
          type="button"
          role="radio"
          aria-checked={value === m}
          data-state={value === m ? "active" : undefined}
          tabIndex={value === m ? 0 : -1}
          title={HINT[m]}
          onClick={() => {
            onChange(m);
          }}
        >
          {VIEW_LABEL[m]}
        </button>
      ))}
    </div>
  );
}
