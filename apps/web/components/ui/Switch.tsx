"use client";

import { cn } from "@/lib/cn";

interface SwitchProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  /** Hide the visible label; the switch keeps it as its accessible name. */
  hideLabel?: boolean;
  disabled?: boolean;
}

/** On/off control. The state is also written as text, not only shown by position. */
export function Switch({
  checked,
  onChange,
  label,
  hideLabel = false,
  disabled = false,
}: SwitchProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={hideLabel ? label : undefined}
      disabled={disabled}
      onClick={() => {
        onChange(!checked);
      }}
      className="group inline-flex items-center gap-2 rounded-control text-caption font-medium text-ink-2 disabled:opacity-50"
    >
      <span
        aria-hidden
        className={cn(
          "relative h-[18px] w-[30px] rounded-full border transition-colors",
          checked ? "border-accent bg-accent" : "border-line-strong bg-surface-3",
        )}
      >
        <span
          className={cn(
            "absolute top-[2px] left-0 size-3 rounded-full transition-transform duration-[var(--dur-quick)]",
            checked ? "translate-x-[14px] bg-on-accent" : "translate-x-[2px] bg-ink-3",
          )}
        />
      </span>
      {hideLabel ? null : <span>{label}</span>}
    </button>
  );
}
