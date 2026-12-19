import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/cn";

interface PanelProps extends Omit<HTMLAttributes<HTMLElement>, "title"> {
  title?: ReactNode;
  actions?: ReactNode;
  description?: ReactNode;
  as?: "section" | "div" | "aside";
  bodyClassName?: string;
}

/** A white sheet on the drafting-film background. Headings are real headings. */
export function Panel({
  title,
  actions,
  description,
  as: Tag = "section",
  className,
  bodyClassName,
  children,
  ...rest
}: PanelProps) {
  return (
    <Tag className={cn("rounded-panel border border-line bg-surface", className)} {...rest}>
      {title || actions ? (
        <header className="flex items-start justify-between gap-4 px-5 pt-4">
          <div className="min-w-0">
            {title ? <h2 className="type-heading text-lead text-ink">{title}</h2> : null}
            {description ? (
              <p className="mt-1 max-w-[68ch] text-caption text-ink-3">{description}</p>
            ) : null}
          </div>
          {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
        </header>
      ) : null}
      <div className={cn("px-5 pt-3 pb-5", bodyClassName)}>{children}</div>
    </Tag>
  );
}
