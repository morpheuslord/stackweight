"use client";

import { X } from "lucide-react";
import { Dialog as D } from "radix-ui";
import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import { animateFrom } from "@/lib/motion";

export const Dialog = D.Root;
export const DialogTrigger = D.Trigger;
export const DialogClose = D.Close;

interface DialogContentProps {
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  className?: string;
  /** Width in px; 480 by default. */
  width?: number;
}

/**
 * A modal sheet (Radix Dialog): focus moves in and is trapped, Esc and the scrim close it,
 * and focus returns to the trigger. It rises in with GSAP unless motion is reduced.
 */
export function DialogContent({
  title,
  description,
  children,
  footer,
  className,
  width = 480,
}: DialogContentProps) {
  return (
    <D.Portal>
      <D.Overlay
        className="scrim z-50"
        ref={(el) => {
          if (el) animateFrom(el, { opacity: 0, duration: 0.2 });
        }}
      />
      <D.Content
        ref={(el) => {
          if (el) animateFrom(el, { opacity: 0, y: 10, scale: 0.985, duration: 0.28 });
        }}
        className={cn(
          "floating fixed top-1/2 left-1/2 z-50 flex max-h-[min(88dvh,760px)] w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 flex-col rounded-sheet",
          className,
        )}
        style={{ maxWidth: width }}
      >
        <header className="flex items-start gap-4 border-b border-line px-6 pt-5 pb-4">
          <div className="min-w-0 flex-1">
            <D.Title className="type-heading text-h2 text-ink">{title}</D.Title>
            {description ? (
              <D.Description className="mt-1.5 text-control text-ink-3">
                {description}
              </D.Description>
            ) : (
              <D.Description className="sr-only">{title}</D.Description>
            )}
          </div>
          <D.Close className="icon-btn -mt-1 -mr-2" aria-label="Close">
            <X aria-hidden size={16} />
          </D.Close>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">{children}</div>
        {footer ? (
          <footer className="flex items-center justify-end gap-2 rounded-b-sheet border-t border-line bg-surface-2 px-6 py-3.5">
            {footer}
          </footer>
        ) : null}
      </D.Content>
    </D.Portal>
  );
}
