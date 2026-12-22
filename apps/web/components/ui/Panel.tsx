import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/cn";

interface PanelProps extends Omit<HTMLAttributes<HTMLElement>, "title"> {
  title?: ReactNode;
  actions?: ReactNode;
  description?: ReactNode;
  /** A mono eyebrow above the title, like "sheet 03". */
  eyebrow?: ReactNode;
  as?: "section" | "div" | "aside";
  bodyClassName?: string;
  /** Draw the header as its own band with a hairline under it. */
  ruled?: boolean;
}

/** A white sheet on the paper. Headings are real headings. */
export function Panel({
  title,
  actions,
  description,
  eyebrow,
  as: Tag = "section",
  ruled = false,
  className,
  bodyClassName,
  children,
  ...rest
}: PanelProps) {
  return (
    <Tag className={cn("panel", className)} {...rest}>
      {title || actions ? (
        <header
          className={cn(
            "flex items-start justify-between gap-4",
            ruled ? "border-b border-line px-[18px] py-3.5" : "px-5 pt-4",
          )}
        >
          <div className="min-w-0">
            {eyebrow ? <p className="eyebrow mb-1">{eyebrow}</p> : null}
            {title ? <h2 className="type-heading text-h3 text-ink">{title}</h2> : null}
            {description ? (
              <p className="mt-1 max-w-[68ch] text-caption text-ink-3">{description}</p>
            ) : null}
          </div>
          {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
        </header>
      ) : null}
      <div className={cn(ruled ? "p-[18px]" : "px-5 pt-3 pb-5", bodyClassName)}>{children}</div>
    </Tag>
  );
}
