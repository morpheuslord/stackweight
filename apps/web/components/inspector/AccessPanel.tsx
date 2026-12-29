import type { ReactNode } from "react";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { ReachMark } from "@/components/ui/ReachMark";
import {
  allowed,
  originText,
  portsText,
  privateWaysOf,
  reachOf,
  REACH_SENTENCE,
  wayText,
} from "@/lib/access";
import type { Evaluation, GraphView, PathCheck, RolePermission } from "@/lib/api/types";
import { refTo, type Sentence } from "@/lib/summary";
import { linked } from "@/lib/summary/access";
import { Prose } from "./StackSummary";

const ANSWER: Record<"yes" | "no" | "unknown", string> = {
  yes: "allowed",
  no: "blocked",
  unknown: "not known",
};

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="pt-4">
      <h3 className="mb-1.5 text-caption font-medium text-ink-3">{title}</h3>
      {children}
    </section>
  );
}

function PermissionRow({
  p,
  view,
  onSelect,
}: {
  p: RolePermission;
  view: GraphView;
  onSelect?: ((address: string) => void) | undefined;
}) {
  const on: Sentence = p.targets.length
    ? p.targets.flatMap((t, i) => (i ? [", ", refTo(view, t)] : [refTo(view, t)]))
    : [p.resource === "*" || !p.resource ? "every resource" : p.resource];
  return (
    <li className="border-t border-line py-2 first:border-t-0">
      {p.known ? (
        <p className="font-mono text-[11.5px] leading-relaxed break-words text-ink">
          {p.effect === "deny" ? <span className="font-semibold">not </span> : null}
          {p.actions.join(", ")}
        </p>
      ) : (
        <p className="text-ink-2">The policy&apos;s text could not be read from the code.</p>
      )}
      <p className="mt-0.5 text-ink-3">
        on <Prose text={on} onSelect={onSelect} />
      </p>
    </li>
  );
}

function StepRow({
  check,
  from,
  view,
  onSelect,
}: {
  check: PathCheck;
  from: string;
  view: GraphView;
  onSelect?: ((address: string) => void) | undefined;
}) {
  const answer = allowed(check);
  const out = check.source === from;
  return (
    <li className="flex items-baseline gap-2 border-t border-line py-1.5 first:border-t-0">
      {answer === "yes" ? (
        <span aria-hidden className="mt-1 size-2.5 shrink-0" />
      ) : (
        <BandSwatch
          band={answer === "no" ? "high" : "mid"}
          className="mt-1 size-2.5 shrink-0 self-start"
        />
      )}
      <span className="min-w-0 flex-1">
        <Prose
          text={[out ? "to " : "from ", refTo(view, out ? check.target : check.source)]}
          onSelect={onSelect}
        />
        {check.reason ? <span className="block text-ink-3">{check.reason}</span> : null}
      </span>
      <span className={answer === "no" ? "font-semibold text-band-high" : "text-ink-2"}>
        {ANSWER[answer]}
      </span>
    </li>
  );
}

/**
 * Access of one resource: who its rules let in and on which ports, what stands in front of
 * it, what its role may do, and whether the rules allow the steps the load takes through it.
 */
export function AccessPanel({
  view,
  evaluation,
  address,
  onSelect,
}: {
  view: GraphView;
  evaluation: Evaluation;
  address: string;
  onSelect?: ((address: string) => void) | undefined;
}) {
  const reach = reachOf(view.access, address);
  const ways = privateWaysOf(view.access, address);
  const permissions = (view.access?.permissions ?? []).filter((p) => p.holder === address);
  const findings = (view.access?.findings ?? []).filter((f) => f.address === address);
  const steps = evaluation.access.filter((c) => c.source === address || c.target === address);
  if (!view.access)
    return (
      <p className="pt-4 text-caption text-ink-3">
        The access map could not be read. Open the scan again to retry.
      </p>
    );
  return (
    <div className="text-caption text-ink-2" data-testid="access-panel">
      <Block title="Who can reach it">
        {reach ? (
          <>
            <p className="flex items-center gap-2 text-body text-ink">
              <ReachMark level={reach.level} />
              {REACH_SENTENCE[reach.level]}
            </p>
            {reach.origins.length ? (
              <table className="mt-2 w-full">
                <caption className="sr-only">What its rules let in</caption>
                <thead>
                  <tr className="text-left text-ink-3">
                    <th scope="col" className="py-1 font-medium">
                      Lets in
                    </th>
                    <th scope="col" className="py-1 font-medium">
                      On
                    </th>
                    <th scope="col" className="py-1 font-medium">
                      Rule
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {reach.origins.map((o, i) => (
                    <tr key={i} className="border-t border-line align-top">
                      <td className="py-1.5 pr-2 text-ink">
                        <Prose text={linked(view, originText(o))} onSelect={onSelect} />
                      </td>
                      <td className="py-1.5 pr-2 whitespace-nowrap">{portsText(o.ports)}</td>
                      <td className="py-1.5">
                        {o.via && o.via !== address ? (
                          <Prose text={[refTo(view, o.via)]} onSelect={onSelect} />
                        ) : (
                          "its own"
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
            {reach.front.length ? (
              <p className="mt-2">
                In front of it:{" "}
                <Prose
                  text={reach.front.flatMap((f, i) =>
                    i ? [", ", refTo(view, f)] : [refTo(view, f)],
                  )}
                  onSelect={onSelect}
                />
                .
              </p>
            ) : null}
          </>
        ) : (
          <p>No rule in the code says who can reach this resource.</p>
        )}
      </Block>
      {ways.length ? (
        <Block title="Ways in that are not open to the internet">
          <ul>
            {ways.map((w, i) => (
              <li key={i} className="border-t border-line py-1.5 first:border-t-0">
                <span className="text-ink">{wayText(w)}</span>, on {portsText(w.ports)}
                {w.address === address ? null : (
                  <>
                    {", as "}
                    <Prose text={[refTo(view, w.address)]} onSelect={onSelect} />
                    {" says"}
                  </>
                )}
                .{w.note ? <span className="block text-ink-3">{w.note}</span> : null}
              </li>
            ))}
          </ul>
        </Block>
      ) : null}
      {findings.length ? (
        <Block title="Worth a look">
          <ul className="flex flex-col gap-1.5">
            {findings.map((f) => (
              <li key={f.message} className="flex gap-2">
                <BandSwatch
                  band={f.severity === "warning" ? "mid" : "low"}
                  className="mt-1 size-2.5 shrink-0"
                />
                <span className="min-w-0">
                  <Prose text={linked(view, f.message)} onSelect={onSelect} />
                </span>
              </li>
            ))}
          </ul>
        </Block>
      ) : null}
      {steps.length ? (
        <Block title="Steps the load takes, checked against the rules">
          <ul>
            {steps.map((c) => (
              <StepRow
                key={`${c.source}>${c.target}`}
                check={c}
                from={address}
                view={view}
                onSelect={onSelect}
              />
            ))}
          </ul>
        </Block>
      ) : null}
      {permissions.length ? (
        <Block title="What its role may do">
          <ul>
            {permissions.map((p, i) => (
              <PermissionRow key={i} p={p} view={view} onSelect={onSelect} />
            ))}
          </ul>
        </Block>
      ) : null}
    </div>
  );
}
