import { Children, type ReactNode } from "react";
import type { StepKind } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { delta } from "@/lib/history/format";

/** A price difference: red with a plus costs more, green with a minus costs less. */
export function Delta({
  value,
  className,
}: {
  value: number | null | undefined;
  className?: string;
}) {
  const d = delta(value);
  return <span className={cn("hx-d", d.tone, className)}>{d.text}</span>;
}

export type MarkKind = StepKind | "same";

const MARKS: Record<MarkKind, { name: string; sign: string }> = {
  add: { name: "Added", sign: "+" },
  remove: { name: "Removed", sign: "−" },
  change: { name: "Changed", sign: "" },
  follow: { name: "Knock-on effect", sign: "↳" },
  load: { name: "Load changed", sign: "L" },
  price: { name: "Provider price changed", sign: "$" },
  priced: { name: "Priced for the first time", sign: "?" },
  same: { name: "Unchanged", sign: "" },
};

/** What happened, as a shape: colour is kept for cost and load. */
export function Mark({ kind, hidden = false }: { kind: MarkKind; hidden?: boolean }) {
  const m = MARKS[kind];
  return (
    <span
      className={cn("hx-mark", kind)}
      {...(hidden ? { "aria-hidden": true } : { role: "img", "aria-label": m.name })}
    >
      {m.sign}
    </span>
  );
}

/** The words of a tag, for the tooltip of one that is cut short. */
function textOf(children: ReactNode): string | undefined {
  const parts = Children.toArray(children);
  return parts.every((p) => typeof p === "string" || typeof p === "number")
    ? parts.join("")
    : undefined;
}

export function Tag({
  children,
  tone,
  title,
}: {
  children: ReactNode;
  tone?: "live" | "name" | "dashed" | undefined;
  title?: string;
}) {
  return (
    <span className={cn("hx-tag", tone)} title={title ?? textOf(children)}>
      {children}
    </span>
  );
}

/** Two figures with a dimension line between them and the difference on it. */
export function Verdict({
  before,
  after,
  between,
}: {
  before: { label: ReactNode; value: string };
  after: { label: ReactNode; value: string };
  between: ReactNode;
}) {
  return (
    <div className="hx-verdict">
      <div>
        <div className="k">{before.label}</div>
        <div className="n was">{before.value}</div>
      </div>
      <div className="hx-dim">
        <i aria-hidden />
        <b>{between}</b>
      </div>
      <div>
        <div className="k">{after.label}</div>
        <div className="n">{after.value}</div>
      </div>
    </div>
  );
}

/** Four figures under a verdict. */
export function Facts({ items }: { items: { k: string; v: ReactNode }[] }) {
  return (
    <dl className="hx-facts">
      {items.map((f) => (
        <div key={f.k}>
          <dt>{f.k}</dt>
          <dd>{f.v}</dd>
        </div>
      ))}
    </dl>
  );
}
