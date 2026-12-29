"use client";

import type { ReactNode } from "react";
import { Badge, type Tone } from "@/components/ui/Badge";
import { Field, Input } from "@/components/ui/Field";
import type { Estimate, UnknownItem } from "@/lib/api/types";
import { count, dataSize, money } from "@/lib/format";
import {
  blocksPrice,
  figureName,
  figureUnit,
  shortAddress,
  type FigureRow,
  type FigureUse,
  type GapRow,
  type Review,
} from "@/lib/review";
import { FillField } from "./FillField";
import { figureField, parseFigure } from "./fills";

interface SectionsProps {
  review: Review;
  estimate: Estimate | undefined;
  values: Record<string, string>;
  onChange: (field: string, value: string) => void;
  /** Whether what is typed can be used. */
  canFill: boolean;
  /** The level of the headings: 2 on a page, 3 in a drawer. */
  level?: 2 | 3;
}

function Section({
  id,
  title,
  aside,
  n,
  tone = "soft",
  level,
  children,
}: {
  id: string;
  title: string;
  aside: string;
  n: number;
  tone?: Tone;
  level: 2 | 3;
  children: ReactNode;
}) {
  const Heading = level === 2 ? "h2" : "h3";
  return (
    <section aria-labelledby={`cov-${id}`} data-settle>
      <div className="mb-2.5 flex flex-wrap items-center gap-x-2">
        <Heading id={`cov-${id}`} className="text-[14.5px] font-semibold">
          {title}
        </Heading>
        <Badge tone={tone}>{n}</Badge>
        <span className="flex-1" />
        <span className="text-caption text-ink-3">{aside}</span>
      </div>
      <ul className="sheet divide-y divide-line overflow-hidden">{children}</ul>
    </section>
  );
}

/** A resource by its short name, with the whole address on hover and for screen readers. */
function Name({ address }: { address: string }) {
  const short = shortAddress(address);
  return (
    <span title={address}>
      <span aria-hidden={short !== address || undefined}>{short}</span>
      {short !== address ? <span className="sr-only">{address}</span> : null}
    </span>
  );
}

const shown = (key: string, n: number) => (figureUnit(key).unit === "GB" ? dataSize(n) : count(n));

/** "300 (90 to 900)": a worked-out figure with its range. */
function rangeText(key: string, u: Pick<FigureUse, "value" | "low" | "high">): string {
  if (u.value === null) return "no figure";
  const value = shown(key, u.value);
  if (u.low === null || u.high === null || u.low === u.high) return value;
  return `${value} (${shown(key, u.low)} to ${shown(key, u.high)})`;
}

const typed = (key: string, n: number) => String(Number((n / figureUnit(key).per).toPrecision(6)));

function FigureInput({
  name,
  figureKey,
  field,
  worked,
  value,
  onChange,
}: {
  name: ReactNode;
  figureKey: string;
  field: string;
  worked: number | null;
  value: string;
  onChange: SectionsProps["onChange"];
}) {
  const invalid = value.trim() !== "" && parseFigure(figureKey, value) === undefined;
  const { unit } = figureUnit(figureKey);
  return (
    <Field
      label={
        <>
          {name}
          {unit ? ` (${unit})` : ""}
        </>
      }
      error={invalid ? "Enter a number, 0 or more." : undefined}
    >
      {({ id, describedBy, invalid: bad }) => (
        <Input
          id={id}
          aria-describedby={describedBy}
          aria-invalid={bad}
          inputMode="decimal"
          placeholder={worked === null ? undefined : typed(figureKey, worked)}
          value={value}
          onChange={(e) => {
            onChange(field, e.target.value);
          }}
        />
      )}
    </Field>
  );
}

function Figure({
  row,
  values,
  onChange,
  canFill,
}: { row: FigureRow } & Pick<SectionsProps, "values" | "onChange" | "canFill">) {
  const one = row.uses.length === 1 ? row.uses[0] : undefined;
  const missing = row.uses.filter((u) => u.value === null).length;
  const first = row.uses[0]?.value ?? null;
  const same = row.uses.every((u) => u.value === first) ? first : null;
  const own = row.uses.filter(
    (u) => (values[figureField(row.key, u.address)] ?? "").trim() !== "",
  ).length;
  return (
    <li className="px-[18px] py-4">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
        <div className="min-w-[260px] flex-1">
          <p className="flex flex-wrap items-center gap-2 text-control font-medium">
            {figureName(row.key)}
            {missing > 0 ? (
              <Badge tone="mid">
                {missing === row.uses.length
                  ? "No price yet"
                  : `${String(missing)} without a price`}
              </Badge>
            ) : null}
          </p>
          <p className="mt-0.5 text-caption text-ink-2">
            {one ? <Name address={one.address} /> : `${String(row.uses.length)} resources`}
            {row.monthly !== null ? (
              <>
                {" · "}
                <span className="fig font-medium text-ink">{money(row.monthly)}</span> a month
                {row.low !== null && row.high !== null && row.low !== row.high ? (
                  <span className="fig">
                    {" "}
                    ({money(row.low)} to {money(row.high)})
                  </span>
                ) : null}
              </>
            ) : null}
          </p>
          {same !== null && row.uses[0] ? (
            <p className="mt-0.5 text-caption text-ink-2">
              Worked out: <span className="fig">{rangeText(row.key, row.uses[0])}</span>
              {one ? null : " each"}
            </p>
          ) : null}
          {row.reason ? (
            <p className="mt-0.5 max-w-[72ch] text-caption text-ink-3">
              {row.reason}.{" "}
              {row.reference ? (
                <a href={row.reference} target="_blank" rel="noreferrer" className="underline">
                  What is counted
                </a>
              ) : null}
            </p>
          ) : null}
        </div>
        {canFill ? (
          <div className="w-[240px] max-w-full">
            <FigureInput
              name={
                <>
                  {one ? "Your figure" : "Your figure for each of them"}
                  <span className="sr-only">: {figureName(row.key)}</span>
                </>
              }
              figureKey={row.key}
              field={figureField(row.key)}
              worked={same}
              value={values[figureField(row.key)] ?? ""}
              onChange={onChange}
            />
          </div>
        ) : null}
      </div>
      {one ? null : (
        <details className="mt-3">
          <summary className="cursor-pointer text-caption text-ink-2">
            One by one{own > 0 ? `, ${String(own)} with a figure of their own` : ""}
          </summary>
          <ul className="mt-2 grid gap-x-6 gap-y-3 sm:grid-cols-2">
            {row.uses.map((u) => (
              <li key={u.address} className="min-w-0 text-caption">
                {canFill ? (
                  <FigureInput
                    name={<Name address={u.address} />}
                    figureKey={row.key}
                    field={figureField(row.key, u.address)}
                    worked={u.value}
                    value={values[figureField(row.key, u.address)] ?? ""}
                    onChange={onChange}
                  />
                ) : (
                  <Name address={u.address} />
                )}
                <span className="fig text-ink-3">
                  {rangeText(row.key, u)}
                  {u.monthly !== null ? `, ${money(u.monthly)} a month` : ""}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}

const READ_BY = { price: "Used in a price", capacity: "Sets a limit" } as const;

function OpenValue({
  item,
  blocks,
  value,
  onChange,
  canFill,
}: {
  item: UnknownItem;
  blocks: boolean;
  value: string;
  onChange: SectionsProps["onChange"];
  canFill: boolean;
}) {
  const [only] = item.readers.length === 1 ? item.readers : [];
  return (
    <li className="flex flex-wrap items-start gap-x-6 gap-y-3 px-[18px] py-4">
      <div className="min-w-[260px] flex-1">
        <p className="flex flex-wrap items-center gap-2 font-mono text-[13px] font-medium [overflow-wrap:anywhere]">
          {item.variable ?? (item.attribute ?? "").replaceAll("_", " ")}
          {blocks ? (
            <Badge tone="mid">Blocks a price</Badge>
          ) : item.read_by ? (
            <Badge>{READ_BY[item.read_by]}</Badge>
          ) : null}
        </p>
        <p className="mt-0.5 text-caption text-ink-2">
          {only ? (
            <Name address={only} />
          ) : item.readers.length > 1 ? (
            <span title={item.readers.join("\n")}>{item.readers.length} resources</span>
          ) : (
            "The whole stack"
          )}
        </p>
        {item.variable ? null : (
          <p className="mt-0.5 max-w-[72ch] text-caption break-words text-ink-3">{item.detail}</p>
        )}
      </div>
      {item.fill && canFill ? (
        <div className="w-[240px] max-w-full">
          <FillField
            item={{ ...item, fill: { ...item.fill, label: `Value of ${item.fill.label}` } }}
            value={value}
            onChange={(v) => {
              onChange(item.id, v);
            }}
          />
        </div>
      ) : null}
    </li>
  );
}

function Gap({ row }: { row: GapRow }) {
  return (
    <li className="px-[18px] py-3">
      <p className="text-control font-medium [overflow-wrap:anywhere]">
        {row.count > 1 ? `${String(row.count)} × ${row.what}` : row.what}
      </p>
      <p className="mt-0.5 max-w-[80ch] text-caption text-ink-2">{row.reason}</p>
      {row.where.length > 0 ? (
        <p className="mt-0.5 font-mono text-[11.5px] break-all text-ink-3">
          {row.where.slice(0, 5).join(", ")}
          {row.where.length > 5 ? ` and ${String(row.where.length - 5)} more` : ""}
        </p>
      ) : null}
    </li>
  );
}

/**
 * What is left to check in a scan, most important first: usage figures by what they add to the
 * bill, values the code leaves open, and what has no price. The values that no price and no
 * limit reads are behind one closed line.
 */
export function ReviewSections({
  review,
  estimate,
  values,
  onChange,
  canFill,
  level = 2,
}: SectionsProps) {
  const { figures, values: open, gaps, notes, others } = review;
  return (
    <>
      {figures.length > 0 ? (
        <Section
          id="figures"
          title="Usage figures"
          aside="Worked out from the stack and its load; yours win"
          n={figures.length}
          level={level}
        >
          {figures.map((row) => (
            <Figure key={row.key} row={row} values={values} onChange={onChange} canFill={canFill} />
          ))}
        </Section>
      ) : null}
      {open.length > 0 ? (
        <Section
          id="values"
          title="Values the code leaves open"
          aside="Only those a price or a limit depends on"
          n={open.length}
          level={level}
        >
          {open.map((item) => (
            <OpenValue
              key={item.id}
              item={item}
              blocks={estimate ? blocksPrice(item, estimate) : false}
              value={values[item.id] ?? ""}
              onChange={onChange}
              canFill={canFill}
            />
          ))}
        </Section>
      ) : null}
      {gaps.length > 0 ? (
        <Section
          id="gaps"
          title="Not priced"
          aside="Left out of the total"
          n={gaps.reduce((n, g) => n + g.count, 0)}
          tone="mid"
          level={level}
        >
          {gaps.map((row) => (
            <Gap key={`${row.what} ${row.reason}`} row={row} />
          ))}
        </Section>
      ) : null}
      {notes.length > 0 ? (
        <details className="sheet px-[18px] py-3" data-settle>
          <summary className="cursor-pointer text-control font-medium">
            Notes from reading the code ({notes.length})
          </summary>
          <ul className="mt-2 flex flex-col gap-2">
            {notes.map((item) => (
              <li key={item.id} className="text-caption">
                <p className="text-ink-2">{item.detail}</p>
                {item.rescan_hint ? (
                  <p className="font-mono text-[11.5px] break-all text-ink-3">{item.rescan_hint}</p>
                ) : null}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {others.length > 0 ? (
        <details className="sheet px-[18px] py-3" data-settle>
          <summary className="cursor-pointer text-control font-medium">
            Other values the code leaves open ({others.length})
          </summary>
          <p className="mt-1 max-w-[72ch] text-caption text-ink-2">
            Names, tags, policies, secrets and settings of the application. No price and no limit
            depends on them, so there is nothing to give.
          </p>
          <ul className="mt-2 columns-1 gap-6 font-mono text-[11.5px] text-ink-3 sm:columns-2">
            {others.map((item) => (
              <li key={item.id} className="break-inside-avoid py-0.5 [overflow-wrap:anywhere]">
                {item.title}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </>
  );
}
