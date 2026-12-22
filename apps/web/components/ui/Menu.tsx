"use client";

import { Check } from "lucide-react";
import { DropdownMenu as M } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/lib/cn";
import { animateFrom } from "@/lib/motion";

export const Menu = M.Root;
export const MenuTrigger = M.Trigger;
export const MenuGroup = M.Group;

/** A floating menu (Radix DropdownMenu): arrow keys, typeahead, Esc, focus return. */
export function MenuContent({
  children,
  className,
  align = "start",
  sideOffset = 6,
}: {
  children: ReactNode;
  className?: string;
  align?: "start" | "center" | "end";
  sideOffset?: number;
}) {
  return (
    <M.Portal>
      <M.Content
        align={align}
        sideOffset={sideOffset}
        className={cn("menu", className)}
        ref={(el) => {
          if (el) animateFrom(el, { opacity: 0, y: -4, duration: 0.18 });
        }}
      >
        {children}
      </M.Content>
    </M.Portal>
  );
}

export function MenuItem({
  className,
  danger = false,
  ...rest
}: ComponentProps<typeof M.Item> & { danger?: boolean }) {
  return <M.Item className={cn("menu-item", danger && "danger", className)} {...rest} />;
}

export function MenuCheckItem({
  checked,
  children,
  aside,
  ...rest
}: ComponentProps<typeof M.CheckboxItem> & { aside?: ReactNode }) {
  return (
    <M.CheckboxItem checked={checked} className="menu-item" {...rest}>
      <span className="grid w-3.5 place-items-center">
        <M.ItemIndicator>
          <Check aria-hidden size={14} />
        </M.ItemIndicator>
      </span>
      <span className="flex-1">{children}</span>
      {aside ? <span className="text-ink-3">{aside}</span> : null}
    </M.CheckboxItem>
  );
}

export const MenuRadioGroup = M.RadioGroup;

export function MenuRadioItem({
  children,
  aside,
  ...rest
}: ComponentProps<typeof M.RadioItem> & { aside?: ReactNode }) {
  return (
    <M.RadioItem className="menu-item" {...rest}>
      <span className="grid w-3.5 place-items-center">
        <M.ItemIndicator>
          <Check aria-hidden size={14} />
        </M.ItemIndicator>
      </span>
      <span className="flex-1">{children}</span>
      {aside ? <span className="text-ink-3">{aside}</span> : null}
    </M.RadioItem>
  );
}

export function MenuSeparator() {
  return <M.Separator className="menu-sep" />;
}

export function MenuLabel({ children }: { children: ReactNode }) {
  return <M.Label className="menu-label">{children}</M.Label>;
}
