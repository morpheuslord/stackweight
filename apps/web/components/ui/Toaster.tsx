"use client";

import { Check, CircleAlert, TriangleAlert } from "lucide-react";
import { Toast as T } from "radix-ui";
import { useSyncExternalStore } from "react";
import { animateFrom } from "@/lib/motion";
import { dismissToast, readToasts, readToastsServer, subscribeToasts } from "@/lib/toast";

const ICON = { ok: Check, warn: TriangleAlert, err: CircleAlert } as const;

/** Shows queued toasts in the bottom right (Radix Toast: F8 focuses the region). */
export function Toaster() {
  const items = useSyncExternalStore(subscribeToasts, readToasts, readToastsServer);
  return (
    <T.Provider duration={5000} label="Notifications">
      {items.map((t) => {
        const Icon = ICON[t.tone ?? "ok"];
        return (
          <T.Root
            key={t.id}
            ref={(el) => {
              if (el) animateFrom(el, { opacity: 0, y: 12, duration: 0.26 });
            }}
            onOpenChange={(open) => {
              if (!open) dismissToast(t.id);
            }}
            className="flex w-[360px] max-w-[calc(100vw-32px)] items-start gap-3 rounded-[10px] border border-line-2 bg-surface px-3.5 py-3 text-control shadow-2"
          >
            <Icon
              aria-hidden
              size={16}
              className={
                t.tone === "err"
                  ? "mt-0.5 text-error"
                  : t.tone === "warn"
                    ? "mt-0.5 text-warn"
                    : "mt-0.5"
              }
            />
            <div className="min-w-0 flex-1">
              <T.Title className="font-medium text-ink">{t.title}</T.Title>
              {t.description ? (
                <T.Description className="mt-0.5 text-caption text-ink-3">
                  {t.description}
                </T.Description>
              ) : null}
            </div>
            {t.action ? (
              <T.Action altText={t.action.label} asChild>
                <button type="button" className="btn sm ghost" onClick={t.action.onAction}>
                  {t.action.label}
                </button>
              </T.Action>
            ) : (
              <T.Close className="btn sm ghost" aria-label="Dismiss">
                Close
              </T.Close>
            )}
          </T.Root>
        );
      })}
      <T.Viewport className="fixed right-4 bottom-4 z-[80] flex flex-col gap-2 outline-none" />
    </T.Provider>
  );
}
