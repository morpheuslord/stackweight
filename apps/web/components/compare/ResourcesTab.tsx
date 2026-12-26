import Link from "next/link";
import { Fragment, useMemo } from "react";
import { Delta, Mark, type MarkKind } from "@/components/history/parts";
import type { AttributeChange, Change, JSONValue, ResourceChange, Step } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { dollars, plural } from "@/lib/history/format";

const RANK: Record<MarkKind, number> = {
  add: 0,
  change: 1,
  remove: 2,
  follow: 3,
  priced: 4,
  load: 5,
  price: 6,
  same: 7,
};

const EDITED = new Set(["add", "remove"]);

/** The one mark a resource gets: its own edit first, else what moved it. */
export function kindOf(r: Pick<ResourceChange, "status">, steps: Step[]): MarkKind {
  if (r.status === "added") return "add";
  if (r.status === "removed") return "remove";
  if (steps.some((s) => s.kind === "change")) return "change";
  return (
    steps[0]?.kind ??
    (r.status === "changed" ? "change" : r.status === "follows" ? "follow" : "same")
  );
}

/** A setting's value as somebody would write it; null when there is none. */
export function valueText(v: JSONValue): string {
  if (v === null) return "not set";
  return typeof v === "string" ? v : JSON.stringify(v);
}

export function resourceDelta(
  r: Pick<ResourceChange, "status" | "before_usd" | "after_usd">,
): number | null {
  if (r.status === "added") return r.after_usd;
  if (r.status === "removed") return r.before_usd === null ? null : -r.before_usd;
  if (r.before_usd === null || r.after_usd === null) return null;
  return r.after_usd - r.before_usd;
}

/** Every resource of both sides with its two prices; the unchanged ones folded away. */
export function ResourcesTab({ base, change }: { base: string; change: Change }) {
  const { moved, still } = useMemo(() => {
    const steps = new Map(change.steps.map((s) => [s.id, s]));
    const rows = change.resources.map((r) => {
      const own = r.steps.flatMap((id) => steps.get(id) ?? []);
      return { r, own, kind: kindOf(r, own) };
    });
    return {
      moved: rows
        .filter((x) => x.kind !== "same")
        .sort(
          (a, b) =>
            RANK[a.kind] - RANK[b.kind] ||
            Math.abs(resourceDelta(b.r) ?? 0) - Math.abs(resourceDelta(a.r) ?? 0),
        ),
      still: rows.filter((x) => x.kind === "same"),
    };
  }, [change]);
  return (
    <section className="sheet" aria-label="Resources before and after" data-settle>
      <div className="hx-res head" aria-hidden>
        <span />
        <span>Resource</span>
        <span className="num was">Was</span>
        <span className="num">Now</span>
        <span className="num diff">Change</span>
      </div>
      {moved.map((x) => (
        <Row key={x.r.address} base={base} {...x} />
      ))}
      {moved.length ? null : (
        <p className="px-5 py-6 text-control text-ink-2">
          Every resource is the same on both sides.
        </p>
      )}
      {still.length ? (
        <details className="hx-more">
          <summary>
            {plural(still.length, "priced line did not change", "priced lines did not change")}
          </summary>
          {still.map((x) => (
            <Row key={x.r.address} base={base} {...x} />
          ))}
        </details>
      ) : null}
    </section>
  );
}

function Row({
  base,
  r,
  own,
  kind,
}: {
  base: string;
  r: ResourceChange;
  own: Step[];
  kind: MarkKind;
}) {
  const priced = own.filter((s) => s.attributes.length === 0);
  const edited = own.filter((s) => s.attributes.length > 0);
  // Settings the server lists without a step of their own.
  const known = new Set(edited.flatMap((s) => s.attributes.map((a) => a.name)));
  const loose = r.attributes.filter((a) => !known.has(a.name));
  const single = own.length === 1 ? own[0] : undefined;
  // It had no price on one side: the step says what it costs now, and that isn't a rise.
  const first = resourceDelta(r) === null ? own.find((s) => s.kind === "priced") : undefined;
  return (
    <div className={cn("hx-res", kind === "remove" && "gone")}>
      <Mark kind={kind} />
      <span className="min-w-0">
        <Link className="t" href={`${base}/resource?address=${encodeURIComponent(r.address)}`}>
          {r.label}
        </Link>
        <span className="addr">
          {r.before_address && r.before_address !== r.address ? <s>{r.before_address}</s> : null}{" "}
          {r.address}
        </span>
      </span>
      <span className="num was text-ink-3">
        <span className="sr-only">Was </span>
        {r.status === "added" ? "none" : dollars(r.before_usd)}
      </span>
      <span className="num now">
        <span className="sr-only">Now </span>
        <b className="font-semibold">{r.status === "removed" ? "gone" : dollars(r.after_usd)}</b>
      </span>
      <span className="num diff">
        {first === undefined ? (
          <Delta value={resourceDelta(r)} />
        ) : (
          <Delta value={first.usd} className="open" />
        )}
      </span>
      {own.length || loose.length ? (
        <div className="hx-edits">
          {edited.map((s) =>
            s.attributes.map((a, i) => (
              <Edit
                key={`${s.id}-${a.name}`}
                a={a}
                usd={i === 0 && s !== single ? s.usd : undefined}
              />
            )),
          )}
          {loose.map((a) => (
            <Edit key={a.name} a={a} usd={undefined} />
          ))}
          {priced.map((s) =>
            s === single && EDITED.has(s.kind) ? (
              // "nat-b removed" under nat-b would only say it twice.
              <span key={s.id} className="wide text-ink-3">
                {s.why}
              </span>
            ) : (
              <Fragment key={s.id}>
                <span className="name">{s.title}</span>
                <span className="text-ink-3">{s.why}</span>
                {s === single ? <span /> : <Delta value={s.usd} />}
              </Fragment>
            ),
          )}
        </div>
      ) : null}
    </div>
  );
}

function Edit({ a, usd }: { a: AttributeChange; usd: number | null | undefined }) {
  return (
    <>
      <span className="name">
        <code>{a.name}</code>
      </span>
      <span>
        <code>
          <s>{valueText(a.before)}</s> {valueText(a.after)}
        </code>
        {a.file ? (
          <span className="ml-2 text-ink-3">
            {a.file}
            {a.line ? `:${String(a.line)}` : ""}
          </span>
        ) : null}
      </span>
      {usd === undefined ? <span /> : <Delta value={usd} />}
    </>
  );
}
