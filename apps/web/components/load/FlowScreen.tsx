"use client";

import Link from "next/link";
import { useDeferredValue, useRef, useState, type CSSProperties } from "react";
import { atPeak } from "@/components/load/Between";
import { Tag } from "@/components/history/parts";
import { Button } from "@/components/ui/Button";
import { PageHead } from "@/components/ui/PageHead";
import { EmptyMark, QueryState } from "@/components/ui/QueryState";
import { ApiError } from "@/lib/api/errors";
import { useBranches, useRequestFlow } from "@/lib/api/hooks/history";
import { useProject } from "@/lib/api/hooks/projects";
import type { FlowHop, FlowTry, RequestFlow } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { entryOf, plainLabel, pressure, rangeFor, rateText, type Range } from "@/lib/history/flow";
import { duration as ms } from "@/lib/format";
import { dollars, listed } from "@/lib/history/format";
import { band, pct } from "@/lib/history/load";
import { useUrlState } from "@/lib/history/useUrlState";
import { useSettle } from "@/lib/motion";
import { providerLabel } from "@/lib/providers";

const ASIS: FlowTry = { scale: 1, inputs: {} };
const SCALE: Range = { min: 0.25, max: 4, step: 0.25 };

/** One thing a user does, followed through every deployment and cloud it sets off. */
export function FlowScreen({ org, slug }: { org: string; slug: string }) {
  const base = `/${org}/p/${slug}`;
  const project = useProject(org, slug);
  const p = project.data;
  const branches = useBranches(p?.id);
  const [q, setQ] = useUrlState();
  const [attempt, setAttempt] = useState<FlowTry>(ASIS);
  // While a slider moves, the figures of the last answer stay on screen.
  const asked = useDeferredValue(attempt);
  const head = branches.data?.find((b) => b.protected)?.head;
  const scan = branches.isPending ? undefined : (head ?? p?.latest_scan ?? undefined);
  const flow = useRequestFlow(scan?.id, q.get("action") ?? "", asked);
  const f = flow.data;
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [Boolean(f)]);
  const none =
    (branches.isSuccess && !scan) ||
    (flow.error instanceof ApiError && [404, 409].includes(flow.error.status)) ||
    (f && !f.actions.length);
  const moved = attempt !== ASIS;
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        title={f?.title ?? "Request flow"}
        lede="One thing a user does, followed through every deployment and cloud it touches."
        actions={
          <>
            {moved ? (
              <Button
                onClick={() => {
                  setAttempt(ASIS);
                }}
              >
                Reset the numbers
              </Button>
            ) : null}
            <Link className="btn no-underline" href={`${base}/definitions`}>
              Edit the load
            </Link>
            <Link className="btn no-underline" href={`${base}/load/versions`}>
              Load versions
            </Link>
          </>
        }
      />
      {none ? (
        <section
          className="sheet flex flex-col items-start gap-4 px-8 py-10 sm:flex-row sm:items-center"
          data-settle
        >
          <EmptyMark />
          <div>
            <h2 className="text-h3 font-semibold">
              {scan ? "No action to follow yet" : "No scans yet"}
            </h2>
            <p className="mt-1 max-w-[62ch] text-control text-ink-2">
              {scan
                ? "Say what your users do, such as sharing a photo, and what it goes on to call. This page then follows it part by part."
                : "The flow starts with a scan and a load definition."}
            </p>
            <Link
              className="btn primary mt-4 no-underline"
              href={scan ? `${base}/definitions` : `${base}/scans?new=1`}
            >
              {scan ? "Describe your load" : "Send the first scan"}
            </Link>
          </div>
        </section>
      ) : (
        <QueryState
          query={project.isError ? project : branches.isError ? branches : flow}
          what="the request flow"
          rows={7}
        >
          {f ? (
            <>
              {f.actions.length > 1 ? (
                <div className="hx-chips mb-4" role="group" aria-label="Which action">
                  {f.actions.map((a) => (
                    <button
                      key={a}
                      type="button"
                      aria-pressed={a === f.action}
                      onClick={() => {
                        setQ({ action: a });
                        setAttempt(ASIS);
                      }}
                    >
                      {a === f.action ? f.title : words(a)}
                    </button>
                  ))}
                </div>
              ) : null}
              <section className="sheet" aria-label="Try other numbers" data-settle>
                <div className="hx-knobs">
                  <Knob
                    label="How often it happens, a second at the peak"
                    value={attempt.scale}
                    range={SCALE}
                    text={rateText((f.per_s / (f.scale || 1)) * attempt.scale)}
                    onChange={(scale) => {
                      setAttempt({ ...attempt, scale });
                    }}
                  />
                  {f.inputs.map((i) => {
                    const v = attempt.inputs[i.name] ?? i.value;
                    return (
                      <Knob
                        key={i.name}
                        label={i.title}
                        value={v}
                        range={rangeFor(i)}
                        text={`${rateText(v)}${i.unit ? ` ${i.unit}` : ""}`}
                        onChange={(x) => {
                          setAttempt({ ...attempt, inputs: { ...attempt.inputs, [i.name]: x } });
                        }}
                      />
                    );
                  })}
                </div>
                <p className="hx-say pt-5" role="status">
                  <Say flow={f} />
                </p>
                <div className="hx-flow-foot">
                  <span className="text-ink-2">
                    {rateText(f.per_s)} a second at the peak set off {rateText(f.calls_per_s)} calls
                    {f.waited_ms === null
                      ? ""
                      : `. Whoever starts it waits ${ms(f.waited_ms)} when nothing queues`}
                    {f.answer ? `. ${atPeak(f.answer) ?? ""}` : ""}.
                  </span>
                  <b
                    className="hx-num"
                    title={
                      f.unpriced.length ? `No price for a part of ${listed(f.unpriced)}` : undefined
                    }
                  >
                    {f.unpriced.length && f.total_usd !== null ? (
                      <small className="text-control font-medium text-ink-3">at least </small>
                    ) : null}
                    {dollars(f.total_usd)}
                    {f.total_usd === null ? null : (
                      <small className="text-control font-medium text-ink-3"> a month</small>
                    )}
                  </b>
                </div>
              </section>
              <Hops base={base} flow={f} />
            </>
          ) : null}
        </QueryState>
      )}
    </main>
  );
}

const words = (name: string): string => {
  const text = name.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

function Knob({
  label,
  value,
  range,
  text,
  onChange,
}: {
  label: string;
  value: number;
  range: Range;
  text: string;
  onChange: (v: number) => void;
}) {
  const id = `knob-${label.toLowerCase().replace(/[^a-z]+/g, "-")}`;
  const fill = ((value - range.min) / (range.max - range.min)) * 100;
  return (
    <div className="hx-knob">
      <label htmlFor={id}>{label}</label>
      <output htmlFor={id}>{text}</output>
      <input
        id={id}
        type="range"
        className="sw-range"
        min={range.min}
        max={range.max}
        step={range.step}
        value={value}
        aria-valuetext={text}
        style={{ "--fill": `${String(Math.min(100, Math.max(0, fill)))}%` } as CSSProperties}
        onChange={(e) => {
          onChange(Number(e.target.value));
        }}
      />
    </div>
  );
}

function Say({ flow }: { flow: RequestFlow }) {
  const { over, closest } = pressure(flow);
  const [worst, next] = over;
  const entry = entryOf(flow);
  if (worst)
    return (
      <>
        <b>{plainLabel(worst)}</b> goes over its limit, at{" "}
        <span className="hx-d up">{pct(worst.used ?? 0)}%</span>.{" "}
        {worst.deployment ? (
          <>
            It&apos;s in {worst.deployment}
            {entry?.deployment && entry.deployment !== worst.deployment
              ? `, not in ${entry.deployment} where the request comes in`
              : ""}
            .{" "}
          </>
        ) : null}
        {next ? (
          <>
            <b>{plainLabel(next)}</b> is over too, at {pct(next.used ?? 0)}%.
          </>
        ) : null}
      </>
    );
  if (!closest) return <>No part on the way has a limit that is known.</>;
  return (
    <>
      Everything holds. <b>{plainLabel(closest)}</b>
      {closest.deployment ? ` in ${closest.deployment}` : ""} is closest to its limit, at{" "}
      {pct(closest.used ?? 0)}%.
    </>
  );
}

function Hops({ base, flow }: { base: string; flow: RequestFlow }) {
  const fixed = flow.hops.filter((h) => h.fixed);
  const clouds = new Set(flow.hops.flatMap((h) => h.provider ?? []));
  return (
    <section className="sheet mt-[18px]" aria-label="What it sets off" data-settle>
      <div className="hx-hop head" aria-hidden>
        <span />
        <span>What it sets off</span>
        <span className="right">Calls</span>
        <span>Load</span>
        <span className="right">Price</span>
      </div>
      <ol>
        {flow.hops.map((h, i) => (
          <Hop key={h.id} base={base} hop={h} first={i === 0} />
        ))}
      </ol>
      <p className="hx-foot">
        Move a slider and everything after it moves
        {clouds.size > 1 ? `, on ${String(clouds.size)} clouds` : ""}. Nothing is saved.
        {fixed.length
          ? ` The price of ${[...new Set(fixed.map((h) => h.label))].join(" and ")} stays put, because it is paid for whether it's busy or not.`
          : ""}
        {flow.unpriced.length
          ? ` No price is known for a part of ${listed(flow.unpriced)}, so the total is at least that.`
          : ""}
        {flow.notes.length ? ` ${flow.notes.join(" ")}` : ""}
      </p>
    </section>
  );
}

function Hop({ base, hop: h, first }: { base: string; hop: FlowHop; first: boolean }) {
  const style = { "--level": Math.min(h.level, 7) } as CSSProperties;
  if (h.kind === "crossing")
    return (
      <li className="hx-hop crossing" style={style}>
        <span className="hx-tick" aria-hidden />
        <div className="min-w-0">
          <b className="font-semibold">{h.label.charAt(0).toUpperCase() + h.label.slice(1)}</b>
          {h.delay_ms === null ? null : (
            <span className="text-caption text-ink-3">
              {" "}
              adds {String(Math.round(h.delay_ms * 10) / 10)} ms
            </span>
          )}
          <span className="block text-caption text-ink-2">{h.detail}</span>
        </div>
        <span />
        <span className="text-caption text-ink-3">crosses clouds</span>
        <span className="right hx-num">{h.usd === null ? "" : dollars(h.usd)}</span>
      </li>
    );
  const p = h.used === null ? null : pct(h.used);
  return (
    <li className="hx-hop" style={style}>
      <span className={cn("hx-tick", first && "first")} aria-hidden />
      <div className="min-w-0">
        {h.address ? (
          <Link
            className="font-semibold text-ink no-underline hover:underline"
            href={`${base}/resource?address=${encodeURIComponent(h.address)}`}
          >
            {plainLabel(h)}
          </Link>
        ) : (
          <b className="font-semibold">{plainLabel(h)}</b>
        )}{" "}
        {h.deployment ? (
          <Tag tone="name" title={h.provider ? providerLabel(h.provider) : ""}>
            {h.deployment}
          </Tag>
        ) : null}
        <span className="block text-caption text-ink-2">
          {h.detail}
          {h.waits ? "" : h.level > 0 ? ", nobody waits for it" : ""}
        </span>
      </div>
      <span className="right">
        <b className="fig-l">{rateText(h.per_s)}</b>
        <span className="text-caption text-ink-3">/s</span>
      </span>
      {p === null || h.used === null ? (
        <span className="text-caption text-ink-3">limit not known</span>
      ) : (
        <span className="hx-load" title={h.limit?.title}>
          <span className="hx-track" aria-hidden>
            <i
              className={`fill-${band(h.used)}`}
              style={{ width: `${String(Math.min(100, p / 1.5))}%` }}
            />
            <u style={{ left: `${String(100 / 1.5)}%` }} />
          </span>
          <b className={`t-${band(h.used)}`}>{p}%</b>
        </span>
      )}
      <span className="right hx-num">{dollars(h.usd)}</span>
    </li>
  );
}
