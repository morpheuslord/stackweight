import type { LineItem } from "@/lib/api/types";
import { money } from "@/lib/format";
import { SourceBadge } from "./SourceBadge";

/** Cost line items of one resource; hidden-cost items say so. */
export function LineItems({ items }: { items: LineItem[] }) {
  if (!items.length)
    return (
      <p className="text-caption text-ink-3">
        No cost lines. The cost sits in the parent resource.
      </p>
    );
  const total = items.reduce((s, i) => s + (i.monthly ?? 0), 0);
  return (
    <table className="w-full text-caption">
      <caption className="sr-only">Monthly cost lines</caption>
      <thead>
        <tr className="text-left text-ink-3">
          <th scope="col" className="py-1 font-medium">
            Line item
          </th>
          <th scope="col" className="py-1 text-right font-medium">
            $/month
          </th>
        </tr>
      </thead>
      <tbody>
        {items.map((i) => (
          <tr key={i.component_id} className="border-t border-line">
            <td className="py-1.5">
              {i.description}{" "}
              {i.category === "hidden" ? <SourceBadge source="hidden" reason={i.rule_id} /> : null}
              {i.reason ? (
                <span className="block text-ink-3">{i.reason.replaceAll("_", " ")}</span>
              ) : null}
            </td>
            <td className={`tnum py-1.5 text-right ${i.monthly === null ? "text-ink-3" : ""}`}>
              {i.monthly === null ? "unknown" : money(i.monthly, { cents: true })}
            </td>
          </tr>
        ))}
        <tr className="border-t border-line-strong font-semibold">
          <td className="py-1.5">Total</td>
          <td className="tnum py-1.5 text-right">{money(total, { cents: true })}</td>
        </tr>
      </tbody>
    </table>
  );
}
