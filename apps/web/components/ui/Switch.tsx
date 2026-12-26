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

/** On/off control: ink when on, a grey track when off. The label always names it. */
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
      className="group inline-flex min-h-6 items-center gap-2 rounded-control text-left text-control text-ink disabled:cursor-not-allowed disabled:opacity-50"
    >
      <span
        aria-hidden
        className={cn(
          "relative h-5 w-[34px] flex-none rounded-full border transition-colors duration-[var(--dur-quick)]",
          checked ? "border-primary bg-primary" : "border-line-strong bg-surface-3",
        )}
      >
        <span
          className={cn(
            "absolute top-[2px] left-0 size-3.5 rounded-full transition-transform duration-[var(--dur-quick)] ease-[var(--ease-out)]",
            checked ? "translate-x-[16px] bg-on-primary" : "translate-x-[2px] bg-ink-3",
          )}
        />
      </span>
      {hideLabel ? null : <span>{label}</span>}
    </button>
  );
}
