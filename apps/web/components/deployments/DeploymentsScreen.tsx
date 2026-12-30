"use client";

import {
  ArrowLeftRight,
  Sigma,
  ChevronDown,
  ChevronUp,
  Copy,
  Ellipsis,
  Radio,
  Server,
} from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { Tag } from "@/components/history/parts";
import { RackList } from "@/components/scaling/ScalingChanges";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import {
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuRadioGroup,
  MenuRadioItem,
  MenuSeparator,
  MenuTrigger,
} from "@/components/ui/Menu";
import { Note } from "@/components/ui/Note";
import { PageHead } from "@/components/ui/PageHead";
import { EmptyMark, QueryState } from "@/components/ui/QueryState";
import { BOTH } from "@/lib/api/history-types";
import { useDeployments, useSaveDeployments } from "@/lib/api/hooks/history";
import { useProject } from "@/lib/api/hooks/projects";
import type {
  Crossing,
  DeploymentView,
  Overlap,
  SystemSettings,
  SystemView,
} from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { dollars, listed, plural, whole } from "@/lib/history/format";
import { SERVICES, serviceOf } from "@/lib/history/tags";
import { useSettle } from "@/lib/motion";
import { providerLabel } from "@/lib/providers";
import { nameOf } from "@/lib/scaling";
import { STACK_KIND_LABELS } from "@/lib/stack-kinds";
import { toast } from "@/lib/toast";
import { AddDeploymentDialog } from "./AddDeploymentDialog";

type Save = (patch: Partial<SystemSettings>, said: string) => void;

/** Everything the system is made of, whatever it is written in and wherever it runs. */
export function DeploymentsScreen({ org, slug }: { org: string; slug: string }) {
  const base = `/${org}/p/${slug}`;
  const project = useProject(org, slug);
  const p = project.data;
  const system = useDeployments(p?.id);
  const save = useSaveDeployments(p?.id ?? "");
  const [adding, setAdding] = useState(false);
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [system.isSuccess]);
  const s = system.data;
  const canSet = p?.my_permissions.includes("project.settings.update") ?? false;
  const change: Save = (patch, said) => {
    if (!s) return;
    save.mutate(
      { settings: { ...s.settings, ...patch }, version: s.version },
      {
        onSuccess: () => {
          toast({ title: said, tone: "ok" });
        },
        onError: (e) => {
          toast({ title: e.message, tone: "err" });
          // Somebody else's change is what stands now.
          void system.refetch();
        },
      },
    );
  };
  const live = s?.deployments.filter((d) => d.role === "live") ?? [];
  const copies = s?.deployments.filter((d) => d.role === "copy") ?? [];
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        title="Deployments"
        lede={`Everything that makes up ${p?.name ?? slug}, whatever it's written in and wherever it runs, added up as one system.`}
        actions={
          p?.my_permissions.includes("scan.create") ? (
            <Button
              variant="primary"
              onClick={() => {
                setAdding(true);
              }}
            >
              Add a deployment
            </Button>
          ) : undefined
        }
      />
      <QueryState query={project.isError ? project : system} what="the deployments" rows={5}>
        {s && s.deployments.length ? (
          <>
            <section className="sheet" aria-label="The live system" data-settle>
              <Total system={s} live={live} />
              <ol>
                {live.map((d, i) => (
                  <Row
                    key={d.name}
                    d={d}
                    at={i}
                    live={live}
                    system={s}
                    save={canSet ? change : null}
                    busy={save.isPending}
                    linked={i > 0}
                    links={i < live.length - 1 || s.crossings.length > 0 || hasShared(s)}
                  />
                ))}
                {s.crossings.length ? (
                  <Between crossings={s.crossings} links={hasShared(s)} />
                ) : null}
                {hasShared(s) ? <Shared usd={s.shared_usd ?? 0} /> : null}
              </ol>
            </section>
            {copies.length ? (
              <section className="sheet mt-[18px]" aria-labelledby="copies-heading" data-settle>
                <div className="hx-tools">
                  <h2 id="copies-heading" className="font-semibold">
                    Copies
                  </h2>
                  <span className="text-caption text-ink-3">
                    Test and staging systems. Each has a total of its own, never added to the live
                    one.
                  </span>
                </div>
                <ul>
                  {copies.map((d) => (
                    <Row
                      key={d.name}
                      d={d}
                      at={null}
                      live={live}
                      system={s}
                      save={canSet ? change : null}
                      busy={save.isPending}
                    />
                  ))}
                </ul>
              </section>
            ) : null}
            <Overlaps system={s} live={live} save={canSet ? change : null} busy={save.isPending} />
          </>
        ) : (
          <section
            className="sheet flex flex-col items-start gap-4 px-8 py-10 sm:flex-row sm:items-center"
            data-settle
          >
            <EmptyMark />
            <div>
              <h2 className="text-h3 font-semibold">No deployments yet</h2>
              <p className="mt-1 max-w-[62ch] text-control text-ink-2">
                The first scan finds them: each folder with its own framework becomes one, and they
                are added up together.
              </p>
              <Link className="btn primary mt-4 no-underline" href={`${base}/scans?new=1`}>
                Send the first scan
              </Link>
            </div>
          </section>
        )}
      </QueryState>
      <AddDeploymentDialog base={base} open={adding} onOpenChange={setAdding} />
    </main>
  );
}

function Total({ system, live }: { system: SystemView; live: DeploymentView[] }) {
  const between = system.crossings.reduce((a, c) => a + (c.usd ?? 0), 0);
  const unpriced = live.filter((d) => d.usd === null).length;
  // A name needs room, so only a part with a good share of the bar carries its own.
  const all = live.reduce((a, d) => a + (d.usd ?? 0), 0);
  return (
    <div className="hx-total">
      <div>
        <span className="text-caption text-ink-3">The whole system</span>
        <b>
          {dollars(system.total_usd)}
          {system.total_usd === null ? null : <small> a month</small>}
        </b>
        {unpriced ? (
          <span className="text-caption text-warn">
            {plural(unpriced, "deployment")} not priced yet
          </span>
        ) : null}
      </div>
      <div className={cn("hx-parts", live.length > 12 && "many")} aria-hidden>
        {live.map((d, i) => (
          <i
            key={d.name}
            className={`p${String(Math.min(i, 3))}`}
            style={{ flexGrow: Math.max(d.usd ?? 0, 0.5), flexBasis: 0 }}
          >
            {(d.usd ?? 0) > all * 0.1 ? <span>{d.name}</span> : null}
          </i>
        ))}
        {between ? <i className="between" style={{ flexGrow: between, flexBasis: 0 }} /> : null}
      </div>
    </div>
  );
}

function placeOf(d: DeploymentView): string {
  const cloud = listed(d.providers.map(providerLabel));
  const service = serviceOf(d);
  if (!service) return cloud;
  return d.platform === "self_managed" ? `${cloud}, self-managed` : `${service} on ${cloud}`;
}

function Row({
  d,
  at,
  live,
  system,
  save,
  busy,
  linked = false,
  links = false,
}: {
  d: DeploymentView;
  /** Its place in the order; null for a copy. */
  at: number | null;
  live: DeploymentView[];
  system: SystemView;
  save: Save | null;
  busy: boolean;
  linked?: boolean;
  links?: boolean;
}) {
  const from = new Map<string, string[]>();
  for (const u of d.uses) from.set(u.deployment, [...(from.get(u.deployment) ?? []), u.label]);
  return (
    <li className={cn("hx-dep", linked && "linked", links && "links")}>
      <span className={cn("hx-ord", at === null && "copy dashed")} aria-hidden>
        {at === null ? <Copy size={13} /> : at + 1}
      </span>
      <div className="min-w-0">
        <div className="hd">
          <b className="font-mono font-semibold">{d.name}</b>
          <Tag>{STACK_KIND_LABELS[d.framework]}</Tag>
          <span className="text-control text-ink-2">{placeOf(d)}</span>
          {d.kept_from ? (
            <Tag
              tone="dashed"
              title="It could not be read in the latest scan, so its last good version stands in"
            >
              from an earlier scan
            </Tag>
          ) : null}
        </div>
        <p className="hx-sub mt-1">
          <code>{d.root || "."}</code>, {plural(d.resources, "resource")}
          {d.copy_of ? `, a copy of ${d.copy_of}` : ""}
        </p>
        <RackList scales={d.scaling ?? []} labels={nameOf} most={4} />
      </div>
      <div className="uses">
        {from.size ? (
          [...from].map(([name, labels]) => (
            <div key={name}>
              <span className="block text-caption text-ink-3">Takes from {name}</span>
              <span className="mt-1 flex flex-wrap gap-1">
                {labels.map((l) => (
                  <Tag key={l} tone="name">
                    {l}
                  </Tag>
                ))}
              </span>
            </div>
          ))
        ) : (
          <span className="text-caption text-ink-3">
            {at === null
              ? "Not part of the live total"
              : live.some((x) => x.uses.some((u) => u.deployment === d.name))
                ? "Others build on this"
                : "Stands by itself"}
          </span>
        )}
      </div>
      <div className="hx-figure">
        <b>{dollars(d.usd)}</b>
        <span className="text-caption text-ink-3">{d.usd === null ? "yet" : "a month"}</span>
      </div>
      <div className="acts">
        {save ? (
          <RowMenu d={d} at={at} live={live} system={system} save={save} busy={busy} />
        ) : null}
      </div>
    </li>
  );
}

function RowMenu({
  d,
  at,
  live,
  system,
  save,
  busy,
}: {
  d: DeploymentView;
  at: number | null;
  live: DeploymentView[];
  system: SystemView;
  save: Save;
  busy: boolean;
}) {
  const { settings } = system;
  const move = (by: number) => {
    if (at === null) return;
    const names = live.map((x) => x.name);
    names.splice(at, 1);
    names.splice(at + by, 0, d.name);
    save({ order: names }, `${d.name} is deployed ${by < 0 ? "earlier" : "later"} now`);
  };
  const cluster = d.cluster ?? d.platform ?? "";
  return (
    <Menu>
      <MenuTrigger asChild>
        <button
          type="button"
          className="icon-btn"
          disabled={busy}
          aria-label={`More for ${d.name}`}
        >
          <Ellipsis aria-hidden size={16} />
        </button>
      </MenuTrigger>
      <MenuContent align="end">
        {at !== null && at > 0 ? (
          <MenuItem
            onSelect={() => {
              move(-1);
            }}
          >
            <ChevronUp aria-hidden size={14} /> Deployed earlier
          </MenuItem>
        ) : null}
        {at !== null && at < live.length - 1 ? (
          <MenuItem
            onSelect={() => {
              move(1);
            }}
          >
            <ChevronDown aria-hidden size={14} /> Deployed later
          </MenuItem>
        ) : null}
        {d.role === "live" ? (
          live.length > 1 ? (
            <MenuItem
              onSelect={() => {
                save(
                  { roles: { ...settings.roles, [d.name]: "copy" } },
                  `${d.name} is a copy now, with a total of its own`,
                );
              }}
            >
              <Copy aria-hidden size={14} /> It&apos;s a test or staging copy
            </MenuItem>
          ) : null
        ) : (
          <>
            <MenuItem
              onSelect={() => {
                save(
                  { roles: { ...settings.roles, [d.name]: "live" } },
                  `${d.name} is part of the live system now`,
                );
              }}
            >
              <Radio aria-hidden size={14} /> It&apos;s part of the live system
            </MenuItem>
            <MenuSeparator />
            <MenuLabel>A copy of</MenuLabel>
            <MenuRadioGroup
              value={d.copy_of ?? ""}
              onValueChange={(v) => {
                const rest = Object.fromEntries(
                  Object.entries(settings.copy_of).filter(([k]) => k !== d.name),
                );
                save(
                  { copy_of: v ? { ...rest, [d.name]: v } : rest },
                  `${d.name} is a copy of ${v || "the whole system"}`,
                );
              }}
            >
              <MenuRadioItem value="">the whole system</MenuRadioItem>
              {live.map((x) => (
                <MenuRadioItem key={x.name} value={x.name}>
                  {x.name}
                </MenuRadioItem>
              ))}
            </MenuRadioGroup>
          </>
        )}
        {d.framework === "kubernetes" ? (
          <>
            <MenuSeparator />
            <MenuLabel>
              <Server aria-hidden size={12} className="mr-1.5 inline" />
              Runs on
            </MenuLabel>
            <MenuRadioGroup
              value={cluster}
              onValueChange={(v) => {
                save(
                  { clusters: { ...settings.clusters, [d.name]: v } },
                  `${d.name} runs on ${(SERVICES as Record<string, string>)[v] ?? v}`,
                );
              }}
            >
              {Object.entries(SERVICES).map(([id, name]) => (
                <MenuRadioItem key={id} value={id}>
                  {name}
                </MenuRadioItem>
              ))}
              {d.cluster && !(d.cluster in SERVICES) ? (
                <MenuRadioItem value={d.cluster}>{d.cluster}</MenuRadioItem>
              ) : null}
            </MenuRadioGroup>
          </>
        ) : null}
      </MenuContent>
    </Menu>
  );
}

/** "AWS to Azure, 484 GB out and 145 GB back, adds 6 ms", one per pair of clouds. */
export function crossingWords(crossings: Crossing[]): string[] {
  const done = new Set<Crossing>();
  return crossings.flatMap((c) => {
    if (done.has(c)) return [];
    done.add(c);
    const back = crossings.find((x) => x.source === c.target && x.target === c.source);
    if (back) done.add(back);
    const gb = (n: number) => `${n < 1 ? "under 1" : whole(n)} GB`;
    return [
      `${providerLabel(c.source)} to ${providerLabel(c.target)}, ${gb(c.gb_month)}${back ? ` out and ${gb(back.gb_month)} back` : ""}${c.delay_ms === null ? "" : `, adds ${String(Math.round(c.delay_ms))} ms`}`,
    ];
  });
}

/** Under half a cent there is nothing to say. */
const hasShared = (s: SystemView): boolean => Math.abs(s.shared_usd ?? 0) >= 0.005;

/** What no single deployment pays for or saves, so that the rows add up to the total. */
function Shared({ usd }: { usd: number }) {
  return (
    <li className="hx-dep linked">
      <span className="hx-ord dashed" aria-hidden>
        <Sigma size={13} />
      </span>
      <div className="min-w-0">
        <div className="hd">
          <b className="font-semibold">Shared by all of them</b>
        </div>
        <p className="hx-sub mt-1">
          {usd < 0
            ? "What the clouds give for free, counted once for the whole account."
            : "Charges for the whole account."}
        </p>
      </div>
      <div className="uses" />
      <div className="hx-figure">
        <b>{dollars(usd)}</b>
        <span className="text-caption text-ink-3">a month</span>
      </div>
      <span className="acts" />
    </li>
  );
}

function Between({ crossings, links }: { crossings: Crossing[]; links: boolean }) {
  const missing = crossings.some((c) => c.usd === null);
  const usd = crossings.reduce((a, c) => a + (c.usd ?? 0), 0);
  return (
    <li className={cn("hx-dep linked", links && "links")}>
      <span className="hx-ord dashed" aria-hidden>
        <ArrowLeftRight size={13} />
      </span>
      <div className="min-w-0">
        <div className="hd">
          <b className="font-semibold">Between clouds</b>
        </div>
        <p className="hx-sub mt-1">{crossingWords(crossings).join(". ")}.</p>
      </div>
      <div className="uses text-caption text-ink-3">
        Both clouds&apos; prices for data leaving them
      </div>
      <div className="hx-figure">
        <b>{missing && !usd ? "not priced" : dollars(usd)}</b>
        <span className="text-caption text-ink-3">
          {missing ? "a price is missing" : "a month"}
        </span>
      </div>
      <span className="acts" />
    </li>
  );
}

function Overlaps({
  system,
  live,
  save,
  busy,
}: {
  system: SystemView;
  live: DeploymentView[];
  save: Save | null;
  busy: boolean;
}) {
  const { overlaps, settings } = system;
  const open = overlaps.filter((o) => !o.decided).length;
  // Settled as two things: no overlap any more, so only the setting remembers it.
  const apart = Object.entries(settings.owners).filter(([, v]) => v === BOTH);
  const links = live.flatMap((d) => d.uses.map((u) => ({ ...u, by: d.name })));
  const shared = new Map<string, Set<string>>();
  for (const l of links) shared.set(l.label, (shared.get(l.label) ?? new Set()).add(l.by));
  const own = (address: string, owner: string | null, said: string) => {
    const rest = Object.fromEntries(Object.entries(settings.owners).filter(([k]) => k !== address));
    save?.({ owners: owner ? { ...rest, [address]: owner } : rest }, said);
  };
  return (
    <section className="sheet mt-[18px]" aria-labelledby="overlap-heading" data-settle>
      <div className="hx-tools">
        <h2 id="overlap-heading" className="font-semibold">
          Where they overlap
        </h2>
        <span className="text-caption text-ink-3">Settled once, remembered for every scan</span>
      </div>
      {open ? (
        <Note tone="warn" className="mx-5 my-4">
          {plural(open, "overlap is", "overlaps are")} not settled. Until then the first deployment
          that declares it counts.
        </Note>
      ) : null}
      {overlaps.map((o) => (
        <OverlapRow
          key={o.address}
          o={o}
          disabled={!save || busy}
          onOwn={(owner) => {
            own(
              o.address,
              owner,
              owner === BOTH ? `${o.label} counts as two things` : `${owner} owns ${o.label}`,
            );
          }}
        />
      ))}
      {apart.map(([address]) => (
        <div key={address} className="hx-overlap">
          <div>
            <b className="font-mono text-control font-semibold break-all">{address}</b>
            <p className="text-ink-2">You said these are two different things, so both count.</p>
          </div>
          <div>
            <Button
              size="sm"
              disabled={!save || busy}
              onClick={() => {
                own(address, null, "Counted once again");
              }}
            >
              It is one thing after all
            </Button>
          </div>
        </div>
      ))}
      <div className="hx-overlap">
        <div>
          <b className="font-semibold">
            {links.length
              ? `${plural(links.length, "link")} found ${links.length === 1 ? "by itself" : "by themselves"}`
              : "No links between deployments"}
          </b>
          <p className="text-ink-2">
            {links.length
              ? "Matched by name, ID and stack export."
              : "Nothing in one refers to anything in another."}
          </p>
        </div>
        <p className="text-control text-ink-2">
          {[...shared].map(([label, by]) => (
            <span key={label}>
              {listed([...by])} {by.size === 1 ? "uses" : "use"} <b className="text-ink">{label}</b>
              .{" "}
            </span>
          ))}
        </p>
      </div>
      <p className="hx-foot">
        Nothing is counted twice. What two deployments both declare is priced once, in the one that
        owns it.
      </p>
    </section>
  );
}

/** Names longer than this together do not fit side by side, so they become a list to pick from. */
const MOST_LETTERS = 32;

function OverlapRow({
  o,
  disabled,
  onOwn,
}: {
  o: Overlap;
  disabled: boolean;
  onOwn: (owner: string) => void;
}) {
  const names = [...new Set(o.choices.map((c) => c.deployment))];
  const say = (owner: string) => (owner === BOTH ? "Two things" : `${owner} owns it`);
  const reason = o.reason ? o.reason.charAt(0).toUpperCase() + o.reason.slice(1) : "";
  return (
    <div className="hx-overlap">
      <div>
        <b className="font-semibold">{o.label}</b>
        <p className="text-ink-2">
          {listed(names)} declare it. {reason}
          {reason && !reason.endsWith(".") ? "." : ""}
        </p>
      </div>
      <div>
        {names.join("").length > MOST_LETTERS ? (
          <Select
            compact
            aria-label={`Who owns ${o.label}`}
            disabled={disabled}
            value={o.owner}
            onChange={(e) => {
              onOwn(e.target.value);
            }}
          >
            {[...names, BOTH].map((n) => (
              <option key={n} value={n}>
                {say(n)}
              </option>
            ))}
          </Select>
        ) : (
          <div className="seg" role="group" aria-label={`Who owns ${o.label}`}>
            {[...names, BOTH].map((n) => (
              <button
                key={n}
                type="button"
                disabled={disabled}
                aria-pressed={o.owner === n}
                onClick={() => {
                  onOwn(n);
                }}
              >
                {say(n)}
              </button>
            ))}
          </div>
        )}
        <p className="mt-2 text-caption text-ink-3">
          {`Counted once, in ${o.owner}${o.usd === null ? "" : `: ${dollars(o.usd)} a month`}.${o.decided ? "" : " Nobody chose this yet."}`}
        </p>
      </div>
    </div>
  );
}
