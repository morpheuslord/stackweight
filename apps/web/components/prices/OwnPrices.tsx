"use client";

import { Plus } from "lucide-react";
import { useState, type ReactElement } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { QueryState } from "@/components/ui/QueryState";
import { ScrollBox } from "@/components/ui/ScrollBox";
import { useAllOwnPrices, useOwnPrices, useRemoveOwnPrice } from "@/lib/api/hooks/own-prices";
import type {
  LibraryOwnPrice,
  LineItem,
  OwnPrice,
  OwnPriceUsed,
  Permission,
  Project,
} from "@/lib/api/types";
import { OWN_PRICE_COMPONENT } from "@/lib/api/types";
import { ownPriceCharge, ownPriceFor, ownPriceText } from "@/lib/own-prices";
import { toast } from "@/lib/toast";
import { OwnPriceDialog, type OwnPriceTarget } from "./OwnPriceForm";
import { useKeepFocus } from "./useKeepFocus";

/** Whether the caller may enter, change and remove the project's own prices. */
export const mayPrice = (project: { my_permissions: Permission[] }): boolean =>
  project.my_permissions.includes("project.settings.update");

/** Marks a price that somebody entered: a filled square and the words, never a colour alone. */
export function OwnPriceBadge() {
  return <span className="src override">Your price</span>;
}

/** The resource that the inspector shows, as far as its own prices need it. */
export interface PricedResource {
  projectId: string;
  type: string;
  region: string | null;
  canPrice: boolean;
}

function targetOf(resource: PricedResource, line: LineItem | null): OwnPriceTarget {
  const charge = line && line.component_id !== OWN_PRICE_COMPONENT ? line : null;
  return {
    type: resource.type,
    component: charge?.component_id ?? null,
    region: resource.region,
    unit: charge && charge.quantity !== null ? charge.unit : null,
    pulled: line ? (line.own_price?.instead_of_pulled ?? line.monthly !== null) : false,
    name: charge?.description ?? "Whole resource",
  };
}

/** The way to enter a price for a line, or for a resource without lines. */
export function EnterPrice({
  resource,
  line,
  onSaved,
}: {
  resource: PricedResource;
  line: LineItem | null;
  onSaved: () => void;
}) {
  const target = targetOf(resource, line);
  const quiet = target.pulled;
  const label = quiet ? "Use my own price" : "Enter a price";
  return (
    <OwnPriceDialog
      projectId={resource.projectId}
      target={target}
      onSaved={onSaved}
      trigger={
        <Button
          size="sm"
          variant={quiet ? "ghost" : "secondary"}
          className="mt-1"
          aria-label={line ? `${label} for ${line.description}` : undefined}
        >
          {label}
        </Button>
      }
    />
  );
}

/** Who entered a price and when, as far as it is known. */
const entered = (p: Pick<OwnPriceUsed, "entered_by" | "entered_on">): string =>
  [p.entered_by ? `by ${p.entered_by}` : null, p.entered_on ? `on ${p.entered_on}` : null]
    .filter(Boolean)
    .join(" ") || "Not known";

/** "Price used" of a line that has an own price, with Change and Remove for who may. */
export function OwnPriceDetails({
  line,
  own,
  resource,
  onSaved,
}: {
  line: LineItem;
  own: OwnPriceUsed;
  resource: PricedResource | null;
  onSaved: () => void;
}) {
  const [open, setOpen] = useState(false);
  const canPrice = resource?.canPrice === true;
  const list = useOwnPrices(resource?.projectId ?? "", canPrice && open);
  const target = resource ? targetOf(resource, line) : undefined;
  const price = target
    ? ownPriceFor(list.data ?? [], target.type, target.component, target.region)
    : undefined;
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
          <dt className="text-ink-3">Price</dt>
          <dd className="tnum break-words text-ink">{ownPriceText(own)}</dd>
          <dt className="text-ink-3">From</dt>
          <dd className="break-words text-ink-2">{own.note}</dd>
          <dt className="text-ink-3">Entered</dt>
          <dd className="break-words text-ink-2">{entered(own)}</dd>
          {own.instead_of_pulled ? (
            <>
              <dt className="text-ink-3">Used</dt>
              <dd className="text-ink-2">Instead of the pulled price</dd>
            </>
          ) : null}
        </dl>
        {resource && canPrice && price ? (
          <div className="mt-2 flex flex-wrap gap-2">
            <OwnPriceDialog
              projectId={resource.projectId}
              target={target}
              price={price}
              onSaved={onSaved}
              trigger={
                <Button size="sm" aria-label={`Change your price for ${line.description}`}>
                  Change
                </Button>
              }
            />
            <RemoveOwnPrice
              projectId={resource.projectId}
              price={price}
              onRemoved={onSaved}
              trigger={
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Remove your price for ${line.description}`}
                >
                  Remove
                </Button>
              }
            />
          </div>
        ) : null}
        {canPrice ? <ErrorNote error={list.error} /> : null}
      </div>
    </details>
  );
}

/** Asks before a price is removed. The focus comes back to the button that opened it. */
function RemoveOwnPrice({
  projectId,
  price,
  admin = false,
  trigger,
  onRemoved,
}: {
  projectId: string;
  price: OwnPrice;
  admin?: boolean;
  trigger: ReactElement;
  onRemoved?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const remove = useRemoveOwnPrice(projectId, admin);
  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) remove.reset();
      }}
    >
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent
        title="Remove this price?"
        description={`${ownPriceText(price)}, for ${price.type}. Estimates go back to the pulled price, or show the cost as unknown where there is none.`}
        footer={
          <>
            <Button
              onClick={() => {
                setOpen(false);
              }}
            >
              Keep price
            </Button>
            <Button
              variant="danger"
              pending={remove.isPending}
              onClick={() => {
                remove.mutate(price.id, {
                  onSuccess: () => {
                    toast({ title: "The price is removed", tone: "ok" });
                    onRemoved?.();
                    setOpen(false);
                  },
                });
              }}
            >
              Remove price
            </Button>
          </>
        }
      >
        <p className="break-words text-ink-2">It came from: {price.note}</p>
        <ErrorNote error={remove.error} />
      </DialogContent>
    </Dialog>
  );
}

const TH = "px-3 py-2.5 font-medium first:pl-[18px]";
const TD = "px-3 py-2.5 first:pl-[18px]";

/** The prices as a table; with `projectOf` each row says whose project it belongs to. */
function OwnPricesTable<P extends OwnPrice>({
  prices,
  projectId,
  projectOf,
  mayChange,
  admin = false,
  onChanged,
}: {
  prices: P[];
  projectId: (price: P) => string;
  projectOf?: (price: P) => { organisation: string; name: string };
  mayChange: boolean;
  admin?: boolean;
  onChanged: () => void;
}) {
  const heads = [
    ...(projectOf ? ["Organisation", "Project"] : []),
    "Type",
    "Charge",
    "Region",
    "Price",
    "Where it comes from",
    "Entered",
  ];
  return (
    <ScrollBox label="Own prices">
      <table className="w-full min-w-[760px] text-left text-caption">
        <caption className="sr-only">Prices that people entered</caption>
        <thead>
          <tr className="border-b border-line text-micro text-ink-3">
            {heads.map((h) => (
              <th key={h} scope="col" className={TH}>
                {h}
              </th>
            ))}
            {mayChange ? (
              <th scope="col" className={TH}>
                <span className="sr-only">Actions</span>
              </th>
            ) : null}
          </tr>
        </thead>
        <tbody>
          {prices.map((p) => {
            const project = projectOf?.(p);
            const what = `${p.type}, ${ownPriceCharge(p.component)}${p.region ? `, ${p.region}` : ""}`;
            return (
              <tr key={`${projectId(p)}/${p.id}`} className="border-t border-line align-top">
                {project ? (
                  <>
                    <td className={`${TD} text-ink-2`}>{project.organisation}</td>
                    <td className={`${TD} text-ink`}>{project.name}</td>
                  </>
                ) : null}
                <td className={`${TD} min-w-[22ch] font-mono break-words text-ink`}>{p.type}</td>
                <td className={`${TD} text-ink-2`}>{ownPriceCharge(p.component)}</td>
                <td className={`${TD} text-ink-2`}>
                  {p.region ? (
                    <span className="font-mono whitespace-nowrap">{p.region}</span>
                  ) : (
                    "Every region"
                  )}
                </td>
                <td className={`${TD} tnum text-ink`}>
                  {ownPriceText(p)}
                  {p.usd_rate ? (
                    <span className="block text-ink-3">
                      {p.usd_rate} {p.currency} per US dollar
                    </span>
                  ) : null}
                  {p.replaces ? (
                    <span className="block text-ink-3">Instead of the pulled price</span>
                  ) : null}
                </td>
                <td className={`${TD} max-w-[260px] break-words text-ink-2`}>{p.note}</td>
                <td className={`${TD} break-words text-ink-2`}>{entered(p)}</td>
                {mayChange ? (
                  <td className={TD}>
                    <span className="flex justify-end gap-2">
                      <OwnPriceDialog
                        projectId={projectId(p)}
                        price={p}
                        admin={admin}
                        trigger={
                          <Button size="sm" aria-label={`Change the price of ${what}`}>
                            Change
                          </Button>
                        }
                      />
                      <RemoveOwnPrice
                        projectId={projectId(p)}
                        price={p}
                        admin={admin}
                        onRemoved={onChanged}
                        trigger={
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-label={`Remove the price of ${what}`}
                          >
                            Remove
                          </Button>
                        }
                      />
                    </span>
                  </td>
                ) : null}
              </tr>
            );
          })}
        </tbody>
      </table>
    </ScrollBox>
  );
}

/** Project settings: the prices that people entered for this project. */
export function OwnPrices({ project }: { project: Project }) {
  const list = useOwnPrices(project.id);
  const mayChange = mayPrice(project);
  const [heading, expectFocus] = useKeepFocus<HTMLHeadingElement>();
  return (
    <section
      aria-labelledby="own-prices-heading"
      className="sheet mt-5 max-w-[860px] overflow-hidden"
      data-settle
    >
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-[18px] py-3.5">
        <div className="min-w-0 flex-1 basis-60">
          <h2
            id="own-prices-heading"
            ref={heading}
            tabIndex={-1}
            className="text-h3 font-semibold text-ink"
          >
            Own prices
          </h2>
          <p className="mt-1 max-w-[68ch] text-caption text-ink-3">
            Prices you enter where the price lists have none, or have one that is not yours. New
            price lists leave them as they are.
          </p>
        </div>
        {mayChange ? (
          <OwnPriceDialog
            projectId={project.id}
            trigger={
              <Button size="sm">
                <Plus aria-hidden size={14} />
                Add price
              </Button>
            }
          />
        ) : null}
      </header>
      <div className={list.isSuccess ? undefined : "p-[18px]"}>
        <QueryState query={list} what="the own prices" rows={2}>
          {list.data?.length ? (
            <OwnPricesTable
              prices={list.data}
              projectId={() => project.id}
              mayChange={mayChange}
              onChanged={expectFocus}
            />
          ) : (
            <p className="px-[18px] py-4 text-caption text-ink-3">
              No own prices.{" "}
              {mayChange
                ? "You can also enter one next to a cost line without a price, in a scan."
                : "Only maintainers can enter one."}
            </p>
          )}
        </QueryState>
      </div>
    </section>
  );
}

/** Admin, Prices: the prices that people entered in every project. */
export function AllOwnPrices() {
  const list = useAllOwnPrices();
  const [heading, expectFocus] = useKeepFocus<HTMLHeadingElement>();
  return (
    <section aria-labelledby="all-own-prices" className="panel overflow-hidden">
      <header className="border-b border-line px-[18px] py-3.5">
        <h2
          id="all-own-prices"
          ref={heading}
          tabIndex={-1}
          className="type-heading text-h3 text-ink"
        >
          Own prices
        </h2>
        <p className="mt-1 max-w-[68ch] text-caption text-ink-3">
          Prices that people entered in their projects. Many for the same charge can mean that the
          price lists miss it.
        </p>
      </header>
      <div className={list.isSuccess ? undefined : "p-[18px]"}>
        <QueryState query={list} what="the own prices" rows={2}>
          {list.data?.length ? (
            <OwnPricesTable<LibraryOwnPrice>
              admin
              mayChange
              prices={list.data}
              projectId={(p) => p.project_id}
              projectOf={(p) => ({ organisation: p.organisation, name: p.project_name })}
              onChanged={expectFocus}
            />
          ) : (
            <p className="px-[18px] py-4 text-caption text-ink-3">
              Nobody has entered a price of their own.
            </p>
          )}
        </QueryState>
      </div>
    </section>
  );
}
