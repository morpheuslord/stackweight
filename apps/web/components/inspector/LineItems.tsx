"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import {
  EnterPrice,
  OwnPriceBadge,
  OwnPriceDetails,
  type PricedResource,
} from "@/components/prices/OwnPrices";
import { useKeepFocus } from "@/components/prices/useKeepFocus";
import { useMe } from "@/lib/api/hooks/auth";
import { usePriceRows } from "@/lib/api/hooks/prices";
import type { PriceProvider } from "@/lib/api/prices-source";
import type { LineItem, UnpricedNote } from "@/lib/api/types";
import { costTotal, money } from "@/lib/format";
import { isPriced, providerOfAddress } from "@/lib/providers";
import { shortAddress } from "@/lib/review";
import { SourceBadge } from "./SourceBadge";

/** The provider whose price list a line item was priced from, from its resource address. */
export function lineProvider(address: string): PriceProvider | null {
  const provider = providerOfAddress(address);
  return isPriced(provider) ? provider : null;
}

/** The Prices page link that opens one SKU of one snapshot in the search. */
export function priceLink(provider: PriceProvider, sku: string, snapshot: string | null): string {
  const q = new URLSearchParams({ tab: "prices", provider, sku });
  if (snapshot && /^[0-9a-f-]{36}$/i.test(snapshot)) q.set("snapshot", snapshot);
  return `/admin?${q.toString()}`;
}

const SNAPSHOT_ID = /^[0-9a-f-]{36}$/i;

/**
 * "Price used": the price row a line item was priced with, read when opened. Every signed-in
 * user can read the row; instance administrators also get a link to it on the Prices page.
 * `action` stands under the row: the way to use another price.
 */
function PriceUsed({ item, action }: { item: LineItem; action?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const provider = lineProvider(item.address);
  const snapshot = item.snapshot_id && SNAPSHOT_ID.test(item.snapshot_id) ? item.snapshot_id : null;
  const rows = usePriceRows(provider, item.sku, snapshot, open);
  const me = useMe();
  if (!item.sku || !provider) return null;
  const found = rows.data;
  const first = found?.rows[0];
  const pulled = found?.snapshot.activated_at ?? found?.snapshot.started_at ?? null;
  return (
    <details
      className="mt-1"
      onToggle={(e) => {
        setOpen(e.currentTarget.open);
      }}
    >
      <summary className="cursor-pointer text-micro text-ink-3">Price used</summary>
      <div className="mt-1 rounded-node border border-line bg-surface-2 px-2.5 py-2 text-micro">
        <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-0.5">
          <dt className="text-ink-3">SKU</dt>
          <dd className="font-mono break-all text-ink">{item.sku}</dd>
          {rows.isPending && open ? (
            <>
              <dt className="text-ink-3">Price</dt>
              <dd className="text-ink-3">Reading the price row…</dd>
            </>
          ) : null}
          {first ? (
            <>
              <dt className="text-ink-3">Price</dt>
              <dd className="tnum text-ink">
                ${Number(first.usd_per_unit).toLocaleString("en-US", { maximumFractionDigits: 10 })}{" "}
                per {first.unit}
                {found.rows.length > 1 ? ` (first of ${String(found.rows.length)} tiers)` : ""}
              </dd>
              {first.description ? (
                <>
                  <dt className="text-ink-3">Row</dt>
                  <dd className="text-ink-2">{first.description}</dd>
                </>
              ) : null}
              <dt className="text-ink-3">Snapshot</dt>
              <dd className="font-mono text-ink-2" title={found.snapshot.id}>
                {found.snapshot.id.slice(0, 8)}
                <span className="font-sans">
                  {found.snapshot.status === "active" ? ", active" : `, ${found.snapshot.status}`}
                </span>
              </dd>
              {pulled ? (
                <>
                  <dt className="text-ink-3">Pulled</dt>
                  <dd className="text-ink-2">
                    <time dateTime={pulled}>{pulled.slice(0, 10)}</time>
                  </dd>
                </>
              ) : null}
            </>
          ) : null}
        </dl>
        {rows.isError ? (
          <p className="mt-1 text-ink-3">
            {rows.error instanceof Error ? rows.error.message : "The price row could not be read."}
          </p>
        ) : null}
        {me.data?.is_superadmin ? (
          <Link
            href={priceLink(provider, item.sku, snapshot)}
            className="mt-1 inline-block text-ink underline underline-offset-2"
          >
            Open in Prices
          </Link>
        ) : null}
        {action ? <div>{action}</div> : null}
      </div>
    </details>
  );
}

/** The plain sentence for an unpriced item, or its engine reason when the server gave none. */
export function whyText(item: LineItem): string | null {
  if (item.why) return item.why;
  return item.reason ? item.reason.replaceAll("_", " ") : null;
}

/** Where data goes, in the words of a line: "the internet", "db instance main". */
const flowTarget = (target: string) =>
  target === "internet" ? "the internet" : shortAddress(target);

/** How the reason of a line starts whose quantity could not be worked out. */
const AMOUNT_UNKNOWN = /^(unknown_input|invalid_quantity|expression_failed)/;

/**
 * Whether an own price can price the line: not a hidden cost or an adjustment, and not a line
 * whose amount is unknown, which needs a usage figure first.
 */
export function takesOwnPrice(line: LineItem): boolean {
  if (line.category === "hidden" || line.component_id.startsWith("adjustment:")) return false;
  return line.quantity !== null || !AMOUNT_UNKNOWN.test(line.reason ?? "");
}

/**
 * Cost line items of one resource; hidden-cost items say so, and each unpriced item says why
 * in a plain sentence. `note` explains a resource with no line items at all. With `resource`,
 * who may change the project's settings can enter a price where there is none, or use another.
 */
export function LineItems({
  items,
  note,
  resource = null,
}: {
  items: LineItem[];
  note?: UnpricedNote | null;
  resource?: PricedResource | null;
}) {
  const [box, expectFocus] = useKeepFocus<HTMLDivElement>();
  return (
    <div ref={box} tabIndex={-1} role="group" aria-label="Cost lines">
      {items.length ? (
        <LinesTable items={items} resource={resource} onSaved={expectFocus} />
      ) : (
        <>
          <p className="text-caption text-ink-3">
            {note
              ? `Not priced. ${note.message}`
              : "No cost lines. The cost sits in the parent resource."}
          </p>
          {note && resource?.canPrice ? (
            <EnterPrice resource={resource} line={null} onSaved={expectFocus} />
          ) : null}
        </>
      )}
    </div>
  );
}

function LinesTable({
  items,
  resource,
  onSaved,
}: {
  items: LineItem[];
  resource: PricedResource | null;
  onSaved: () => void;
}) {
  const enter = (line: LineItem) =>
    resource?.canPrice && takesOwnPrice(line) ? (
      <EnterPrice resource={resource} line={line} onSaved={onSaved} />
    ) : null;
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
        {items.map((i, at) => (
          <tr key={`${i.component_id}-${String(at)}`} className="border-t border-line">
            <td className="py-1.5">
              {i.description}
              {i.flow_target ? ` to ${flowTarget(i.flow_target)}` : null}{" "}
              {i.category === "hidden" ? <SourceBadge source="hidden" reason={i.rule_id} /> : null}
              {i.own_price ? <OwnPriceBadge /> : null}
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
              {i.monthly === null ? enter(i) : null}
              {i.own_price ? (
                <OwnPriceDetails line={i} own={i.own_price} resource={resource} onSaved={onSaved} />
              ) : i.monthly !== null ? (
                <PriceUsed item={i} action={enter(i)} />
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
