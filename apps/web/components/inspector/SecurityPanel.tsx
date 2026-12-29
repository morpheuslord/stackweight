import type { ReactNode } from "react";
import { Badge } from "@/components/ui/Badge";
import type { SecurityMap } from "@/lib/api/security-source";
import {
  ACTION_HEAD,
  ACTION_TONE,
  GATE,
  inCode,
  openOn,
  ORIGIN,
  problemsOf,
} from "@/lib/security-map";

const REACHED = {
  yes: "Anyone on the internet can reach it now",
  no: "The internet can't reach it.",
  unknown: "Nobody can tell whether the internet reaches it, because something was not read.",
} as const;

const GATE_STATE = { open: "lets it through", closed: "stops it", unknown: "not known" } as const;

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="pt-4">
      <h3 className="mb-1.5 text-caption font-medium text-ink-3">{title}</h3>
      {children}
    </section>
  );
}

/** One resource in the running cloud: what to do, whether it is open, and what decides that. */
export function SecurityPanel({ map, address }: { map: SecurityMap; address: string }) {
  const row = map.resources.find((r) => r.address === address);
  if (!row)
    return (
      <p className="pt-4 text-caption text-ink-3">
        cloudg does not look at resources of this kind, or the reading is older than this resource.
      </p>
    );
  const problems = problemsOf(map, address);
  const findings = map.findings.filter((f) => f.address === address);
  return (
    <div className="text-caption text-ink-2" data-testid="security-panel">
      {problems.length ? (
        <Block title="What to do">
          <ul className="flex flex-col gap-3">
            {problems.map((p) => (
              <li key={p.key}>
                <Badge tone={ACTION_TONE[p.action]}>{ACTION_HEAD[p.action].toLowerCase()}</Badge>
                <p className="mt-1 text-body text-ink">{p.title}</p>
                {p.origin ? <p>{ORIGIN[p.origin]}</p> : null}
                {p.why.map((w) => (
                  <p key={w}>{w}</p>
                ))}
                {p.fix ? (
                  <p className="mt-1 text-ink">
                    <span className="font-medium">Fix: </span>
                    {p.fix} {p.keeps}
                  </p>
                ) : null}
                {p.breaks.length ? <p className="mt-1 text-warn">{p.breaks.join(" ")}</p> : null}
              </li>
            ))}
          </ul>
        </Block>
      ) : null}
      <Block title="In the running cloud">
        {row.state === "running" ? (
          <>
            <p className="text-body text-ink">
              {REACHED[row.internet]}
              {row.internet === "yes" ? `${row.ports ? `, on ${openOn(row.ports)}` : ""}.` : null}
            </p>
            {row.internet === "yes" ? <p>In the code: {inCode(row, map)}.</p> : null}
            {row.because && row.internet !== "yes" ? <p>{row.because}</p> : null}
            {row.disputed ? <p>{row.disputed}</p> : null}
          </>
        ) : (
          <p className="text-body text-ink">
            {row.state === "missing" ? "It is in the code and does not run." : row.why}
          </p>
        )}
      </Block>
      {row.gates.length ? (
        <Block title="What is in the way of the internet">
          <ul>
            {row.gates.map((g, i) => (
              <li
                key={i}
                className="flex items-baseline gap-3 border-t border-line py-1.5 first:border-t-0"
              >
                <span className="w-24 shrink-0 text-ink">{GATE[g.name] ?? g.name}</span>
                <span className="min-w-0 flex-1">{g.note}</span>
                <span className={g.state === "closed" ? "text-ink" : "text-ink-3"}>
                  {GATE_STATE[g.state]}
                </span>
              </li>
            ))}
          </ul>
        </Block>
      ) : null}
      {findings.length ? (
        <Block title="Findings of the scanners">
          <ul className="flex flex-col gap-1.5">
            {findings.map((f, i) => (
              <li key={i}>
                <span className="text-ink">{f.title}</span> ({f.tool}, {f.severity})
                {f.verdict === "refuted" ? `. Not so: ${f.why ?? "it does not hold"}.` : ""}
              </li>
            ))}
          </ul>
        </Block>
      ) : null}
    </div>
  );
}
