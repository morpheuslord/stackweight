import Link from "next/link";
import type { ReactNode } from "react";
import { Badge } from "@/components/ui/Badge";
import { Readout } from "@/components/ui/Readout";
import type { Running, SecurityMap, SecurityProblem } from "@/lib/api/security-source";
import {
  ACTION_ABOUT,
  ACTION_HEAD,
  ACTION_TONE,
  ACTIONS,
  type Action,
  GATE,
  inCode,
  openOn,
  ORIGIN,
} from "@/lib/security-map";
import { LeaveIt, Left, type Leaving } from "./LeaveIt";

/** What a reading found, the most pressing first: problems, what is open, and what is not known. */
export function SecurityFindings({
  map,
  diagram,
  leaving,
}: {
  map: SecurityMap;
  diagram: string;
  /** Given to those who may say that a problem stays as it is. */
  leaving?: Leaving | undefined;
}) {
  const { counts } = map;
  const problems = counts.problems as Partial<Record<Action, number>>;
  const open = map.resources.filter((r) => r.internet === "yes");
  const unknown = map.resources.filter((r) => r.internet === "unknown" && r.state === "running");
  const unsure = map.resources.filter((r) => r.state === "unsure");
  const refuted = map.findings.filter((f) => f.verdict === "refuted");
  return (
    <>
      <div
        className="sheet grid grid-cols-2 gap-x-6 gap-y-4 px-[18px] py-4 sm:grid-cols-4"
        data-settle
      >
        <Readout
          label="Fix now"
          value={problems.now ?? 0}
          tone={problems.now ? "high" : "default"}
          detail={problems.now ? "open, and not wanted" : "nothing"}
        />
        <Readout label="Fix soon" value={problems.soon ?? 0} detail="open, less pressing" />
        <Readout label="Look at it" value={problems.look ?? 0} detail="not as in the code" />
        <Readout
          label="Open to the internet"
          value={counts.open}
          detail={`${String(counts.running)} of ${String(counts.in_code)} found running`}
        />
      </div>
      {ACTIONS.map((action) => {
        const rows = map.problems.filter((p) => p.action === action);
        return rows.length ? (
          <Problems key={action} action={action} rows={rows} diagram={diagram} leaving={leaving} />
        ) : null;
      })}
      {map.problems.length ? null : (
        <section className="sheet px-[18px] py-4" data-settle>
          <h2 className="text-h3 font-semibold">Nothing to do</h2>
          <p className="text-ink-2">
            The running cloud is as the code says, as far as it was read.
          </p>
        </section>
      )}
      {map.accepted.length ? (
        <Sheet
          id="accepted-heading"
          title="Left as it is"
          about="Not counted. One that changes, or whose day is over, is a problem again."
        >
          <ul>
            {map.accepted.map((row) => (
              <Left key={row.problem.key} row={row} leaving={leaving} />
            ))}
          </ul>
        </Sheet>
      ) : null}
      <Sheet
        id="open-heading"
        title="Open to the internet"
        about="What anybody can reach right now, wanted or not."
      >
        {open.length ? (
          <ul>
            {open.map((r) => (
              <Open key={r.address} row={r} map={map} diagram={diagram} />
            ))}
          </ul>
        ) : (
          <p className="px-[18px] py-3.5 text-ink-2">Nothing in this code.</p>
        )}
      </Sheet>
      {map.alerts.length ? (
        <Sheet
          id="alerts-heading"
          title="What GVA says about the logs"
          about="From its own rules. Nothing here checked them, and they are not counted."
        >
          <ul className="px-[18px] py-1.5">
            {map.alerts.map((a) => (
              <Line
                key={a.code}
                name={a.by.slice(0, 3).join(", ")}
                note={`${a.title}, ${a.severity}${a.times > 1 ? `, ${a.times} times` : ""}.`}
              />
            ))}
          </ul>
        </Sheet>
      ) : null}
      {unknown.length || unsure.length || map.gaps.length ? (
        <Sheet
          id="unknown-heading"
          title="Not known"
          about="What was not read is never shown as closed."
        >
          <ul className="px-[18px] py-1.5">
            {unknown.map((r) => (
              <Line key={r.address} name={r.address} note={r.because} />
            ))}
            {unsure.map((r) => (
              <Line key={r.address} name={r.address} note={r.why} />
            ))}
            {map.gaps.map((g) => (
              <Line key={g} note={g} />
            ))}
          </ul>
        </Sheet>
      ) : null}
      {refuted.length ? (
        <Sheet
          id="refuted-heading"
          title={`Said by ${map.tool}, but not so`}
          about="Findings that what was read does not bear out. They are not counted."
        >
          <ul className="px-[18px] py-1.5">
            {refuted.map((f, i) => (
              <Line
                key={i}
                name={f.address}
                note={`${f.title}. But ${f.why ?? "it does not hold"}.`}
              />
            ))}
          </ul>
        </Sheet>
      ) : null}
    </>
  );
}

function Sheet({
  id,
  title,
  about,
  children,
}: {
  id: string;
  title: ReactNode;
  about: string;
  children: ReactNode;
}) {
  return (
    <section className="sheet" aria-labelledby={id} data-settle>
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-[18px] py-3.5">
        <h2 id={id} className="text-h3 font-semibold">
          {title}
        </h2>
        <p className="min-w-0 flex-1 basis-60 text-caption text-ink-3">{about}</p>
      </header>
      {children}
    </section>
  );
}

function Problems({
  action,
  rows,
  diagram,
  leaving,
}: {
  action: Action;
  rows: SecurityProblem[];
  diagram: string;
  leaving: Leaving | undefined;
}) {
  return (
    <Sheet id={`${action}-heading`} title={ACTION_HEAD[action]} about={ACTION_ABOUT[action]}>
      <ul>
        {rows.map((p) => (
          <li key={p.key} className="border-b border-line px-[18px] py-3.5 last:border-b-0">
            <div className="flex items-baseline gap-3">
              <h3 className="min-w-0 flex-1 font-medium break-words">{p.title}</h3>
              <Badge tone={ACTION_TONE[action]} dashed={!p.sure}>
                {p.sure ? ACTION_HEAD[action].toLowerCase() : "not sure"}
              </Badge>
            </div>
            <ul className="mt-1.5 flex max-w-[75ch] flex-col gap-0.5 text-control text-ink-2">
              {p.origin ? <li>{ORIGIN[p.origin]}</li> : null}
              {p.why.map((w) => (
                <li key={w}>{w}</li>
              ))}
              {p.missing.length ? <li>Not read: {p.missing.join("; ")}.</li> : null}
            </ul>
            {p.fix ? (
              <p className="mt-2 max-w-[75ch] text-control">
                <span className="font-medium">Fix: </span>
                {p.fix} {p.keeps}
              </p>
            ) : null}
            {p.breaks.length ? (
              <p className="mt-1 max-w-[75ch] text-control text-warn">{p.breaks.join(" ")}</p>
            ) : null}
            {p.resources.length ? (
              <p className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-caption">
                {p.resources.map((a) => (
                  <Resource key={a} address={a} diagram={diagram} />
                ))}
              </p>
            ) : null}
            {leaving && action !== "fine" ? <LeaveIt problem={p} leaving={leaving} /> : null}
          </li>
        ))}
      </ul>
    </Sheet>
  );
}

/** A resource, as a link to it on the diagram. */
function Resource({ address, diagram }: { address: string; diagram: string }) {
  return (
    <Link
      href={`${diagram}?lens=security&node=${encodeURIComponent(address)}`}
      className="font-mono text-[11.5px] break-all"
    >
      {address}
    </Link>
  );
}

function Open({ row, map, diagram }: { row: Running; map: SecurityMap; diagram: string }) {
  const said = inCode(row, map);
  return (
    <li className="border-b border-line px-[18px] py-3 last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <span className="min-w-0 flex-1 basis-56">
          <Resource address={row.address} diagram={diagram} />
        </span>
        <span className="text-control">{openOn(row.ports)}</span>
        <Badge tone={said === "as in the code" ? "neutral" : "mid"}>{said}</Badge>
      </div>
      {row.gates.length ? (
        <details className="mt-1.5">
          <summary className="cursor-pointer text-caption text-ink-3">How it gets in</summary>
          <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-caption">
            {row.gates.map((g, i) => (
              <div key={i} className="contents">
                <dt className="text-ink-3">{GATE[g.name] ?? g.name}</dt>
                <dd>{g.note}</dd>
              </div>
            ))}
          </dl>
        </details>
      ) : null}
    </li>
  );
}

function Line({ name, note }: { name?: string | null; note?: string | null | undefined }) {
  return (
    <li className="border-t border-line py-2 text-control first:border-t-0">
      {name ? <span className="mr-3 font-mono text-[11.5px] break-all">{name}</span> : null}
      <span className="text-ink-2">{note}</span>
    </li>
  );
}
