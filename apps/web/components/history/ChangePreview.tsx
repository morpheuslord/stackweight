import type { ReactNode } from "react";
import type { Change } from "@/lib/api/types";
import { dollars, plural } from "@/lib/history/format";
import { ScalingChanges } from "@/components/scaling/ScalingChanges";
import { Delta, Mark } from "./parts";

/** A change in a few lines: both totals and the steps that weigh most. */
export function ChangePreview({
  title,
  change,
  max = 5,
  children,
}: {
  title: ReactNode;
  change: Change;
  max?: number;
  children?: ReactNode;
}) {
  const steps = [...change.steps].sort((a, b) => Math.abs(b.usd ?? 0) - Math.abs(a.usd ?? 0));
  const shown = steps.slice(0, steps.length > max + 1 ? max : max + 1);
  const rest = steps.length - shown.length;
  return (
    <section className="hx-preview">
      <header>
        <h3 className="text-control font-semibold">{title}</h3>
        <span className="text-right text-control">
          <span className="text-ink-3">{dollars(change.before.total_usd)} to </span>
          <b className="font-semibold">{dollars(change.after.total_usd)}</b>{" "}
          <Delta value={change.delta_usd} />
        </span>
      </header>
      {shown.length ? (
        <ul>
          {shown.map((s) => (
            <li key={s.id}>
              <Mark kind={s.kind} />
              <span className="min-w-0 break-words">{s.title}</span>
              <Delta value={s.usd} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="px-3.5 py-3 text-control text-ink-2">Nothing moves the price.</p>
      )}
      {rest > 0 ? (
        <p className="px-3.5 pb-2.5 pl-[42px] text-caption text-ink-3">
          and {plural(rest, "smaller change")}
        </p>
      ) : null}
      <ScalingChanges changes={change.scaling?.slice(0, max)} bare />
      {children}
    </section>
  );
}
