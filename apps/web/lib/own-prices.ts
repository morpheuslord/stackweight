/** What the forms and lists of own prices share: their text, their checks and what is sent. */
import type { OwnPrice, OwnPriceIn, OwnPriceUsed } from "./api/types";

/** The units a price can have when there is no quantity to multiply it with. */
export const TIME_UNITS = ["hour", "month"] as const;

/** Currencies offered as suggestions; any three-letter code works. */
export const CURRENCY_SUGGESTIONS = ["USD", "EUR", "GBP", "INR", "JPY", "AUD", "CAD", "CHF"];

/** The server keeps a note of at most this many characters. */
export const MAX_NOTE = 500;

/** The form's text. */
export interface OwnPriceDraft {
  type: string;
  component: string;
  region: string;
  amount: string;
  currency: string;
  usdRate: string;
  unit: string;
  per: string;
  note: string;
  replaces: boolean;
}

export type OwnPriceErrors = Partial<Record<keyof OwnPriceDraft, string>>;

const DECIMAL = /^(\d{1,12}(\.\d{0,12})?|\.\d{1,12})$/;
const TYPE = /^[A-Za-z][\w.:/-]{0,199}$/;
const REGION = /^[a-z][a-z0-9-]{1,39}$/;

/** A number as the server takes it, without a bare point: ".5" is "0.5" and "5." is "5". */
const decimal = (text: string): string => {
  const t = text.trim();
  return (t.startsWith(".") ? `0${t}` : t).replace(/\.$/, "");
};

/** What is wrong with a draft, by field, in a sentence each. Empty when it can be sent. */
export function ownPriceErrors(d: OwnPriceDraft): OwnPriceErrors {
  const errors: OwnPriceErrors = {};
  const above = (text: string) => DECIMAL.test(text.trim()) && Number(text) > 0;
  if (!TYPE.test(d.type.trim()))
    errors.type = "Enter the type as the code names it, for example aws_db_instance.";
  if (d.region.trim() && !REGION.test(d.region.trim()))
    errors.region = "Use the provider's region name in lowercase, for example ap-south-1.";
  if (!DECIMAL.test(d.amount.trim())) errors.amount = "Enter a number, for example 0.05.";
  if (!/^[A-Z]{3}$/.test(d.currency.trim()))
    errors.currency = "Use a three-letter currency code, for example EUR.";
  else if (d.currency.trim() !== "USD" && !above(d.usdRate))
    errors.usdRate = `Enter how many ${d.currency.trim()} one US dollar buys.`;
  if (!d.unit.trim()) errors.unit = "Enter the unit of the charge, for example GB.";
  else if (!d.component.trim() && !TIME_UNITS.some((u) => u === d.unit.trim()))
    errors.unit = "A whole resource is priced by the hour or by the month.";
  if (!above(d.per)) errors.per = "Enter a number above 0.";
  if (!d.note.trim()) errors.note = "Say where the price comes from.";
  else if (d.note.trim().length > MAX_NOTE)
    errors.note = `Keep it to ${String(MAX_NOTE)} characters.`;
  return errors;
}

/** What the server is sent for a draft without errors. */
export function toOwnPrice(d: OwnPriceDraft): OwnPriceIn {
  const currency = d.currency.trim();
  return {
    type: d.type.trim(),
    component: d.component.trim() || null,
    region: d.region.trim() || null,
    amount: decimal(d.amount),
    unit: d.unit.trim(),
    per: decimal(d.per),
    currency,
    usd_rate: currency === "USD" ? null : decimal(d.usdRate),
    note: d.note.trim(),
    replaces: d.replaces,
  };
}

/** A decimal string for people: grouped, without zeros at the end, with every other digit. */
function digits(text: string): string {
  const [whole = "0", fraction = ""] = text.split(".");
  const kept = fraction.replace(/0+$/, "");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return kept ? `${grouped}.${kept}` : grouped;
}

type Priced = Pick<OwnPriceUsed, "amount" | "currency" | "unit" | "per">;

/** "0.05 USD per GB", "450 INR per 1,000 requests". */
export function ownPriceText(p: Priced): string {
  const per = Number(p.per) === 1 ? "" : `${digits(p.per)} `;
  return `${digits(p.amount)} ${p.currency} per ${per}${p.unit}`;
}

/** The charge an own price is for, in words. */
export const ownPriceCharge = (component: string | null): string =>
  component ? component.replaceAll("_", " ") : "Whole resource";

/** The own price that a line of this type, charge and region gets: one for its region first. */
export function ownPriceFor<P extends OwnPriceIn>(
  prices: P[],
  type: string,
  component: string | null,
  region: string | null,
): P | undefined {
  const fits = prices.filter((p) => p.type === type && p.component === component);
  return (
    fits.find((p) => p.region !== null && p.region === region) ??
    fits.find((p) => p.region === null)
  );
}

/** The form's text for a price that is there already. */
export function draftOf(price: OwnPrice): OwnPriceDraft {
  return {
    type: price.type,
    component: price.component ?? "",
    region: price.region ?? "",
    amount: price.amount,
    currency: price.currency,
    usdRate: price.usd_rate ?? "",
    unit: price.unit,
    per: price.per,
    note: price.note,
    replaces: price.replaces,
  };
}
