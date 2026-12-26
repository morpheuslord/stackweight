"use client";

import Link from "next/link";
import { useCallback, useMemo, useState } from "react";
import { Delta, Facts, Verdict } from "@/components/history/parts";
import { Select } from "@/components/ui/Field";
import { EmptyMark, QueryState } from "@/components/ui/QueryState";
import { Tabs } from "@/components/ui/Tabs";
import { useDiagramChange } from "@/lib/api/hooks/history";
import type { Change, DiagramChange, Limit, LoadScene } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { dollars, plural, users, whole } from "@/lib/history/format";
import {
  band,
  covers,
  isAbout,
  hoursText,
  keyOf,
  limitFor,
  limitPairs,
  limitWords,
  pct,
  stairs,
} from "@/lib/history/load";
import type { Side } from "@/lib/history/sides";
import { ChangeCanvas } from "./ChangeCanvas";
import type { EdgeFace, NodeFace } from "./context";
import { DayChart } from "./DayChart";
import { byCloud } from "./DiagramTab";

const hours = (n: number | null) => (n === null ? null : `${String(Math.round(n * 10) / 10)} h`);

/** What each side can hold for one scenario, in place of the price at the top. */
export function LoadHead({
  change,
  scene,
  at,
  from,
  to,
  onScene,
}: {
  change: Change;
  scene: LoadScene;
  at: number;
  from: Side;
  to: Side;
  onScene: (i: number) => void;
}) {
  const { before: a, after: b } = scene;
  const gain =
    a.holds_users === null || b.holds_users === null ? null : b.holds_users - a.holds_users;
  const per = (total: number, held: number | null) =>
    held ? dollars(Math.round((total / (held / 100)) * 100) / 100) : "not known";
  const ha = hours(a.hours_over);
  const hb = hours(b.hours_over);
  return (
    <section className="sheet" data-settle>
      <div className="hx-tools">
        <label htmlFor="scenario" className="font-medium">
          Scenario
        </label>
        <Select
          id="scenario"
          compact
          className="!w-auto max-w-full font-medium"
          value={String(at)}
          onChange={(e) => {
            onScene(Number(e.target.value));
          }}
        >
          {change.scenes.map((s, i) => (
            <option key={s.name} value={String(i)}>
              {s.name}, {whole(s.after.users)} users
            </option>
          ))}
        </Select>
      </div>
      <Verdict
        before={{ label: `${from.title} holds`, value: users(a.holds_users) }}
        after={{ label: `${to.title} holds`, value: users(b.holds_users) }}
        between={
          gain === null
            ? ""
            : users(a.holds_users) === users(b.holds_users)
              ? "no change"
              : `${gain > 0 ? "+" : "−"}${users(Math.abs(gain))} users`
        }
      />
      <p className="hx-say">
        <LoadSay scene={scene} from={from} />
      </p>
      <Facts
        items={[
          {
            k: "Over the limit",
            v: ha && hb ? (ha === hb ? `${hb} a day` : `${ha} to ${hb} a day`) : "not known",
          },
          {
            k: "First to break",
            v:
              a.first && b.first && a.first.label !== b.first.label
                ? `${a.first.label}, now ${b.first.label}`
                : (b.first?.label ?? "nothing"),
          },
          { k: "Price a month", v: <Delta value={change.delta_usd} /> },
          {
            k: "Price per 100 users held",
            v:
              a.holds_users === null
                ? per(change.after.total_usd, b.holds_users)
                : `${per(change.before.total_usd, a.holds_users)} to ${per(change.after.total_usd, b.holds_users)}`,
          },
        ]}
      />
    </section>
  );
}

function LoadSay({ scene, from }: { scene: LoadScene; from: Side }) {
  const a = scene.before.first;
  const b = scene.after.first;
  const helped = scene.fixes.filter((f) => f.helps).length;
  const was = a ? pct(a.used) : 0;
  const now = b ? pct(b.used) : 0;
  return (
    <>
      {a && was > 100 ? (
        <>
          With {whole(scene.before.users)} users, <b>{a.label}</b> was asked for{" "}
          <span className="hx-d up">{was}%</span> of the {a.title} it can take.{" "}
        </>
      ) : scene.before.holds_users === null ? (
        <>How much {from.short} was asked for isn&apos;t known. </>
      ) : (
        <>
          With {whole(scene.before.users)} users, nothing was over its limit in {from.short}.{" "}
        </>
      )}
      {helped && was > 100 ? (
        <>{helped === 1 ? "One correction" : `${String(helped)} corrections`} went in. </>
      ) : null}
      {b ? (
        now > 100 ? (
          <>
            <b>{b.label}</b> is {was > 100 ? "still over" : "over now"}, at{" "}
            <span className="hx-d up">{now}%</span> of its {b.title}.
          </>
        ) : (
          <>
            Nothing is over now. The next part to reach its limit is <b>{b.label}</b>, at {now}%.
          </>
        )
      ) : (
        <>No part has a limit that is known.</>
      )}
    </>
  );
}

/** Where the load sits, what was corrected in which order, the day, and every limit. */
export function LoadTab({
  base,
  projectId,
  change,
  scene,
  from,
  to,
}: {
  base: string;
  projectId: string;
  change: Change;
  scene: LoadScene | undefined;
  from: Side;
  to: Side;
}) {
  const [part, setPart] = useState<string | null>(null);
  if (!scene)
    return (
      <section className="sheet flex flex-col items-start gap-4 px-8 py-10 sm:flex-row sm:items-center">
        <EmptyMark />
        <div>
          <h2 className="text-h3 font-semibold">No load to compare yet</h2>
          <p className="mt-1 max-w-[62ch] text-control text-ink-2">
            Say what your users do, and this page shows how many each scan can hold, which part
            gives in first and what was corrected in between.
          </p>
          <Link className="btn primary mt-4 no-underline" href={`${base}/definitions`}>
            Describe your load
          </Link>
        </div>
      </section>
    );
  const pairs = limitPairs(scene);
  const labels = [...new Set(pairs.map((p) => p.label))];
  const chosen = part && labels.includes(part) ? part : (scene.before.first?.label ?? labels[0]);
  const pair = pairs.find((p) => p.label === chosen);
  return (
    <div className="flex flex-col gap-[18px]">
      <LoadMapSheet
        projectId={projectId}
        change={change}
        scene={scene}
        from={from}
        to={to}
        onPart={(l) => {
          setPart(l.label);
          document.getElementById("load-day")?.scrollIntoView({ block: "center" });
        }}
      />
      <Corrections base={base} change={change} scene={scene} from={from} />
      {pair && scene.day?.length ? (
        <section className="sheet" id="load-day" aria-labelledby="day-heading">
          <div className="hx-tools">
            <h2 id="day-heading" className="font-semibold">
              Through the day
            </h2>
            <span className="flex-1 text-caption text-ink-3">{scene.name}</span>
            <div className="hx-chips max-w-full" role="group" aria-label="Which part to draw">
              {labels.map((l) => (
                <button
                  key={l}
                  type="button"
                  aria-pressed={l === chosen}
                  onClick={() => {
                    setPart(l);
                  }}
                >
                  {l}
                </button>
              ))}
            </div>
          </div>
          <DayChart
            day={scene.day}
            before={pair.before?.used ?? null}
            after={pair.after?.used ?? null}
            names={[from.branch ?? `#${from.ref}`, to.branch ?? `#${to.ref}`]}
            label={`${pair.label}, ${pair.title}, hour by hour in both scans`}
          />
          <p className="hx-foot">
            {`${pair.label}, ${pair.title}. ${from.title}: ${pair.before ? hoursText(scene.day, pair.before.used) : "not there yet"}. ${to.title}: ${pair.after ? hoursText(scene.day, pair.after.used) : "not there"}.`}
          </p>
        </section>
      ) : null}
      <section className="sheet" aria-labelledby="limits-heading">
        <div className="hx-tools">
          <h2 id="limits-heading" className="font-semibold">
            Every part that has a limit
          </h2>
        </div>
        {pairs.map((p) => (
          <div key={p.key} className="hx-limit">
            <span className="min-w-0">
              <b className="font-semibold">{p.label}</b>
              <span className="block text-caption text-ink-3">{p.title}</span>
            </span>
            <span className="bars" aria-hidden>
              <Bar name="Was" limit={p.before} was />
              <Bar name="Now" limit={p.after} />
            </span>
            <span className="hx-num text-right">
              {p.before ? `${String(pct(p.before.used))}%` : "new"}{" "}
              <span className="font-normal text-ink-3">to</span>{" "}
              {p.after ? (
                <span className={`t-${band(p.after.used)}`}>{pct(p.after.used)}%</span>
              ) : (
                "gone"
              )}
            </span>
          </div>
        ))}
        {pairs.length ? null : (
          <p className="px-5 py-6 text-control text-ink-2">No part has a limit that is known.</p>
        )}
      </section>
    </div>
  );
}

/** Bars run to 220% so that a part far over its limit still fits; the tick is 100%. */
const FULL = 220;

function Bar({ name, limit, was = false }: { name: string; limit: Limit | null; was?: boolean }) {
  return (
    <span className={cn("bar", was && "was")}>
      <span>{name}</span>
      <span className="hx-track">
        {limit ? (
          <i
            className={`fill-${band(limit.used)}`}
            style={{ width: `${String((Math.min(pct(limit.used), FULL) / FULL) * 100)}%` }}
          />
        ) : null}
        <u style={{ left: `${String((100 / FULL) * 100)}%` }} />
      </span>
    </span>
  );
}

function Corrections({
  base,
  change,
  scene,
  from,
}: {
  base: string;
  change: Change;
  scene: LoadScene;
  from: Side;
}) {
  const all = stairs(scene);
  const steps = new Map(change.steps.map((s) => [s.id, s]));
  const top = Math.max(
    110,
    ...[scene.before.first, scene.after.first, ...all.map((s) => s.worst)].map((l) =>
      l ? pct(l.used) : 0,
    ),
  );
  const at = (p: number) => `${String(Math.min(100, (p / top) * 100))}%`;
  const meter = (l: Limit | null) =>
    l ? (
      <span>
        <span className="hx-track">
          <i className={`fill-${band(l.used)}`} style={{ width: at(pct(l.used)) }} />
          <u style={{ left: at(100) }} />
        </span>
        <span className="mt-1 block text-caption text-ink-2">
          <b className={`font-semibold t-${band(l.used)}`}>{pct(l.used)}%</b> {limitWords(l)}
        </span>
      </span>
    ) : (
      <span className="text-caption text-ink-3">no limit known</span>
    );
  return (
    <section className="sheet" aria-labelledby="fixes-heading">
      <div className="hx-tools">
        <h2 id="fixes-heading" className="font-semibold">
          Corrections, in order
        </h2>
      </div>
      <ol>
        <li className="hx-stair">
          <span />
          <span>
            <b className="font-semibold">{from.title}</b>
            {from.scan.message ? (
              <span className="block text-caption text-ink-3">{from.scan.message}</span>
            ) : null}
          </span>
          {meter(scene.before.first)}
          <span className="right">
            <b className="hx-num">{users(scene.before.holds_users)}</b>
            <span className="block text-caption text-ink-3">users held</span>
          </span>
          <span />
        </li>
        {all.map(({ fix, worst }, i) => {
          const step = fix.step ? steps.get(fix.step) : undefined;
          return (
            <li key={`${fix.title}-${String(i)}`} className="hx-stair">
              <b className="hx-bullet">{i + 1}</b>
              <span className="min-w-0">
                <b className="font-semibold">{fix.title}</b>
                <span className="block text-caption text-ink-3">
                  {fix.why}
                  {fix.why && !/[.!?]$/.test(fix.why) ? ". " : " "}
                  {fix.helps ? "" : <Moved before={fix.before} after={fix.after} />}
                  {step?.address ? (
                    <Link
                      className="link"
                      href={`${base}/resource?address=${encodeURIComponent(step.address)}`}
                    >
                      See {step.label}
                    </Link>
                  ) : null}
                </span>
              </span>
              {meter(worst)}
              <span className="right">
                <b className="hx-num">{users(fix.holds_after)}</b>
                <span className="block text-caption text-ink-3">users held</span>
              </span>
              <span className="right">
                <Delta value={fix.usd} />
              </span>
            </li>
          );
        })}
      </ol>
      {all.length ? null : (
        <p className="border-t border-line px-5 py-4 text-control text-ink-2">
          Nothing between these two scans changed what the system can hold.
        </p>
      )}
      <p className="hx-foot">
        Each row shows the part under most strain at that point. The thin line is 100% of what it
        can take.
      </p>
    </section>
  );
}

/** A step that made a part fuller: which one, from what to what. */
function Moved({ before, after }: { before: Limit[]; after: Limit[] }) {
  const was = new Map(before.map((l) => [keyOf(l), l]));
  const up = after.find((l) => l.used > (was.get(keyOf(l))?.used ?? 0));
  if (!up) return null;
  const old = was.get(keyOf(up));
  return (
    <>{`Moved load and didn't fix any: ${up.label} ${old ? `${String(pct(old.used))}%` : "new"} to ${String(pct(up.used))}%. `}</>
  );
}

type MapView = "before" | "fixes" | "after";

function LoadMapSheet({
  projectId,
  change,
  scene,
  from,
  to,
  onPart,
}: {
  projectId: string;
  change: Change;
  scene: LoadScene;
  from: Side;
  to: Side;
  onPart: (l: Limit) => void;
}) {
  const diagram = useDiagramChange(projectId, from.ref, to.ref);
  const [view, setView] = useState<MapView>("fixes");
  return (
    <section className="sheet overflow-hidden" aria-labelledby="map-heading" data-settle>
      <div className="hx-tools justify-between">
        <h2 id="map-heading" className="font-semibold">
          Where the load sits
        </h2>
        <Tabs
          idBase="hx-map"
          label="Which load to draw"
          items={[
            { id: "before", label: "Before" },
            { id: "fixes", label: "Corrections" },
            { id: "after", label: "After" },
          ]}
          value={view}
          onChange={setView}
        />
      </div>
      <div role="tabpanel" id={`hx-map-panel-${view}`} aria-labelledby={`hx-map-tab-${view}`}>
        <QueryState query={diagram} what="the diagram">
          {diagram.data ? (
            <LoadMap
              diagram={diagram.data}
              change={change}
              scene={scene}
              view={view}
              onPart={onPart}
            />
          ) : null}
        </QueryState>
      </div>
      <div className="hx-key">
        <span>
          <i className="swatch fill-low" /> Under 60%
        </span>
        <span>
          <i className="swatch fill-mid" /> 60 to 90%
        </span>
        <span>
          <i className="swatch fill-high" /> Over 90%
        </span>
        <span>Thicker lines carry more</span>
        {view === "fixes" && scene.fixes.length ? (
          <span>
            <b className="hx-bullet">1</b> Where a correction went in
          </span>
        ) : null}
      </div>
    </section>
  );
}

function LoadMap({
  diagram,
  change,
  scene,
  view,
  onPart,
}: {
  diagram: DiagramChange;
  change: Change;
  scene: LoadScene;
  view: MapView;
  onPart: (l: Limit) => void;
}) {
  const side = view === "before" ? "before" : "after";
  const cap = scene[side];
  const faces = useMemo(() => {
    const kind = new Map(change.resources.map((r) => [r.address, r.status]));
    return Object.fromEntries(
      diagram.resources.map((r): [string, NodeFace] => {
        const limit = limitFor(cap, r.address);
        const was = limit
          ? (scene.before.limits.find(
              (l) => l.dimension === limit.dimension && isAbout(l, r.address),
            ) ?? null)
          : null;
        const fixes =
          view === "fixes"
            ? scene.fixes.flatMap((f, i) => {
                const own = f.after.find((l) => l.address === f.address) ?? f;
                return isAbout(own, r.address) ? [i + 1] : [];
              })
            : [];
        return [
          r.address,
          {
            mode: "load",
            kind: "same",
            before_usd: null,
            after_usd: null,
            inBefore: kind.get(r.address) !== "added",
            inAfter: kind.get(r.address) !== "removed",
            both: false,
            limit,
            was: fixes.length ? was : null,
            fixes,
          },
        ];
      }),
    );
  }, [diagram, change, cap, scene, view]);
  const edgeFaces = useMemo(() => {
    const scale = diagram.traffic_users ? cap.users / diagram.traffic_users : 1;
    const flow = new Map(
      diagram.traffic.map((t) => [
        `${t.source}>${t.target}`,
        { n: ((side === "before" ? t.before_per_s : t.after_per_s) ?? 0) * scale, unit: t.unit },
      ]),
    );
    const top = Math.max(1, ...[...flow.values()].map((f) => f.n));
    return Object.fromEntries(
      diagram.edges.map((e): [string, EdgeFace] => {
        const f = flow.get(`${e.from}>${e.to}`);
        const into = faces[e.to]?.limit;
        return [
          e.id,
          {
            state: "same",
            width: f ? 1.2 + (f.n / top) * 5.5 : 1,
            hot: Boolean(f?.n && into && pct(into.used) > 100),
            label: f && f.n >= 1 ? `${whole(f.n)} ${f.unit}/s` : null,
          },
        ];
      }),
    );
  }, [diagram, cap, side, faces]);
  const visible = useCallback(
    (a: string) => diagram.changes[a]?.status !== (side === "before" ? "added" : "removed"),
    [diagram, side],
  );
  const edgeVisible = useCallback(
    (id: string) => diagram.edge_changes[id] !== (side === "before" ? "added" : "removed"),
    [diagram, side],
  );
  const first = scene.before.first?.address;
  const focus = first
    ? (diagram.resources.find((r) => covers(first, r.address))?.address ?? null)
    : null;
  const labels = useMemo(
    () => new Map(diagram.resources.map((r) => [r.address, r.label])),
    [diagram],
  );
  const describe = useCallback(
    (a: string) => {
      const f = faces[a];
      const name = labels.get(a) ?? a;
      return f?.limit
        ? `${name}, ${String(pct(f.limit.used))}% of its ${f.limit.title}${f.fixes.length ? `, ${plural(f.fixes.length, "correction")} here` : ""}`
        : `${name}, no known limit is near`;
    },
    [faces, labels],
  );
  return (
    <ChangeCanvas
      view={diagram}
      faces={faces}
      edgeFaces={edgeFaces}
      visible={visible}
      edgeVisible={edgeVisible}
      describe={describe}
      deployments={byCloud(diagram)}
      focus={focus}
      label="Map of the load"
      onOpen={(a) => {
        const l = faces[a]?.limit;
        if (l) onPart(l);
      }}
    />
  );
}
