"use client";

import { ArrowRight } from "lucide-react";
import { useState } from "react";
import type { Evaluation, GraphView, RequestPath, RequestStep } from "@/lib/api/types";
import { atPeak } from "@/components/load/Between";
import { checksBetween, worst } from "@/lib/access";
import { cn } from "@/lib/cn";
import { groupName, spanOf, stepAnswer, stepName, ticks, type Tick } from "@/lib/diagram/requests";
import { count, dataSize, duration, money, pace, percent } from "@/lib/format";
import { humanise } from "@/lib/summary/names";

type Answer = "yes" | "no" | "unknown" | null;

const ANSWER: Record<"yes" | "no" | "unknown", { text: string; tone: string }> = {
  yes: { text: "allowed", tone: "text-ink-3" },
  no: { text: "blocked", tone: "font-semibold text-band-high" },
  unknown: { text: "not known", tone: "font-medium text-warn" },
};

const usd = (n: number | null): string => (n === null ? "unknown" : money(n, { cents: n < 100 }));

function title(action: string): string {
  const s = humanise(action);
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** The resources of one hop or step as a button that opens them in the inspector. */
function Resource({
  view,
  addresses,
  onSelect,
  className,
}: {
  view: GraphView;
  addresses: string[];
  onSelect: (address: string) => void;
  className?: string;
}) {
  const first = addresses.find((a) => view.resources.some((r) => r.address === a));
  const name = groupName(view, addresses);
  if (!first) return <span className={className}>{name || "nothing in this scan"}</span>;
  return (
    <button
      type="button"
      title={addresses.join(", ")}
      onClick={() => {
        onSelect(first);
      }}
      className={cn("link min-w-0 truncate text-left", className)}
    >
      {name}
    </button>
  );
}

/** The way in: the client, each hop the request passes through, and what handles it. */
function WayIn({
  request,
  view,
  evaluation,
  onSelect,
}: {
  request: RequestPath;
  view: GraphView;
  evaluation: Evaluation;
  onSelect: (address: string) => void;
}) {
  const hops = [...request.path, request.at].filter((h) => h.length);
  return (
    <ol className="flex flex-wrap items-center gap-x-2 gap-y-2 text-caption" aria-label="Way in">
      {request.inside ? null : (
        <li className="flex items-center gap-2">
          <span className="rounded-full border border-line-strong px-2.5 py-1 font-medium text-ink">
            client
          </span>
        </li>
      )}
      {hops.map((hop, i) => {
        const before = i > 0 ? (hops[i - 1] ?? []) : [];
        const answer: Answer = before.length
          ? worst(checksBetween(evaluation.access, before, hop))
          : null;
        const handler = i === hops.length - 1;
        return (
          <li key={hop.join()} className="flex items-center gap-2">
            {i > 0 || !request.inside ? (
              <span
                className={cn(
                  "flex items-center gap-1 text-micro",
                  answer === "no" ? "text-band-high" : "text-ink-3",
                )}
              >
                {i === 0 ? dataSize(request.body_bytes) : null}
                <ArrowRight aria-hidden size={14} />
                {answer === "no" || answer === "unknown" ? ANSWER[answer].text : null}
              </span>
            ) : null}
            <span
              className={cn(
                "rounded-node border bg-surface px-2.5 py-1",
                handler ? "border-ink font-semibold" : "border-line-2",
              )}
            >
              <Resource view={view} addresses={hop} onSelect={onSelect} />
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/** The groups that the rules in the code send this request to, with the share of each. */
function Routes({
  request,
  view,
  answers,
  onSelect,
}: {
  request: RequestPath;
  view: GraphView;
  answers: { to: string; mean_ms: number | null; p95_ms: number | null }[];
  onSelect: (address: string) => void;
}) {
  const routes = request.routes ?? [];
  if (!routes.length) return null;
  const several = routes.length > 1;
  return (
    <table className="mt-4 w-full text-caption">
      <caption className="mb-1 text-left text-micro font-medium text-ink-3">
        Where the rules in the code send it
      </caption>
      <thead>
        <tr className="border-b border-line-strong text-left text-micro text-ink-3">
          <th scope="col" className="py-1.5 pr-2 font-medium">
            Handled by
          </th>
          <th scope="col" className="py-1.5 pr-2 text-right font-medium">
            Share
          </th>
          {several ? (
            <th scope="col" className="py-1.5 pr-2 text-right font-medium">
              95% within
            </th>
          ) : null}
          <th scope="col" className="py-1.5 pr-2 text-right font-medium">
            $/month
          </th>
          <th scope="col" className="py-1.5 font-medium">
            Rule
          </th>
        </tr>
      </thead>
      <tbody>
        {routes.map((way) => {
          const p95 = answers.find((a) => way.at.some((x) => a.to === x || x.startsWith(a.to)));
          const note = way.is_copy
            ? "a copy, nobody waits for it"
            : way.standby
              ? "only when another group fails"
              : null;
          return (
            <tr
              key={`${way.at.join()}|${way.missing ?? ""}|${String(way.is_copy)}`}
              className="border-b border-line align-top"
            >
              <th scope="row" className="py-1.5 pr-2 text-left font-normal">
                {way.answered ? (
                  <span>{`the balancer itself: ${way.answered}`}</span>
                ) : way.missing ? (
                  <span className="font-medium text-warn">{`nothing is registered with ${way.missing}`}</span>
                ) : (
                  <Resource
                    view={view}
                    addresses={way.at}
                    onSelect={onSelect}
                    className="block max-w-full font-medium"
                  />
                )}
                {note ? <span className="block text-ink-3">{note}</span> : null}
              </th>
              <td className="tnum py-1.5 pr-2 text-right text-ink">{percent(way.share)}</td>
              {several ? (
                <td className="tnum py-1.5 pr-2 text-right text-ink-2">
                  {p95?.p95_ms != null ? duration(p95.p95_ms) : "-"}
                </td>
              ) : null}
              <td className="tnum py-1.5 pr-2 text-right text-ink">{usd(way.monthly)}</td>
              <td className="py-1.5 text-ink-2">
                {way.rules.map((r) => (
                  <span key={`${r.source}|${r.label}`} className="block" title={r.source}>
                    {`${r.source}, ${r.label}`}
                  </span>
                ))}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function StepBar({ step, span }: { step: RequestStep; span: number }) {
  const left = (step.starts_ms / span) * 100;
  const width = Math.max(0.6, (step.time_ms / span) * 100);
  const right = left + width > 82;
  const compute = step.kind === "compute";
  return (
    <div className="relative h-5">
      <span
        aria-hidden
        className={cn(
          "absolute top-1 h-3 rounded-[2px] border",
          compute ? "border-ink bg-ink" : "wait-bar border-ink-3",
          step.share < 1 && "opacity-70",
        )}
        style={{ left: `${String(left)}%`, width: `${String(width)}%` }}
      />
      <span
        className="tnum absolute top-0 text-[11px] leading-5 whitespace-nowrap text-ink-2"
        style={
          right ? { right: `${String(100 - left + 1)}%` } : { left: `${String(left + width + 1)}%` }
        }
      >
        {duration(step.time_ms)}
      </span>
    </div>
  );
}

function StepNote({ step }: { step: RequestStep }) {
  const notes = [
    step.share < 1 ? `in ${percent(step.share)} of requests` : null,
    step.times !== 1 ? `${count(step.times)} times` : null,
    step.scan_bytes ? `reads ${dataSize(step.scan_bytes)} where it is kept` : null,
    step.assumed.length
      ? `${step.assumed.map((a) => (a === "wait" ? "time" : a)).join(" and ")} assumed`
      : null,
  ].filter((n): n is string => n !== null);
  return notes.length ? <span className="block text-ink-3">{notes.join(", ")}</span> : null;
}

function Axis({ marks }: { marks: Tick[] }) {
  return (
    <div aria-hidden className="relative h-4 font-mono text-[10px] text-ink-3">
      {marks.map((t) => (
        <span
          key={t.at}
          className={cn(
            "absolute top-0 whitespace-nowrap",
            t.x === 0 ? "" : t.x > 0.97 ? "-translate-x-full" : "-translate-x-1/2",
          )}
          style={{ left: `${String(t.x * 100)}%` }}
        >
          {duration(t.at)}
        </span>
      ))}
    </div>
  );
}

/** One request drawn to scale: what runs, what it waits for, the data it moves and its cost. */
function Drawing({
  request,
  view,
  evaluation,
  onSelect,
}: {
  request: RequestPath;
  view: GraphView;
  evaluation: Evaluation;
  onSelect: (address: string) => void;
}) {
  const span = spanOf(request);
  const marks = ticks(span);
  const peak = atPeak(
    evaluation.load.latency?.find((l) => l.action === request.action && l.load === "peak"),
  );
  const waiting = Math.max(0, request.handler_ms - request.compute_ms);
  return (
    <article aria-label={`${title(request.action)} request`} className="min-w-[660px] px-5 py-4">
      <header className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <h3 className="type-heading text-h3 text-ink">{title(request.action)}</h3>
        <p className="tnum text-caption text-ink-2">
          {request.unpriced.length ? "at least " : ""}
          <span className="font-semibold text-ink">{usd(request.monthly)}</span> a month
          {request.per_million !== null ? `, ${usd(request.per_million)} per million requests` : ""}
        </p>
      </header>
      <p className="mt-1 mb-4 max-w-[75ch] text-caption text-ink-2">
        {pace(request.per_second)} on average.{" "}
        {request.inside ? "It starts inside the stack. " : ""}
        {duration(request.handler_ms)} from arrival to reply when nothing queues:{" "}
        {duration(request.compute_ms)} of CPU work and {duration(waiting)} waiting for answers. It
        brings back {dataSize(request.pulled_bytes)} and sends out {dataSize(request.pushed_bytes)}.
        {peak ? ` ${peak}.` : ""}
      </p>
      <WayIn request={request} view={view} evaluation={evaluation} onSelect={onSelect} />
      <Routes
        request={request}
        view={view}
        answers={
          evaluation.load.latency?.find((l) => l.action === request.action && l.load === "average")
            ?.routes ?? []
        }
        onSelect={onSelect}
      />
      <table className="mt-4 w-full table-fixed text-caption">
        <caption className="sr-only">
          Steps of {humanise(request.action)}, in order, with their time, data and cost
        </caption>
        <colgroup>
          <col className="w-[186px]" />
          <col />
          <col className="w-[68px]" />
          <col className="w-[68px]" />
          <col className="w-[72px]" />
          <col className="w-[72px]" />
        </colgroup>
        <thead>
          <tr className="border-b border-line-strong text-left align-bottom text-micro text-ink-3">
            <th scope="col" className="py-1.5 font-medium">
              Step
            </th>
            <th scope="col" className="px-2 py-1.5 font-medium">
              <span className="sr-only">Time</span>
              <Axis marks={marks} />
            </th>
            <th scope="col" className="py-1.5 pr-2 text-right font-medium">
              Sends
            </th>
            <th scope="col" className="py-1.5 pr-2 text-right font-medium">
              Brings back
            </th>
            <th scope="col" className="py-1.5 pr-2 text-right font-medium">
              $/month
            </th>
            <th scope="col" className="py-1.5 font-medium">
              Rules
            </th>
          </tr>
        </thead>
        <tbody>
          {request.steps.map((s, i) => {
            const { answer, reason } = stepAnswer(evaluation.access, request, s);
            const compute = s.kind === "compute";
            return (
              <tr key={i} className="border-b border-line align-top">
                <th scope="row" className="py-2 pr-2 text-left font-normal">
                  <span className="block font-medium text-ink">{stepName(s)}</span>
                  {compute ? null : (
                    <Resource
                      view={view}
                      addresses={s.targets.length ? s.targets : [s.target]}
                      onSelect={onSelect}
                      className="block max-w-full text-ink-2"
                    />
                  )}
                  <StepNote step={s} />
                </th>
                <td className="request-track px-2 py-2">
                  <StepBar step={s} span={span} />
                </td>
                <td className="tnum py-2 pr-2 text-right text-ink-2">
                  {s.send_bytes ? dataSize(s.send_bytes) : "-"}
                </td>
                <td className="tnum py-2 pr-2 text-right text-ink-2">
                  {s.receive_bytes ? dataSize(s.receive_bytes) : "-"}
                </td>
                <td className="tnum py-2 pr-2 text-right text-ink">
                  {compute ? "" : usd(s.monthly)}
                </td>
                <td className="py-2">
                  {answer ? (
                    <span className={ANSWER[answer].tone} title={reason ?? undefined}>
                      {ANSWER[answer].text}
                    </span>
                  ) : (
                    <span className="text-ink-3">-</span>
                  )}
                  {answer === "no" && reason ? (
                    <span className="block text-ink-3">{reason}</span>
                  ) : null}
                </td>
              </tr>
            );
          })}
          <tr className="border-b border-line align-top">
            <th scope="row" className="py-2 pr-2 text-left font-normal">
              <span className="block font-medium text-ink">
                {request.inside ? "Done" : "Reply to the client"}
              </span>
            </th>
            <td className="px-2 py-2">
              <div className="relative h-5">
                <span
                  aria-hidden
                  className="absolute top-0 h-5 w-px bg-ink"
                  style={{ left: `${String((request.handler_ms / span) * 100)}%` }}
                />
              </div>
            </td>
            <td className="tnum py-2 pr-2 text-right text-ink-2">
              {request.reply_bytes ? dataSize(request.reply_bytes) : "-"}
            </td>
            <td />
            <td />
            <td />
          </tr>
        </tbody>
        <tfoot className="text-ink-2">
          {(
            [
              ["What it passes through", request.path_monthly],
              ["What handles it", request.handler_monthly],
            ] as const
          ).map(([label, value]) =>
            value === null || (value === 0 && label.startsWith("What it passes")) ? null : (
              <tr key={label}>
                <th scope="row" colSpan={4} className="py-1 pr-2 text-right font-normal">
                  {label}
                </th>
                <td className="tnum py-1 pr-2 text-right text-ink">{usd(value)}</td>
                <td />
              </tr>
            ),
          )}
        </tfoot>
      </table>
    </article>
  );
}

/**
 * The Requests view: every action the definitions spell out, and the chosen one drawn to
 * scale on a time axis. Solid bars are CPU work, hatched bars are waiting for an answer.
 */
export function RequestsView({
  view,
  evaluation,
  onSelect,
}: {
  view: GraphView;
  evaluation: Evaluation;
  onSelect: (address: string) => void;
}) {
  const requests = evaluation.load.requests;
  const [chosen, setChosen] = useState<string | null>(null);
  const request = requests.find((r) => r.action === chosen) ?? requests[0];
  if (!request)
    return (
      <div className="grid min-h-0 flex-1 place-items-center px-3 pb-14">
        <div className="max-w-[52ch] text-center text-caption text-ink-2">
          <p className="text-body font-medium text-ink">No request is spelled out yet</p>
          <p className="mt-1">
            Give an action in the load definitions a <code className="font-mono">request</code> with
            its steps: the CPU work, the data it pulls, the services it calls and the reply. This
            view then shows its time, data and cost, and any step the stack&apos;s own rules would
            block.
          </p>
        </div>
      </div>
    );
  return (
    <div className="@container mx-3 mb-3 flex min-h-0 flex-1 flex-col overflow-hidden rounded-panel border border-line bg-surface shadow-[var(--shadow-1)]">
      <div className="flex min-h-0 flex-1 flex-col @5xl:flex-row">
        <nav
          aria-label="Requests"
          className="shrink-0 overflow-auto border-b border-line @5xl:w-[212px] @5xl:border-r @5xl:border-b-0"
        >
          <ul className="flex @5xl:block">
            {requests.map((r) => {
              const on = r.action === request.action;
              const blocked = r.steps.some(
                (s) => stepAnswer(evaluation.access, r, s).answer === "no",
              );
              return (
                <li
                  key={r.action}
                  className="min-w-[148px] flex-1 border-r border-line @5xl:border-r-0 @5xl:border-b"
                >
                  <button
                    type="button"
                    aria-pressed={on}
                    onClick={() => {
                      setChosen(r.action);
                    }}
                    className={cn(
                      "w-full px-3.5 py-2.5 text-left focus-visible:shadow-[inset_0_0_0_2px_var(--ink)] focus-visible:outline-none",
                      on ? "bg-surface-3" : "hover:bg-surface-2",
                    )}
                  >
                    <span className="flex items-baseline justify-between gap-2 text-[13px] font-semibold text-ink">
                      <span className="min-w-0 truncate">{title(r.action)}</span>
                      <span className="tnum shrink-0 font-medium">{usd(r.monthly)}</span>
                    </span>
                    <span className="tnum block text-[11.5px] text-ink-3">
                      {pace(r.per_second)}, {duration(r.handler_ms)}
                      {blocked ? <span className="text-band-high">, a step is blocked</span> : null}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>
        <div className="min-h-0 min-w-0 flex-1 overflow-auto">
          <Drawing
            key={request.action}
            request={request}
            view={view}
            evaluation={evaluation}
            onSelect={onSelect}
          />
        </div>
      </div>
    </div>
  );
}
