"use client";

import { useState } from "react";
import { NumberField } from "@/components/ui/NumberField";
import type {
  Evaluation,
  LoadFinding,
  LoadFixAdvice,
  LoadProfile,
  Timeline,
} from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { Between, between } from "@/components/load/Between";
import { duration as ms, percent } from "@/lib/format";
import { dollars, plural, whole } from "@/lib/history/format";
import {
  fieldValue,
  moment,
  newProfile,
  numbered,
  PROFILE_FIELDS,
  PROFILE_KINDS,
  PROFILE_WORDS,
  spell,
  whenFound,
  withField,
  type SimpleKind,
} from "@/lib/overtime";
import { humanise } from "@/lib/summary/names";
import { ScalingView } from "@/components/scaling/ScalingView";
import type { Namer } from "@/components/scaling/TimeBar";
import type { Play } from "@/components/scaling/usePlay";
import type { Part } from "@/lib/scaling";
import { OverTimeChart } from "./OverTimeChart";

const NO_PARTS: Map<string, Part[]> = new Map();
const plainName: Namer = (address) => address;

const isSimple = (k: string): k is SimpleKind => PROFILE_KINDS.some((x) => x === k);

/** The load played through the stack step by step: what gives in, when, why and what helps. */
export function OverTimeView({
  evaluation,
  profile,
  onProfile,
  onSelect,
  play = null,
  parts = NO_PARTS,
  name = plainName,
}: {
  evaluation: Evaluation;
  /** The scenario's own; null plays the definition's, when it has one. */
  profile: LoadProfile | null;
  onProfile: (p: LoadProfile | null) => void;
  onSelect: (address: string) => void;
  play?: Play | null;
  parts?: Map<string, Part[]>;
  name?: Namer;
}) {
  const t = evaluation.timeline ?? null;
  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-6" data-testid="over-time">
      <div className="mx-auto flex max-w-[980px] flex-col gap-3.5">
        <Picker profile={profile} playing={t} onProfile={onProfile} />
        {t ? (
          <>
            <Outcome t={t} />
            <OverTimeChart t={t} name={name} />
            {play ? (
              <ScalingView
                play={play}
                parts={parts}
                balancing={evaluation.load.balancing ?? []}
                name={name}
                onSelect={onSelect}
              />
            ) : null}
            {t.findings.length ? <Findings t={t} onSelect={onSelect} /> : null}
            <Cost t={t} />
            <Basis t={t} />
          </>
        ) : (
          <section className="sheet px-5 py-6">
            <p className="font-medium">Choose how your load changes</p>
            <p className="mt-1 max-w-[62ch] text-control text-ink-2">
              Stackweight then plays it through this scan: servers start and stop, queues fill and
              drain, burst credits run out. You see what gives in first, when, why, and what would
              hold.
            </p>
          </section>
        )}
        <Latency evaluation={evaluation} />
      </div>
    </div>
  );
}

function Picker({
  profile,
  playing,
  onProfile,
}: {
  profile: LoadProfile | null;
  playing: Timeline | null;
  onProfile: (p: LoadProfile | null) => void;
}) {
  const own = profile && !isSimple(profile.kind);
  const kind = profile?.kind ?? null;
  const fields = kind && isSimple(kind) ? PROFILE_FIELDS[kind] : [];
  return (
    <section className="sheet" aria-label="How the load changes">
      <div className="hx-tools">
        <div className="hx-chips max-w-full" role="group" aria-label="Shape of the load">
          <button
            type="button"
            aria-pressed={profile === null}
            onClick={() => {
              onProfile(null);
            }}
          >
            {profile === null && !playing ? "Not over time" : "As defined"}
          </button>
          {own ? (
            <button type="button" aria-pressed>
              {PROFILE_WORDS.points.title}
            </button>
          ) : null}
          {PROFILE_KINDS.map((k) => (
            <button
              key={k}
              type="button"
              aria-pressed={kind === k}
              onClick={() => {
                if (kind !== k) onProfile(newProfile(k));
              }}
            >
              {PROFILE_WORDS[k].title}
            </button>
          ))}
        </div>
      </div>
      {profile ? (
        <div className="flex flex-wrap items-end gap-x-5 gap-y-3 px-[18px] py-3.5">
          <p className="flex-1 basis-56 self-center text-control text-ink-2">
            {PROFILE_WORDS[isSimple(profile.kind) ? profile.kind : "points"].say}
          </p>
          {fields.map((f) => (
            <label key={`${profile.kind}-${f.key}`} className="flex flex-col gap-1 text-caption">
              <span className="text-ink-3">{f.label}</span>
              <NumberField
                value={fieldValue(profile, f)}
                min={f.min}
                max={f.max}
                className="sm w-[104px]"
                onCommit={(v) => {
                  onProfile(withField(profile, f, v));
                }}
              />
            </label>
          ))}
        </div>
      ) : null}
    </section>
  );
}

/** The slowest answers, as a range where chance decides. */
function slowest(t: Timeline): string {
  const top = t.summary.worst_p95_ms;
  const a = t.actions.find((x) => x.action === t.summary.worst_action);
  const i = a ? a.p95_ms.indexOf(Math.max(...a.p95_ms)) : -1;
  return between(a?.p95_low_ms?.[i], a?.p95_high_ms?.[i]) ?? ms(top);
}

function Outcome({ t }: { t: Timeline }) {
  const s = t.summary;
  const facts = [
    { k: "Requests that fail", v: s.failed ? percent1(s.error_rate) : "none" },
    { k: "Slowest answers", v: slowest(t), note: s.worst_action },
    {
      k: "Highest load",
      v: `${times(t.profile.peak)}${peakAt(t)}`,
    },
    costFact(t),
  ];
  return (
    <section className="sheet" aria-label="What happens">
      <p className="hx-say pt-5" role="status">
        {s.holds ? (
          <>
            <b>It holds.</b> Nothing goes over its limit in {spell(t.profile.duration_s)}.
          </>
        ) : (
          <>
            <b>It breaks {firstWhen(t)}.</b> {s.first_problem}
          </>
        )}
      </p>
      <dl className="hx-facts">
        {facts.map((f) => (
          <div key={f.k}>
            <dt>{f.k}</dt>
            <dd>
              {f.v}
              {f.note ? (
                <span className="block text-caption font-normal text-ink-3">
                  {humanise(f.note)}, 95 of 100 are faster
                </span>
              ) : null}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function peakAt(t: Timeline): string {
  const at = moment(t.profile.peak_at_s, t.profile);
  return at === "the start" ? "" : at.endsWith(" in") ? `, ${at}` : ` at ${at}`;
}

const times = (n: number) => `${String(Math.round(n * 10) / 10)} times`;

function percent1(share: number): string {
  const p = share * 100;
  return p < 0.1 ? "under 0.1%" : `${String(Math.round(p * 10) / 10)}%`;
}

function firstWhen(t: Timeline): string {
  const first = numbered(t).find((x) => x.finding.severity === "breaks") ?? numbered(t)[0];
  if (!first) return "";
  const at = moment(first.finding.at_s, t.profile);
  return at === "the start" ? "from the start" : at.endsWith(" in") ? at : `at ${at}`;
}

const money = (v: string | null | undefined): number | null =>
  v === null || v === undefined ? null : Number(v);

function costFact(t: Timeline): { k: string; v: string; note: string | null } {
  const c = t.cost;
  if (!c) return { k: "Cost of this time", v: "not priced", note: null };
  const month = money(c.usd_per_month);
  return month === null
    ? { k: "Cost of this time", v: dollars(money(c.total_usd)), note: null }
    : { k: "Cost with this load", v: `${dollars(month)} a month`, note: null };
}

const SEVERITY: Record<LoadFinding["severity"], string> = {
  breaks: "breaks",
  slows: "slows down",
  costs: "costs more",
  risk: "close to breaking",
};

/** What each kind of finding is about, above its sentence. */
export const KIND_WORDS: Record<LoadFinding["kind"], string> = {
  overloaded: "More work than it can do",
  throttled: "Held back by a limit",
  full: "Full",
  credits_gone: "Out of CPU credits",
  surplus_credits: "Pays for extra CPU credits",
  at_most_instances: "Can't grow any further",
  slow: "Slower than its goal",
  errors: "Requests fail",
  queue_age: "Messages wait too long",
  too_many_connections: "Too many connections",
  sharp_rise: "The load rises faster than it grows",
  no_instances: "Nothing runs yet",
  flapping: "Grows and shrinks again and again",
  unseen_load: "Full, and its scaling rule doesn't see it",
  uneven: "Some instances get much more than others",
  unnoticed: "Requests go to instances that are gone",
};

function Findings({ t, onSelect }: { t: Timeline; onSelect: (address: string) => void }) {
  const [all, setAll] = useState(false);
  const list = numbered(t);
  const shown = all ? list : list.slice(0, 5);
  const numberOf = new Map(list.map((x) => [x.index, x.n]));
  return (
    <section className="sheet" aria-labelledby="findings-heading">
      <div className="hx-tools">
        <h2 id="findings-heading" className="font-semibold">
          What gives in, and why
        </h2>
      </div>
      <ol>
        {shown.map(({ n, finding: x }) => (
          <li key={n} className="hx-finding">
            <b className="hx-bullet" aria-label={`Number ${String(n)} on the chart`}>
              {n}
            </b>
            <div className="min-w-0">
              <p className="text-caption text-ink-3">
                <span
                  className={cn(
                    "font-semibold",
                    x.severity === "breaks" ? "text-band-high" : "text-ink-2",
                  )}
                >
                  {whenFound(x, t)}, it {SEVERITY[x.severity]}
                </span>
                {x.caused_by !== null && x.caused_by !== undefined
                  ? `, because of ${String(numberOf.get(x.caused_by) ?? "")}`
                  : ""}
              </p>
              <p className="mt-0.5 font-semibold">{KIND_WORDS[x.kind]}</p>
              <p className="mt-0.5">{x.message}</p>
              {x.address ? (
                <button
                  type="button"
                  className="link text-caption"
                  onClick={() => {
                    if (x.address) onSelect(x.address);
                  }}
                >
                  Show {x.address.replace(/\[\*\]$/, "")}
                </button>
              ) : null}
              {x.fixes.length ? (
                <div className="mt-2.5">
                  <p className="text-caption font-medium text-ink-2">
                    {x.fixes.length === 1 ? "What helps" : "What helps, one of these"}
                  </p>
                  <Advice list={x.fixes} />
                </div>
              ) : null}
            </div>
          </li>
        ))}
      </ol>
      {list.length > shown.length ? (
        <div className="border-t border-line px-5 py-3">
          <button
            type="button"
            className="link text-control"
            onClick={() => {
              setAll(true);
            }}
          >
            Show {plural(list.length - shown.length, "more")}
          </button>
        </div>
      ) : null}
      {t.survival?.steps.length ? (
        <div className="border-t border-line bg-surface-2 px-5 py-4">
          <p className="font-semibold">
            {t.survival.holds
              ? "To get through all of it"
              : "The most that settings alone can do. It still breaks after this"}
            {t.survival.usd_per_month ? (
              <span className="font-normal text-ink-2">
                , {dollars(money(t.survival.usd_per_month))} more a month
              </span>
            ) : null}
          </p>
          <Advice list={t.survival.steps} plain />
        </div>
      ) : null}
      <p className="hx-foot">
        Each of these was tried: the change goes into the model and the whole time is played again.
      </p>
    </section>
  );
}

function Advice({ list, plain = false }: { list: LoadFixAdvice[]; plain?: boolean }) {
  return (
    <ul className="hx-advice">
      {list.map((f) => (
        <li key={f.do}>
          <span className="min-w-0">
            {f.do}
            {plain ? null : (
              <span className="block text-caption text-ink-3">
                {f.holds ? "Then it holds." : `Not enough by itself${f.then ? `: ${f.then}` : ""}.`}
              </span>
            )}
          </span>
          <span className="text-caption whitespace-nowrap text-ink-2">
            {f.usd_per_month === null || f.usd_per_month === undefined
              ? "price not known"
              : `${dollars(money(f.usd_per_month))} a month`}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Cost({ t }: { t: Timeline }) {
  const c = t.cost;
  if (!c || !c.usd.length) return null;
  const usd = c.usd.map(Number);
  const top = Math.max(...usd, 0.0001);
  const steady = money(c.steady_usd_per_month);
  const extra = money(c.extra_usd);
  const month = money(c.usd_per_month);
  return (
    <section className="sheet" aria-labelledby="cost-time-heading">
      <div className="hx-tools">
        <h2 id="cost-time-heading" className="flex-1 font-semibold">
          What that time costs
        </h2>
        <span className="hx-num text-[17px]">{dollars(money(c.total_usd))}</span>
      </div>
      <div className="px-5 pt-4 pb-2">
        <div
          className="hx-hours"
          role="img"
          aria-label={`Cost of each hour, from ${dollars(Math.min(...usd))} to ${dollars(top)}`}
        >
          {usd.map((v, i) => (
            <i
              key={c.starts_s[i] ?? i}
              title={`${moment(c.starts_s[i] ?? 0, t.profile)}: ${dollars(v)}`}
              style={{ height: `${String(Math.max(2, (v / top) * 100))}%` }}
            />
          ))}
        </div>
        <p className="mt-2 flex justify-between text-caption text-ink-3">
          <span>{moment(0, t.profile)}</span>
          <span>{moment(t.profile.duration_s / 2, t.profile)}</span>
          <span>{t.profile.kind === "day" ? "24:00" : spell(t.profile.duration_s)}</span>
        </p>
      </div>
      <p className="hx-foot">
        {month === null
          ? extra === null
            ? ""
            : `${dollars(extra)} more than the same time without it. `
          : `${dollars(month)} a month with this load${steady === null ? "" : `, ${dollars(steady)} if it were the same all day`}. `}
        {c.note}
      </p>
    </section>
  );
}

const BASIS = { documented: "documented", derived: "worked out", assumed: "assumed" } as const;

function Basis({ t }: { t: Timeline }) {
  const gaps = t.gaps ?? [];
  if (!t.assumptions.length && !gaps.length) return null;
  return (
    <details className="sheet hx-basis">
      <summary>
        {gaps.length ? `${plural(gaps.length, "limit")} could not be judged, ` : ""}
        {plural(t.assumptions.length, "assumption")} behind this
      </summary>
      {gaps.length ? (
        <ul>
          {gaps.map(([address, limit, why]) => (
            <li key={`${address}-${limit}`}>
              <code>{address}</code> {limit}: {why}
            </li>
          ))}
        </ul>
      ) : null}
      <ul>
        {t.assumptions.map((a) => (
          <li key={a.id}>
            {a.what}: <b className="font-semibold">{whole2(a.value)}</b> {a.unit},{" "}
            {a.url && /^https:\/\//.test(a.url) ? (
              <a className="link" href={a.url} target="_blank" rel="noreferrer">
                {BASIS[a.basis]}
              </a>
            ) : (
              BASIS[a.basis]
            )}
            {a.note ? <span className="text-ink-3">. {a.note}</span> : null}
          </li>
        ))}
      </ul>
    </details>
  );
}

const whole2 = (n: number) => (n >= 100 ? whole(n) : String(Math.round(n * 100) / 100));

/** Response times at average load and at peak, from the same queues. */
function Latency({ evaluation }: { evaluation: Evaluation }) {
  const rows = (evaluation.load.latency ?? []).filter((l) => l.load === "peak");
  if (!rows.length) return null;
  const average = new Map(
    (evaluation.load.latency ?? []).filter((l) => l.load === "average").map((l) => [l.action, l]),
  );
  return (
    <section className="sheet" aria-labelledby="latency-heading">
      <div className="hx-tools">
        <h2 id="latency-heading" className="font-semibold">
          How long answers take
        </h2>
        <span className="text-caption text-ink-3">95 of 100 are faster than this</span>
      </div>
      <div
        className="relative overflow-x-auto"
        role="region"
        aria-label="How long answers take, table"
        tabIndex={0}
      >
        <table className="sw-table compact">
          <thead>
            <tr>
              <th scope="col">Action</th>
              <th scope="col" className="num">
                Average load
              </th>
              <th scope="col" className="num">
                Peak
              </th>
              <th scope="col">Most of it</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((l) => {
              const part = [...l.parts].sort((a, b) => b.share - a.share)[0];
              const before = average.get(l.action)?.p95_ms ?? null;
              return (
                <tr key={l.action}>
                  <th scope="row" className="text-left font-medium">
                    {humanise(l.action)}
                  </th>
                  <td className="num">
                    {before === null ? "over its limit" : ms(before)}
                    <Between of={average.get(l.action)} />
                  </td>
                  <td className={cn("num", l.p95_ms === null && "font-semibold text-band-high")}>
                    {l.p95_ms === null ? "over its limit" : ms(l.p95_ms)}
                    <Between of={l} />
                  </td>
                  <td className="text-ink-2">
                    {l.limited_by.length
                      ? l.limited_by.join(", ")
                      : part
                        ? `${part.name}, ${percent(part.share)}`
                        : ""}
                    {l.complete
                      ? ""
                      : `${l.limited_by.length || part ? ". " : ""}The wait for other services isn't in it`}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {rows.some((l) => l.p95_low_ms != null) ? (
        <p className="border-t border-line px-4 py-2 text-caption text-ink-3">
          Two figures: something is more than 85% busy, so chance decides. Eight of ten measurements
          of ten minutes should be between them.
        </p>
      ) : null}
    </section>
  );
}
