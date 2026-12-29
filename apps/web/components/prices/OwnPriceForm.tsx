"use client";

import { useId, useRef, useState, type ReactElement } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select, Textarea } from "@/components/ui/Field";
import { Switch } from "@/components/ui/Switch";
import { useSaveOwnPrice } from "@/lib/api/hooks/own-prices";
import type { OwnPrice } from "@/lib/api/types";
import {
  CURRENCY_SUGGESTIONS,
  draftOf,
  MAX_NOTE,
  ownPriceCharge,
  ownPriceErrors,
  TIME_UNITS,
  toOwnPrice,
  type OwnPriceDraft,
} from "@/lib/own-prices";
import { toast } from "@/lib/toast";

/** The charge that a price is entered for, when the form is opened from a cost line. */
export interface OwnPriceTarget {
  type: string;
  /** Null for a resource without cost lines, which gets one price as a whole. */
  component: string | null;
  /** The region the resource runs in, when it is known. */
  region: string | null;
  /** The line's own unit; null when it has no quantity and takes an hour or a month. */
  unit: string | null;
  /** Whether the price lists have a price for it, which the own one can replace. */
  pulled: boolean;
  /** What the line is called on the screen. */
  name: string;
}

interface OwnPriceDialogProps {
  projectId: string;
  /** The button that opens it; the focus comes back to it. */
  trigger: ReactElement;
  target?: OwnPriceTarget | undefined;
  /** The price to change; a new one is added without it. */
  price?: OwnPrice | undefined;
  /** Save through the price library, as an instance administrator. */
  admin?: boolean;
  onSaved?: (() => void) | undefined;
}

const EMPTY: OwnPriceDraft = {
  type: "",
  component: "",
  region: "",
  amount: "",
  currency: "USD",
  usdRate: "",
  unit: "month",
  per: "1",
  note: "",
  replaces: false,
};

function startOf(target: OwnPriceTarget | undefined, price: OwnPrice | undefined): OwnPriceDraft {
  if (price) return draftOf(price);
  if (!target) return EMPTY;
  return {
    ...EMPTY,
    type: target.type,
    component: target.component ?? "",
    unit: target.unit ?? "month",
    // Somebody who enters a price next to a pulled one wants theirs; the switch says so.
    replaces: target.pulled,
  };
}

/** A button that opens the form for a price of one's own. */
export function OwnPriceDialog({ trigger, ...rest }: OwnPriceDialogProps) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      {open ? (
        <OwnPriceForm
          {...rest}
          onClose={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </Dialog>
  );
}

function OwnPriceForm({
  projectId,
  target,
  price,
  admin = false,
  onSaved,
  onClose,
}: Omit<OwnPriceDialogProps, "trigger"> & { onClose: () => void }) {
  const save = useSaveOwnPrice(projectId, admin);
  const formId = useId();
  const form = useRef<HTMLFormElement>(null);
  const [draft, setDraft] = useState(() => startOf(target, price));
  const [tried, setTried] = useState(false);
  const errors = ownPriceErrors(draft);
  const show = (field: keyof OwnPriceDraft) => (tried ? errors[field] : undefined);
  const set = (patch: Partial<OwnPriceDraft>) => {
    setDraft((d) => ({ ...d, ...patch }));
  };
  // What the price is for is settled when it comes from a line, or is there already.
  const settled = Boolean(target ?? price);
  const region = target?.region ?? price?.region ?? null;
  const whole = draft.component.trim() === "";
  const unitIsFixed = target ? target.unit !== null : Boolean(price?.component);
  const pickTime = whole || (target !== undefined && !unitIsFixed);
  const name = target?.name ?? ownPriceCharge(price?.component ?? null);

  const submit = () => {
    setTried(true);
    if (Object.keys(errors).length) {
      requestAnimationFrame(() => {
        form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
      });
      return;
    }
    save.mutate(
      { id: price?.id ?? null, price: toOwnPrice(draft) },
      {
        onSuccess: () => {
          toast({ title: price ? "The price is changed" : "The price is saved", tone: "ok" });
          onSaved?.();
          onClose();
        },
      },
    );
  };

  return (
    <DialogContent
      title={price ? "Change your price" : "Enter a price"}
      description={
        settled
          ? `${name}, for every ${draft.type} of this project.`
          : "For every resource of one type in this project."
      }
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" form={formId} variant="primary" pending={save.isPending}>
            Save price
          </Button>
        </>
      }
    >
      <form
        ref={form}
        id={formId}
        noValidate
        aria-label="Own price"
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          // The dialog sits in a portal, but React still passes the event to a form around it.
          e.stopPropagation();
          submit();
        }}
      >
        {settled ? null : (
          <>
            <Field
              label="Resource type"
              hint="As the code names it, for example aws_db_instance."
              error={show("type")}
            >
              {({ id, describedBy, invalid }) => (
                <Input
                  id={id}
                  className="font-mono"
                  autoComplete="off"
                  spellCheck={false}
                  aria-describedby={describedBy}
                  aria-invalid={invalid}
                  value={draft.type}
                  onChange={(e) => {
                    set({ type: e.target.value });
                  }}
                />
              )}
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field
                label="Charge"
                hint="The id of the cost line. Leave blank to price the whole resource."
              >
                {({ id, describedBy }) => (
                  <Input
                    id={id}
                    className="font-mono"
                    placeholder="Whole resource"
                    autoComplete="off"
                    spellCheck={false}
                    maxLength={200}
                    aria-describedby={describedBy}
                    value={draft.component}
                    onChange={(e) => {
                      const component = e.target.value;
                      const time = TIME_UNITS.some((u) => u === draft.unit);
                      set({ component, ...(component.trim() || time ? {} : { unit: "month" }) });
                    }}
                  />
                )}
              </Field>
              <Field label="Region" hint="Leave blank for every region." error={show("region")}>
                {({ id, describedBy, invalid }) => (
                  <Input
                    id={id}
                    className="font-mono"
                    placeholder="Every region"
                    autoComplete="off"
                    spellCheck={false}
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                    value={draft.region}
                    onChange={(e) => {
                      set({ region: e.target.value });
                    }}
                  />
                )}
              </Field>
            </div>
          </>
        )}
        <div className="grid grid-cols-[1fr_104px] items-start gap-4">
          <Field label="Amount" error={show("amount")}>
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                inputMode="decimal"
                autoComplete="off"
                autoFocus={settled}
                aria-describedby={describedBy}
                aria-invalid={invalid}
                value={draft.amount}
                onChange={(e) => {
                  set({ amount: e.target.value });
                }}
              />
            )}
          </Field>
          <Field label="Currency" error={show("currency")}>
            {({ id, describedBy, invalid }) => (
              <>
                <Input
                  id={id}
                  className="font-mono"
                  maxLength={3}
                  autoComplete="off"
                  spellCheck={false}
                  list={`${id}-codes`}
                  aria-describedby={describedBy}
                  aria-invalid={invalid}
                  value={draft.currency}
                  onChange={(e) => {
                    set({ currency: e.target.value.toUpperCase() });
                  }}
                />
                <datalist id={`${id}-codes`}>
                  {CURRENCY_SUGGESTIONS.map((c) => (
                    <option key={c} value={c} />
                  ))}
                </datalist>
              </>
            )}
          </Field>
        </div>
        {/^(?!USD)[A-Z]{3}$/.test(draft.currency) ? (
          <Field
            label={`${draft.currency} per US dollar`}
            hint="Estimates are in US dollars. This rate stays as you enter it."
            error={show("usdRate")}
          >
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                inputMode="decimal"
                autoComplete="off"
                aria-describedby={describedBy}
                aria-invalid={invalid}
                value={draft.usdRate}
                onChange={(e) => {
                  set({ usdRate: e.target.value });
                }}
              />
            )}
          </Field>
        ) : null}
        <div className="grid items-start gap-4 sm:grid-cols-2">
          <Field
            label="Unit"
            hint={unitIsFixed ? "The line is counted in this unit." : undefined}
            error={show("unit")}
          >
            {({ id, describedBy, invalid }) =>
              pickTime ? (
                <Select
                  id={id}
                  aria-describedby={describedBy}
                  aria-invalid={invalid}
                  value={draft.unit}
                  onChange={(e) => {
                    set({ unit: e.target.value });
                  }}
                >
                  {TIME_UNITS.map((u) => (
                    <option key={u} value={u}>
                      {u}
                    </option>
                  ))}
                </Select>
              ) : (
                <Input
                  id={id}
                  readOnly={unitIsFixed}
                  autoComplete="off"
                  maxLength={60}
                  aria-describedby={describedBy}
                  aria-invalid={invalid}
                  value={draft.unit}
                  onChange={(e) => {
                    set({ unit: e.target.value });
                  }}
                />
              )
            }
          </Field>
          <Field
            label="For how many units"
            hint="For example 1000 when it is a price for a thousand."
            error={show("per")}
          >
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                inputMode="decimal"
                autoComplete="off"
                aria-describedby={describedBy}
                aria-invalid={invalid}
                value={draft.per}
                onChange={(e) => {
                  set({ per: e.target.value });
                }}
              />
            )}
          </Field>
        </div>
        <Field
          label="Where the price comes from"
          hint="A page, a quote or a bill, so that others can check it."
          error={show("note")}
        >
          {({ id, describedBy, invalid }) => (
            <Textarea
              id={id}
              rows={2}
              maxLength={MAX_NOTE}
              aria-required
              aria-describedby={describedBy}
              aria-invalid={invalid}
              value={draft.note}
              onChange={(e) => {
                set({ note: e.target.value });
              }}
            />
          )}
        </Field>
        {settled && region ? (
          <Switch
            label={`Only in this region, ${region}`}
            checked={draft.region !== ""}
            onChange={(only) => {
              set({ region: only ? region : "" });
            }}
          />
        ) : null}
        {!target || target.pulled ? (
          <div>
            <Switch
              label="Use instead of the pulled price"
              checked={draft.replaces}
              onChange={(replaces) => {
                set({ replaces });
              }}
            />
            <p className="hint mt-1">
              When this is off, your price counts only where the price lists have none.
            </p>
          </div>
        ) : null}
        <ErrorNote error={save.error} />
      </form>
    </DialogContent>
  );
}
