"use client";

import { Switch } from "@/components/ui/Switch";
import { LENS_LABEL, LENS_ORDER, type LensId } from "@/lib/lenses/types";

interface LensSwitcherProps {
  active: LensId[];
  /** The lenses to offer. */
  offered?: LensId[];
  combine: boolean;
  onChange: (active: LensId[]) => void;
}

/**
 * The view: one lens at a time, or several when Combine is on. A segmented control; buttons
 * report their state with aria-pressed. Keys from 1 on switch lens from anywhere in the workspace.
 */
export function LensSwitcher({
  active,
  offered = LENS_ORDER,
  combine,
  onChange,
}: LensSwitcherProps) {
  const press = (id: LensId) => {
    if (!combine) {
      onChange([id]);
      return;
    }
    const next = active.includes(id) ? active.filter((x) => x !== id) : [...active, id];
    onChange(next.length ? offered.filter((x) => next.includes(x)) : [id]);
  };
  return (
    <div role="group" aria-label="Lenses" className="seg">
      {offered.map((id) => (
        <button
          key={id}
          type="button"
          aria-pressed={active.includes(id)}
          onClick={() => {
            press(id);
          }}
        >
          {LENS_LABEL[id]}
        </button>
      ))}
    </div>
  );
}

/** Lets several lenses show at once. Turning it off keeps the first lens. */
export function CombineSwitch({
  active,
  combine,
  onChange,
  onCombineChange,
}: LensSwitcherProps & { onCombineChange: (combine: boolean) => void }) {
  return (
    <Switch
      checked={combine}
      onChange={(c) => {
        onCombineChange(c);
        if (!c && active[0]) onChange([active[0]]);
      }}
      label="Combine"
    />
  );
}
