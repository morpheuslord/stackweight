"use client";

import { Switch } from "@/components/ui/Switch";
import { cn } from "@/lib/cn";
import { LENS_LABEL, LENS_ORDER, type LensId } from "@/lib/lenses/types";

interface LensSwitcherProps {
  active: LensId[];
  combine: boolean;
  onChange: (active: LensId[]) => void;
  onCombineChange: (combine: boolean) => void;
}

/** One lens at a time, or several when Combine is on. Buttons report their state with aria-pressed. */
export function LensSwitcher({ active, combine, onChange, onCombineChange }: LensSwitcherProps) {
  const press = (id: LensId) => {
    if (!combine) {
      onChange([id]);
      return;
    }
    const next = active.includes(id) ? active.filter((x) => x !== id) : [...active, id];
    onChange(next.length ? LENS_ORDER.filter((x) => next.includes(x)) : [id]);
  };
  return (
    <div className="flex items-center gap-3">
      <div
        role="group"
        aria-label="Lenses"
        className="flex rounded-control border border-line-strong bg-surface p-0.5"
      >
        {LENS_ORDER.map((id) => {
          const on = active.includes(id);
          return (
            <button
              key={id}
              type="button"
              aria-pressed={on}
              onClick={() => {
                press(id);
              }}
              className={cn(
                "h-7 rounded-[4px] px-2.5 text-caption font-medium transition-colors",
                on ? "bg-ink text-surface" : "text-ink-2 hover:bg-surface-3 hover:text-ink",
              )}
            >
              {LENS_LABEL[id]}
            </button>
          );
        })}
      </div>
      <Switch
        checked={combine}
        onChange={(c) => {
          onCombineChange(c);
          if (!c && active[0]) onChange([active[0]]);
        }}
        label="Combine"
      />
    </div>
  );
}
