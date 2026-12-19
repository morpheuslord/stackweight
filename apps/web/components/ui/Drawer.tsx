"use client";

import { X } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { cn } from "@/lib/cn";

interface DrawerProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  width?: string;
}

/**
 * Side sheet built on the native modal <dialog>: focus moves in and is trapped, Esc
 * closes, and focus returns to the opener.
 */
export function Drawer({
  open,
  onClose,
  title,
  description,
  actions,
  children,
  width = "min(920px, 94vw)",
}: DrawerProps) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      aria-labelledby="drawer-title"
      onClose={onClose}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      style={{ width }}
      className={cn(
        "fixed inset-y-0 right-0 left-auto m-0 h-dvh max-h-none max-w-none border-l border-line bg-paper p-0 text-ink shadow-float",
        "backdrop:bg-[rgb(12_21_32/0.45)] open:animate-[sheet-in_var(--dur-sheet)_var(--ease-out)]",
      )}
    >
      <div className="flex h-full flex-col">
        <header className="flex items-start gap-4 border-b border-line bg-surface px-6 py-4">
          <div className="min-w-0 flex-1">
            <h2 id="drawer-title" className="type-heading text-h1">
              {title}
            </h2>
            {description ? (
              <p className="mt-1 max-w-[72ch] text-caption text-ink-3">{description}</p>
            ) : null}
          </div>
          {actions}
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded-control p-1.5 text-ink-2 hover:bg-surface-3"
          >
            <X aria-hidden size={18} />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">{children}</div>
      </div>
    </dialog>
  );
}
