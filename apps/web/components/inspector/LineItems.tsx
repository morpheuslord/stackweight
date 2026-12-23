import type { LineItem, UnpricedNote } from "@/lib/api/types";
import { costTotal, money } from "@/lib/format";
import { SourceBadge } from "./SourceBadge";

/** The plain sentence for an unpriced item, or its engine reason when the server gave none. */
export function whyText(item: LineItem): string | null {
  if (item.why) return item.why;
  return item.reason ? item.reason.replaceAll("_", " ") : null;
}

/**
 * Cost line items of one resource; hidden-cost items say so, and each unpriced item says why
 * in a plain sentence. `note` explains a resource with no line items at all.
 */
export function LineItems({ items, note }: { items: LineItem[]; note?: UnpricedNote | null }) {
  if (!items.length)
    return (
      <p className="text-caption text-ink-3">
        {note
          ? `Not priced. ${note.message}`
          : "No cost lines. The cost sits in the parent resource."}
      </p>
    );
  const total = costTotal(
    items.reduce((s, i) => s + (i.monthly ?? 0), 0),
    items.filter((i) => i.monthly === null).length,
    { cents: true },
  );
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
              {i.tier_pool ? (
                <span className="block text-ink-3">
                  Tiers run on {String(i.tier_pool.lines)} lines together:{" "}
                  {i.tier_pool.quantity.toLocaleString("en-US", { maximumFractionDigits: 2 })}{" "}
                  {i.unit}
                </span>
              ) : null}
              {i.monthly === null && whyText(i) ? (
                <span className="block text-ink-3">{whyText(i)}</span>
              ) : null}
            </td>
            <td className={`tnum py-1.5 text-right ${i.monthly === null ? "text-ink-3" : ""}`}>
              {i.monthly === null ? "unknown" : money(i.monthly, { cents: true })}
            </td>
          </tr>
        ))}
        <tr className="border-t border-line-strong font-semibold">
          <td className="py-1.5">
            Total
            {total.note ? (
              <span className="block font-normal text-band-mid">{total.note}</span>
            ) : null}
          </td>
          <td className="tnum py-1.5 text-right" data-testid="line-items-total">
            {total.text}
          </td>
        </tr>
      </tbody>
    </table>
  );
}
