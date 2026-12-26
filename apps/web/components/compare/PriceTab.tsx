import Link from "next/link";
import { useRef, useState } from "react";
import { gsap } from "gsap";
import { Delta, Facts, Mark, Verdict } from "@/components/history/parts";
import type { Change, Step } from "@/lib/api/types";
import { bridgeOf, highlights, outside, type BridgeRow } from "@/lib/history/bridge";
import { dollars, listed, plural, users } from "@/lib/history/format";
import { limitWords } from "@/lib/history/load";
import type { Side } from "@/lib/history/sides";
import { providerLabel } from "@/lib/providers";
import { EASE, useGsap } from "@/lib/motion";

/** Both totals, the difference between them and what weighs most in it. */
export function PriceHead({ change, from, to }: { change: Change; from: Side; to: Side }) {
  const { before, after } = change;
  const scene = change.scenes[0];
  const first = scene?.after.first;
  const pc = (n: number) => `${String(Math.round(n * 100))}%`;
  const partly = after.partly_priced ?? [];
  const nameless = [
    ...after.unpriced.filter((x) => !partly.includes(x)),
    ...(after.left_out ?? []),
  ];
  return (
    <section className="sheet" data-settle>
      <Verdict
        before={{ label: from.title, value: dollars(before.total_usd) }}
        after={{ label: to.title, value: dollars(after.total_usd) }}
        between={<Delta value={change.delta_usd} />}
      />
      <p className="hx-say">
        <Say change={change} />
      </p>
      <Facts
        items={[
          { k: "Edits in the code", v: String(highlights(change).edits) },
          { k: "Breaks first", v: first ? limitWords(first) : "not known" },
          {
            k: "Coverage",
            v:
              pc(before.coverage) === pc(after.coverage)
                ? pc(after.coverage)
                : `${pc(before.coverage)} to ${pc(after.coverage)}`,
          },
          {
            k: "Still not priced",
            v: (
              <>
                {nameless.length ? (
                  <span className="text-warn">{listed(nameless, 2)}</span>
                ) : (
                  "nothing"
                )}
                {partly.length ? (
                  <span
                    className="mt-0.5 block text-caption font-normal text-ink-3"
                    title={partly.join(", ")}
                  >
                    and a part of {listed(partly, 2)}
                  </span>
                ) : null}
              </>
            ),
          },
        ]}
      />
    </section>
  );
}

/** The difference in a sentence or two. */
export function Say({ change }: { change: Change }) {
  const unknown = change.not_known ?? [];
  if (!change.steps.length && !unknown.length) return <>Nothing differs between these two scans.</>;
  const h = highlights(change);
  const scene = change.scenes[0];
  const a = scene?.before.holds_users ?? null;
  const b = scene?.after.holds_users ?? null;
  return (
    <>
      {h.rise ? (
        <>
          The largest rise is <b>{h.rise.label}</b> (<Delta value={h.rise.usd} />
          ).{" "}
        </>
      ) : null}
      {h.saving ? (
        <>
          The largest saving is <b>{h.saving.label}</b> (<Delta value={h.saving.usd} />
          ).{" "}
        </>
      ) : null}
      {unknown.length ? <NotKnown names={unknown} change={change} /> : null}
      {!h.rise && !h.saving && !h.first && !unknown.length ? (
        <>
          No edit moved the price by itself.{" "}
          {outside(change).map((x) => (
            <span key={x.what}>
              {x.what} changed it by <Delta value={x.usd} />.{" "}
            </span>
          ))}
        </>
      ) : null}
      {h.first && Math.abs(h.first.usd) >= 0.5 ? (
        <>
          {dollars(Math.abs(h.first.usd))} of the difference is not new spending:{" "}
          {listed(h.first.labels, 2)} had no price before.{" "}
        </>
      ) : null}
      {a !== null && b !== null && users(a) !== users(b) ? (
        <>
          The stack now holds up to <b>{users(b)}</b> users, {b > a ? "up" : "down"} from {users(a)}
          .
        </>
      ) : null}
    </>
  );
}

/** What the difference leaves out, and which price list would fill it in. */
function NotKnown({ names, change }: { names: string[]; change: Change }) {
  const services = (change.missing_prices ?? []).map((m) =>
    m.service ? `${m.service} (${providerLabel(m.provider)})` : providerLabel(m.provider),
  );
  return (
    <>
      <span className="text-warn">
        {change.delta_usd === 0 ? "The cost of this change is not known: " : "Not counted: "}
        {listed(names, 3)} {names.length === 1 ? "has" : "have"} no known price.
      </span>{" "}
      {services.length ? (
        <>
          No price list here holds {listed(services, 3)}; a server administrator can fetch{" "}
          {services.length === 1 ? "it" : "them"} under Prices.{" "}
        </>
      ) : null}
    </>
  );
}

/** The way from one total to the other, one priced step after the other. */
export function PriceTab({
  base,
  change,
  from,
  to,
  same,
}: {
  base: string;
  change: Change;
  from: Side;
  to: Side;
  same: boolean;
}) {
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const { groups, low, high } = bridgeOf(change, open);
  const at = (v: number) => ((v - low) / (high - low)) * 100;
  const titles = new Map(change.steps.map((s) => [s.id, s.title]));
  const box = useRef<HTMLElement>(null);
  useGsap(box, () => {
    if (change.steps.length === 0) return; // two versions that are the same have no bars
    gsap.from("[data-bar]", {
      scaleX: 0,
      duration: 0.45,
      ease: EASE,
      stagger: 0.025,
      clearProps: "transform",
    });
  }, [change]);
  return (
    <section ref={box} className="sheet" aria-label="How the price moved" data-settle>
      <End title={from.title} usd={change.before.total_usd} left={at(change.before.total_usd)} />
      {groups.map((g) => (
        <div key={g.title}>
          <div className="hx-group">
            <div>
              <h3>{g.title}</h3>
              <p>{g.note}</p>
            </div>
            <Delta value={g.usd} className={g.rows[0]?.step?.kind === "priced" ? "open" : ""} />
          </div>
          {g.rows.map((r) =>
            r.step ? (
              <Row
                key={r.step.id}
                row={r}
                step={r.step}
                at={at}
                href={
                  r.step.address
                    ? `${base}/resource?address=${encodeURIComponent(r.step.address)}`
                    : null
                }
                cause={r.step.caused_by ? (titles.get(r.step.caused_by) ?? null) : null}
              />
            ) : (
              <button
                key="rest"
                type="button"
                className="hx-step hover:bg-surface-2"
                onClick={() => {
                  setOpen(new Set([...open, g.title]));
                }}
              >
                <span />
                <span>
                  <span className="t">{plural(r.rest.length, "smaller change")}</span>
                  <span className="w underline underline-offset-2">Show all</span>
                </span>
                <Span row={r} at={at} first={false} />
                <Delta value={r.usd} className="amount" />
              </button>
            ),
          )}
        </div>
      ))}
      <End title={to.title} usd={change.after.total_usd} left={at(change.after.total_usd)} />
      <p className="hx-foot">
        {`The scale runs from ${dollars(Math.max(0, low))} to ${dollars(high)}${low > 0 ? ", not from zero, so small changes can be seen" : ""}. Each row prices the whole stack again with that one change, so the rows always add up to the difference.${same ? " Both scans use today's prices and load." : ""}`}
      </p>
    </section>
  );
}

function End({ title, usd, left }: { title: string; usd: number; left: number }) {
  return (
    <div className="hx-step end">
      <span />
      <span className="t">{title}</span>
      <span className="hx-span" aria-hidden>
        <i style={{ left: `${String(left)}%` }} />
      </span>
      <span className="amount hx-num">{dollars(usd)}</span>
    </div>
  );
}

function Span({ row, at, first }: { row: BridgeRow; at: (v: number) => number; first: boolean }) {
  const lo = Math.min(row.from, row.to);
  const hi = Math.max(row.from, row.to);
  return (
    <span className="hx-span" aria-hidden>
      <span className="join" style={{ left: `${String(at(row.from))}%` }} />
      <i
        data-bar
        className={first ? "first" : row.to >= row.from ? "up" : "down"}
        style={{
          left: `${String(at(lo))}%`,
          width: `${String(at(hi) - at(lo))}%`,
          transformOrigin: row.to >= row.from ? "left" : "right",
        }}
      />
    </span>
  );
}

function Row({
  row,
  step,
  at,
  href,
  cause,
}: {
  row: BridgeRow;
  step: Step;
  at: (v: number) => number;
  href: string | null;
  cause: string | null;
}) {
  const inside = (
    <>
      <Mark kind={step.kind} />
      <span>
        <span className="t">{step.title}</span>
        <span className="w">
          {[step.why, cause ? `Caused by: ${cause}` : ""]
            .map((x) => x.replace(/\.$/, ""))
            .filter(Boolean)
            .join(". ")}
        </span>
      </span>
      {step.usd ? <Span row={row} at={at} first={step.kind === "priced"} /> : <span />}
      <Delta value={step.usd} className={step.kind === "priced" ? "amount open" : "amount"} />
    </>
  );
  return href ? (
    <Link className="hx-step" href={href}>
      {inside}
    </Link>
  ) : (
    <div className="hx-step">{inside}</div>
  );
}
