"use client";

import { BookOpen, Ellipsis, KeyRound, Pencil, Plus, Send, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from "@/components/ui/Menu";
import { Note } from "@/components/ui/Note";
import { PageHead } from "@/components/ui/PageHead";
import { EmptyMark, QueryState } from "@/components/ui/QueryState";
import { Switch } from "@/components/ui/Switch";
import { CHANNELS, deliveryWords, kindOf, limitWords } from "@/lib/alerts";
import type { Alert, AlertChannel, AlertDelivery, AlertRule } from "@/lib/api/alerts-source";
import {
  useAlertHistory,
  useAlerts,
  useDeleteChannel,
  useDeleteRule,
  usePatchChannel,
  usePatchRule,
  useTestChannel,
} from "@/lib/api/hooks/alerts";
import { useProject } from "@/lib/api/hooks/projects";
import { ago, shortDate } from "@/lib/format";
import { useSettle } from "@/lib/motion";
import { now } from "@/lib/now";
import { toast } from "@/lib/toast";
import { ChannelDialog, SigningKey } from "./ChannelDialog";
import { RuleDialog } from "./RuleDialog";

type Asked =
  | { what: "rule"; rule: AlertRule | null }
  | { what: "channel"; channel: AlertChannel | null }
  | { what: "key"; name: string; value: string }
  | null;

const failed = (e: Error) => {
  toast({ title: e.message, tone: "err" });
};

/** What a project watches, where it says so, and what it said. */
export function AlertsScreen({ org, slug }: { org: string; slug: string }) {
  const base = `/${org}/p/${slug}`;
  const project = useProject(org, slug);
  const id = project.data?.id;
  const alerts = useAlerts(id);
  const [asked, setAsked] = useState<Asked>(null);
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [alerts.isSuccess]);
  const a = alerts.data;
  const close = () => {
    setAsked(null);
  };
  const nowhere = a?.can_change && a.rules.length > 0 && !a.channels?.some((c) => c.enabled);
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        title="Alerts"
        lede="Hear of it when the price or the load moves further than you want."
        actions={
          <a
            href="https://morpheuslord.github.io/stackweight/getting-started/alerts/"
            className="btn no-underline"
            rel="noreferrer"
            target="_blank"
          >
            <BookOpen aria-hidden size={14} /> Alerts docs
          </a>
        }
      />
      <QueryState query={project.isError ? project : alerts} what="the alerts" rows={5}>
        {a && id ? (
          <div className="flex flex-col gap-[18px]">
            {nowhere ? (
              <Note tone="warn">Nobody hears of these alerts yet. Add a place they go to.</Note>
            ) : null}
            <Rules
              projectId={id}
              rules={a.rules}
              canChange={a.can_change}
              onAsk={(rule) => {
                setAsked({ what: "rule", rule });
              }}
            />
            {a.channels ? (
              <Channels
                projectId={id}
                channels={a.channels}
                onAsk={(channel) => {
                  setAsked({ what: "channel", channel });
                }}
                onKey={(name, value) => {
                  setAsked({ what: "key", name, value });
                }}
              />
            ) : null}
            <Raised projectId={id} base={base} />
          </div>
        ) : null}
      </QueryState>
      {id && asked?.what === "rule" ? (
        <RuleDialog projectId={id} rule={asked.rule} onClose={close} />
      ) : null}
      {id && asked?.what === "channel" ? (
        <ChannelDialog
          projectId={id}
          channel={asked.channel}
          mail={a?.mail ?? false}
          onClose={close}
        />
      ) : null}
      {asked?.what === "key" ? (
        <Dialog
          open
          onOpenChange={(o) => {
            if (!o) close();
          }}
        >
          <DialogContent
            title={`A new key for ${asked.name}`}
            description="The old one has stopped working."
          >
            <div className="flex flex-col gap-4">
              <SigningKey value={asked.value} />
              <Button variant="primary" className="self-end" onClick={close}>
                Done
              </Button>
            </div>
          </DialogContent>
        </Dialog>
      ) : null}
    </main>
  );
}

function SheetHead({
  id,
  title,
  about,
  children,
}: {
  id: string;
  title: string;
  about: string;
  children?: React.ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-[18px] py-3.5">
      <h2 id={id} className="text-h3 font-semibold">
        {title}
      </h2>
      <p className="min-w-0 flex-1 basis-60 text-caption text-ink-3">{about}</p>
      {children}
    </header>
  );
}

const ROW =
  "flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-[18px] py-3 last:border-b-0";

function Rules({
  projectId,
  rules,
  canChange,
  onAsk,
}: {
  projectId: string;
  rules: AlertRule[];
  canChange: boolean;
  onAsk: (rule: AlertRule | null) => void;
}) {
  const patch = usePatchRule(projectId);
  const remove = useDeleteRule(projectId);
  return (
    <section className="sheet" aria-labelledby="rules-heading" data-settle>
      <SheetHead
        id="rules-heading"
        title="What to watch"
        about="Said once when it begins and once when it is over."
      >
        {canChange ? (
          <Button
            size="sm"
            variant="primary"
            onClick={() => {
              onAsk(null);
            }}
          >
            <Plus aria-hidden size={13} /> New alert
          </Button>
        ) : null}
      </SheetHead>
      {rules.length ? (
        <ul>
          {rules.map((r) => {
            const title = kindOf(r.kind).title;
            return (
              <li key={r.id} className={ROW}>
                <div className="min-w-0 flex-1 basis-56">
                  <p className="font-medium">{title}</p>
                  <p className="text-caption text-ink-3">{limitWords(r)}</p>
                  {r.open_title ? (
                    <p className="mt-1 text-control break-words">{r.open_title}</p>
                  ) : null}
                </div>
                {!r.enabled ? (
                  <Badge dashed>off</Badge>
                ) : r.open_since ? (
                  <Badge tone="high" dot>
                    since {shortDate(r.open_since)}
                  </Badge>
                ) : (
                  <Badge tone="low" dot>
                    all well
                  </Badge>
                )}
                {canChange ? (
                  <span className="flex items-center gap-2">
                    <Switch
                      label={`${title}, ${limitWords(r)}`}
                      hideLabel
                      checked={r.enabled}
                      disabled={patch.isPending}
                      onChange={(enabled) => {
                        patch.mutate({ id: r.id, patch: { enabled } }, { onError: failed });
                      }}
                    />
                    <Menu>
                      <MenuTrigger className="icon-btn" aria-label={`Change ${title}`}>
                        <Ellipsis aria-hidden size={16} />
                      </MenuTrigger>
                      <MenuContent align="end">
                        {kindOf(r.kind).unit ? (
                          <MenuItem
                            onSelect={() => {
                              onAsk(r);
                            }}
                          >
                            <Pencil aria-hidden size={14} /> Change the limit
                          </MenuItem>
                        ) : null}
                        <MenuItem
                          danger
                          onSelect={() => {
                            remove.mutate(r.id, { onError: failed });
                          }}
                        >
                          <Trash2 aria-hidden size={14} /> Remove
                        </MenuItem>
                      </MenuContent>
                    </Menu>
                  </span>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : (
        <Empty>
          {canChange
            ? "Nothing is watched yet. A budget is a good first alert."
            : "Nothing is watched yet. A maintainer of the project can set alerts up."}
        </Empty>
      )}
    </section>
  );
}

function Channels({
  projectId,
  channels,
  onAsk,
  onKey,
}: {
  projectId: string;
  channels: AlertChannel[];
  onAsk: (channel: AlertChannel | null) => void;
  onKey: (name: string, value: string) => void;
}) {
  const patch = usePatchChannel(projectId);
  const remove = useDeleteChannel(projectId);
  const test = useTestChannel(projectId);
  const [tested, setTested] = useState<{ id: string; rows: AlertDelivery[] } | null>(null);
  return (
    <section className="sheet" aria-labelledby="channels-heading" data-settle>
      <SheetHead
        id="channels-heading"
        title="Where they go"
        about="Every alert goes to each of these."
      >
        <Button
          size="sm"
          onClick={() => {
            onAsk(null);
          }}
        >
          <Plus aria-hidden size={13} /> Add a place
        </Button>
      </SheetHead>
      {channels.length ? (
        <ul>
          {channels.map((c) => {
            const bad = tested?.id === c.id ? tested.rows.filter((d) => d.status !== "sent") : null;
            return (
              <li key={c.id} className={ROW}>
                <div className="min-w-0 flex-1 basis-56">
                  <p className="font-medium break-words">{c.name}</p>
                  <p className="text-caption break-words text-ink-3">
                    {CHANNELS[c.kind].title}, {c.kind === "email" ? c.emails.join(", ") : c.host}
                  </p>
                </div>
                {c.enabled ? null : <Badge dashed>off</Badge>}
                <Button
                  size="sm"
                  pending={test.isPending && test.variables === c.id}
                  onClick={() => {
                    setTested(null);
                    test.mutate(c.id, {
                      onSuccess: (rows) => {
                        setTested({ id: c.id, rows });
                      },
                      onError: failed,
                    });
                  }}
                >
                  <Send aria-hidden size={13} /> Send a test
                </Button>
                <span className="flex items-center gap-2">
                  <Switch
                    label={`Send to ${c.name}`}
                    hideLabel
                    checked={c.enabled}
                    disabled={patch.isPending}
                    onChange={(enabled) => {
                      patch.mutate({ id: c.id, patch: { enabled } }, { onError: failed });
                    }}
                  />
                  <Menu>
                    <MenuTrigger className="icon-btn" aria-label={`Change ${c.name}`}>
                      <Ellipsis aria-hidden size={16} />
                    </MenuTrigger>
                    <MenuContent align="end">
                      <MenuItem
                        onSelect={() => {
                          onAsk(c);
                        }}
                      >
                        <Pencil aria-hidden size={14} /> Change
                      </MenuItem>
                      {c.kind === "webhook" ? (
                        <MenuItem
                          onSelect={() => {
                            patch.mutate(
                              { id: c.id, patch: { new_signing_key: true } },
                              {
                                onSuccess: (s) => {
                                  if (s.signing_key) onKey(c.name, s.signing_key);
                                },
                                onError: failed,
                              },
                            );
                          }}
                        >
                          <KeyRound aria-hidden size={14} /> New signing key
                        </MenuItem>
                      ) : null}
                      <MenuSeparator />
                      <MenuItem
                        danger
                        onSelect={() => {
                          remove.mutate(c.id, { onError: failed });
                        }}
                      >
                        <Trash2 aria-hidden size={14} /> Remove
                      </MenuItem>
                    </MenuContent>
                  </Menu>
                </span>
                {bad ? (
                  <div className="basis-full">
                    {bad.length ? (
                      <Note tone="err" role="alert">
                        {bad.map((d) => (
                          <p key={d.id} className="break-words">
                            Not sent to {d.receiver}. {d.error}
                          </p>
                        ))}
                      </Note>
                    ) : (
                      <Note tone="ok" role="status">
                        The test was sent{c.kind === "email" ? ". Check the inbox, and spam" : ""}.
                      </Note>
                    )}
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : (
        <Empty>No place yet. Alerts are still listed below.</Empty>
      )}
    </section>
  );
}

function Raised({ projectId, base }: { projectId: string; base: string }) {
  const history = useAlertHistory(projectId);
  const list = history.data?.pages.flatMap((p) => p.alerts) ?? [];
  return (
    <section className="sheet" aria-labelledby="raised-heading" data-settle>
      <SheetHead
        id="raised-heading"
        title="History"
        about="What was raised, and how each message went."
      />
      <QueryState query={history} what="the history" rows={3}>
        {list.length ? (
          <ul>
            {list.map((a) => (
              <RaisedRow key={a.id} alert={a} base={base} />
            ))}
          </ul>
        ) : (
          <Empty>Nothing has been raised.</Empty>
        )}
        {history.hasNextPage ? (
          <div className="border-t border-line px-[18px] py-3">
            <Button
              size="sm"
              pending={history.isFetchingNextPage}
              onClick={() => {
                void history.fetchNextPage();
              }}
            >
              Show older ones
            </Button>
          </div>
        ) : null}
      </QueryState>
    </section>
  );
}

function RaisedRow({ alert: a, base }: { alert: Alert; base: string }) {
  return (
    <li className="border-b border-line px-[18px] py-3.5 last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <p className="min-w-0 flex-1 basis-60 font-medium break-words">{a.title}</p>
        {a.closed_at ? <Badge>over</Badge> : <Badge tone="high">open</Badge>}
        <span className="text-caption text-ink-3">
          <time dateTime={a.opened_at}>{ago(a.opened_at, now())}</time>
        </span>
      </div>
      {a.detail ? (
        <p className="mt-1 max-w-[80ch] text-control break-words text-ink-2">{a.detail}</p>
      ) : null}
      {a.ending ? (
        <p className="mt-1 max-w-[80ch] text-control break-words text-ink-2">
          Over{a.closed_at ? ` on ${shortDate(a.closed_at)}` : ""}: {a.ending}
        </p>
      ) : null}
      <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-caption">
        {a.scan_id ? (
          <Link className="link" href={`${base}/scans/${a.scan_id}`}>
            Scan {a.scan_number}
          </Link>
        ) : null}
        {a.deliveries?.length ? <Messages rows={a.deliveries} /> : null}
      </div>
    </li>
  );
}

function Messages({ rows }: { rows: AlertDelivery[] }) {
  const sent = rows.filter((d) => d.status === "sent").length;
  return (
    <details className="min-w-0 flex-1">
      <summary className="cursor-pointer text-ink-2">
        {sent} of {rows.length} {rows.length === 1 ? "message" : "messages"} sent
      </summary>
      <ul className="mt-2 flex flex-col gap-1.5">
        {rows.map((d) => {
          const w = deliveryWords(d);
          return (
            <li key={d.id} className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
              <Badge tone={w.tone}>{w.text}</Badge>
              <span className="min-w-0 break-words">
                {d.channel}, {d.receiver}
                {d.moment === "closed" ? ", that it is over" : ""}
              </span>
              <span className="text-ink-3">
                {d.sent_at ? ago(d.sent_at, now()) : (d.error ?? "")}
                {d.status === "pending" && d.attempts > 0
                  ? ` Tried ${String(d.attempts)} ${d.attempts === 1 ? "time" : "times"}.`
                  : ""}
              </span>
            </li>
          );
        })}
      </ul>
    </details>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-4 px-6 py-7">
      <EmptyMark />
      <p className="text-ink-2">{children}</p>
    </div>
  );
}
