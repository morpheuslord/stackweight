"use client";

import { useRef, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/lib/cn";

export interface TabItem<T extends string> {
  id: T;
  label: ReactNode;
}

interface TabsProps<T extends string> {
  /** Prefix for tab and panel ids. */
  idBase: string;
  label: string;
  items: TabItem<T>[];
  value: T;
  onChange: (id: T) => void;
  className?: string;
  /**
   * seg: a segmented control; underline: text tabs with an ink rule under the active one;
   * chips: separate pills that scroll sideways on a phone.
   */
  variant?: "seg" | "underline" | "chips";
  size?: "sm" | "md";
}

export const tabId = (base: string, id: string) => `${base}-tab-${id}`;
export const panelId = (base: string, id: string) => `${base}-panel-${id}`;

/**
 * WAI-ARIA tabs with roving focus: arrows, Home and End move between tabs. Drawn as a
 * segmented control or as underline tabs; the selected tab is ink either way.
 */
export function Tabs<T extends string>({
  idBase,
  label,
  items,
  value,
  onChange,
  className,
  variant = "seg",
  size = "md",
}: TabsProps<T>) {
  const refs = useRef(new Map<T, HTMLButtonElement>());
  const onKey = (e: KeyboardEvent) => {
    const i = items.findIndex((t) => t.id === value);
    const next =
      e.key === "ArrowRight"
        ? items[(i + 1) % items.length]
        : e.key === "ArrowLeft"
          ? items[(i - 1 + items.length) % items.length]
          : e.key === "Home"
            ? items[0]
            : e.key === "End"
              ? items.at(-1)
              : undefined;
    if (!next) return;
    e.preventDefault();
    onChange(next.id);
    refs.current.get(next.id)?.focus();
  };
  return (
    <div
      role="tablist"
      aria-label={label}
      className={cn(
        { seg: "seg", underline: "utabs", chips: "hx-chips big" }[variant],
        variant === "seg" && size === "sm" && "sm",
        className,
      )}
      onKeyDown={onKey}
    >
      {items.map((t) => {
        const selected = t.id === value;
        return (
          <button
            key={t.id}
            ref={(el) => {
              if (el) refs.current.set(t.id, el);
            }}
            role="tab"
            type="button"
            id={tabId(idBase, t.id)}
            aria-selected={selected}
            aria-controls={panelId(idBase, t.id)}
            tabIndex={selected ? 0 : -1}
            onClick={() => {
              onChange(t.id);
            }}
          >
            {t.label}
          </button>
        );
      })}
    </div>
  );
}
