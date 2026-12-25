import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/** A page's eyebrow, title and lede, with its main actions on the right. */
export function PageHead({
  eyebrow,
  title,
  lede,
  actions,
  className,
  titleId,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  lede?: ReactNode;
  actions?: ReactNode;
  className?: string;
  titleId?: string;
}) {
  return (
    <div className={cn("page-head", className)} data-settle>
      <div className="min-w-0 flex-1 max-sm:basis-full">
        {eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}
        <h1 id={titleId} className={cn("page-title", eyebrow ? "mt-1.5" : undefined)}>
          {title}
        </h1>
        {lede ? <p className="lede mt-1.5 max-w-[80ch]">{lede}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}
