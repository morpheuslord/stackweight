"use client";

import { Tooltip as T } from "radix-ui";
import type { ReactElement, ReactNode } from "react";

export const TooltipProvider = T.Provider;

/** An ink tooltip. Supplementary only: never the sole place a fact is written. */
export function Tooltip({
  content,
  children,
  side = "top",
}: {
  content: ReactNode;
  children: ReactElement;
  side?: "top" | "bottom" | "left" | "right";
}) {
  // Its own provider, so a tooltip also works outside the app's providers (tests, portals).
  return (
    <T.Provider delayDuration={350}>
      <T.Root>
        <T.Trigger asChild>{children}</T.Trigger>
        <T.Portal>
          <T.Content side={side} sideOffset={6} className="tip">
            {content}
            <T.Arrow width={10} height={5} className="fill-ink" />
          </T.Content>
        </T.Portal>
      </T.Root>
    </T.Provider>
  );
}
