"use client";

import { Ellipsis, GitMerge, Lock, Pencil, RotateCcw, Trash2, XCircle } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from "@/components/ui/Menu";
import { PageHead } from "@/components/ui/PageHead";
import { EmptyMark, QueryState } from "@/components/ui/QueryState";
import { useBranches, useHistoryChart, useUpdateBranch } from "@/lib/api/hooks/history";
import { useProject, useScans } from "@/lib/api/hooks/projects";
import type { Branch } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { day, dollars, plural, users } from "@/lib/history/format";
import { useSettle } from "@/lib/motion";
import { STACK_KIND_LABELS } from "@/lib/stack-kinds";
import { toast } from "@/lib/toast";
import { DeleteBranchDialog, RenameBranchDialog } from "./BranchDialogs";
import { MergeDialog } from "./MergeDialog";
import { NewBranchDialog } from "./NewBranchDialog";
import { Delta, Tag } from "./parts";

type Asked = { what: "new" } | { what: "merge" | "rename" | "delete"; branch: Branch };

/** Every branch with its price and load against main, and what can be done with it. */
export function BranchesScreen({ org, slug }: { org: string; slug: string }) {
  const base = `/${org}/p/${slug}`;
  const router = useRouter();
  const project = useProject(org, slug);
  const p = project.data;
  const branches = useBranches(p?.id);
  const scans = useScans(p?.id);
  const load = useHistoryChart(p?.id, "load");
  const [asked, setAsked] = useState<Asked | null>(null);
  const list = branches.data ?? [];
  const main = list.find((b) => b.protected) ?? list[0];
  const others = list.filter((b) => b !== main);
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const first = a || others[0]?.name || main?.name || "";
  const second = b || others[1]?.name || main?.name || "";
  const canEdit = p?.my_permissions.includes("history.write") ?? false;
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [branches.isSuccess]);
  const close = () => {
    setAsked(null);
  };
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        title="Branches"
        lede="Try a change, or a whole other framework, without touching main."
        actions={
          <>
            <Link className="btn no-underline" href={`${base}/scans`}>
              History
            </Link>
            {canEdit && list.length ? (
              <Button
                variant="primary"
                onClick={() => {
                  setAsked({ what: "new" });
                }}
              >
                New branch
              </Button>
            ) : null}
          </>
        }
      />
      <QueryState query={project.isError ? project : branches} what="the branches" rows={4}>
        {list.length ? (
          <section className="sheet" aria-label="All branches" data-settle>
            <ul>
              {list.map((x) => (
                <BranchRow
                  key={x.id}
                  base={base}
                  projectId={p?.id ?? ""}
                  branch={x}
                  main={main}
                  needs={load.data?.needs ?? null}
                  canEdit={canEdit}
                  onAsk={(what) => {
                    setAsked({ what, branch: x });
                  }}
                />
              ))}
            </ul>
            {others.length ? (
              <form
                className="hx-pair"
                onSubmit={(e) => {
                  e.preventDefault();
                  router.push(
                    `${base}/compare?from=${encodeURIComponent(first)}&to=${encodeURIComponent(second)}`,
                  );
                }}
              >
                <span>Compare</span>
                <Pick label="First branch" value={first} list={list} onChange={setA} />
                <span>with</span>
                <Pick label="Second branch" value={second} list={list} onChange={setB} />
                <Button type="submit" disabled={first === second}>
                  Compare
                </Button>
              </form>
            ) : (
              <p className="hx-foot">
                Start a branch to try something. Its scans leave {main?.name ?? "main"} as it is
                until you merge.
              </p>
            )}
          </section>
        ) : (
          <section className="sheet flex items-center gap-4 px-8 py-10">
            <EmptyMark />
            <p className="text-ink-2">The first scan starts the branch main.</p>
          </section>
        )}
        <div className="hx-two">
          <section className="sheet hx-pad" data-settle>
            <h2>When you need a branch</h2>
            <ol className="hx-ways">
              <li>
                <span>
                  <b>Changing a deployment&apos;s framework:</b> yes. If base turns from Terraform
                  into CDK, the scan stops and offers a branch.
                </span>
              </li>
              <li>
                <span>
                  <b>Adding a deployment:</b> no. CloudFormation next to Terraform is simply one
                  more{" "}
                  <Link className="link" href={`${base}/deployments`}>
                    deployment
                  </Link>
                  .
                </span>
              </li>
              <li>
                <span>
                  <b>Trying something:</b> up to you. Compare it with any branch, then merge it.
                </span>
              </li>
            </ol>
          </section>
          <section className="sheet hx-pad" data-settle>
            <h2>Picked up by itself</h2>
            <p className="flex flex-wrap gap-1.5">
              {FRAMEWORKS.map((x) => (
                <Tag key={x}>{x}</Tag>
              ))}
            </p>
            <p className="mt-3.5 text-control text-ink-2">
              Stackweight reads which framework a folder uses, so there is nothing to choose. A
              project that holds several of them keeps one deployment for each, added up as one
              system.
            </p>
          </section>
        </div>
      </QueryState>
      {asked?.what === "new" && p ? (
        <NewBranchDialog
          projectId={p.id}
          scans={scans.data ?? []}
          from={main?.head ?? undefined}
          onClose={close}
        />
      ) : null}
      {asked?.what === "merge" && p ? (
        <MergeDialog
          base={base}
          projectId={p.id}
          branches={list.filter((x) => x.state !== "closed")}
          from={asked.branch.name}
          into={main?.name ?? "main"}
          onClose={close}
        />
      ) : null}
      {asked?.what === "rename" && p ? (
        <RenameBranchDialog
          projectId={p.id}
          branch={asked.branch}
          taken={list.map((x) => x.name)}
          onClose={close}
        />
      ) : null}
      {asked?.what === "delete" && p ? (
        <DeleteBranchDialog projectId={p.id} branch={asked.branch} onClose={close} />
      ) : null}
    </main>
  );
}

function Pick({
  label,
  value,
  list,
  onChange,
}: {
  label: string;
  value: string;
  list: Branch[];
  onChange: (name: string) => void;
}) {
  return (
    <Select
      aria-label={label}
      value={value}
      onChange={(e) => {
        onChange(e.target.value);
      }}
    >
      {list.map((x) => (
        <option key={x.id}>{x.name}</option>
      ))}
    </Select>
  );
}

const FRAMEWORKS = Object.entries(STACK_KIND_LABELS)
  .filter(([kind]) => kind !== "mixed")
  .map(([, label]) => label);

/** "2 scans since #14, 5 behind main": how far a branch and main have moved apart. */
export function apart(b: Branch, main: string): string {
  const since = b.from_number ? ` since #${String(b.from_number)}` : "";
  const ahead =
    b.ahead === b.scans
      ? ""
      : `, ${b.ahead ? `${String(b.ahead)} ahead of` : "none ahead of"} ${main}`;
  return `${plural(b.scans, "scan")}${since}${ahead}${b.behind ? `, ${String(b.behind)} behind ${main}` : ""}`;
}

/** The deployments a branch names on its row; the rest are counted. */
const MOST_TAGS = 4;

function BranchRow({
  base,
  projectId,
  branch: b,
  main,
  needs,
  canEdit,
  onAsk,
}: {
  base: string;
  projectId: string;
  branch: Branch;
  main: Branch | undefined;
  needs: number | null;
  canEdit: boolean;
  onAsk: (what: "merge" | "rename" | "delete") => void;
}) {
  const update = useUpdateBranch(projectId);
  const isMain = b === main;
  const head = b.head;
  const live = (head?.deployments ?? []).filter((d) => d.role === "live");
  const total = head?.monthly ?? null;
  // A total without some of its parts is never shown as if it were whole.
  const missing = total === null ? 0 : (head?.unpriced ?? 0);
  const short = needs !== null && b.holds_users !== null && b.holds_users < needs;
  const setState = (state: "open" | "closed") => {
    update.mutate(
      { id: b.id, state },
      {
        onSuccess: () => {
          toast({
            title: `${b.name} is ${state === "open" ? "open again" : "closed"}`,
            tone: "ok",
          });
        },
        onError: (e) => {
          toast({ title: e.message, tone: "err" });
        },
      },
    );
  };
  return (
    <li className={cn("hx-branch", b.state === "closed" && "text-ink-3")}>
      <div className="min-w-0">
        <div className="hd">
          <Link
            className="font-mono font-semibold text-ink no-underline hover:underline"
            href={`${base}/scans?branch=${encodeURIComponent(b.name)}`}
          >
            {b.name}
          </Link>
          {b.protected ? (
            <Lock aria-label="Protected" role="img" size={13} className="text-ink-3" />
          ) : null}
          {live.slice(0, live.length > MOST_TAGS + 1 ? MOST_TAGS : undefined).map((d) => {
            const text = `${d.name}: ${STACK_KIND_LABELS[d.framework]}`;
            return (
              <Tag key={d.name} title={text}>
                {text}
              </Tag>
            );
          })}
          {live.length > MOST_TAGS + 1 ? (
            <span className="text-caption text-ink-3">and {live.length - MOST_TAGS} more</span>
          ) : null}
          {b.state === "merged" ? (
            <span className="text-caption text-ink-3">
              merged{b.merged_number ? ` in scan #${String(b.merged_number)}` : ""}
            </span>
          ) : b.state === "closed" ? (
            <span className="text-caption text-ink-3">closed</span>
          ) : null}
        </div>
        <p className="hx-sub mt-1">
          {isMain
            ? plural(b.scans, "scan")
            : b.state === "open"
              ? apart(b, main?.name ?? "main")
              : `${plural(b.scans, "scan")}${b.from_number ? ` since #${String(b.from_number)}` : ""}`}
          {head ? `. Last by ${head.author.name || "nobody"} on ${day(head.created_at)}` : ""}
        </p>
      </div>
      <div className="hx-figure">
        <b>{total === null ? "not priced" : dollars(total)}</b>
        <span className="text-caption text-ink-3">
          {isMain ? (
            "a month"
          ) : (
            <>
              <Delta value={b.delta_usd} /> against {main?.name ?? "main"}
            </>
          )}
        </span>
        {missing ? (
          <span className="text-caption text-ink-3">{plural(missing, "item")} not priced</span>
        ) : null}
      </div>
      <div className="hx-figure">
        <b className={short ? "text-band-high" : ""}>{users(b.holds_users)}</b>
        <span className="text-caption text-ink-3">users held</span>
      </div>
      <div className="acts">
        {isMain ? null : (
          <Link
            className="btn sm no-underline"
            href={`${base}/compare?from=${encodeURIComponent(main?.name ?? "main")}&to=${encodeURIComponent(b.name)}`}
          >
            Compare with {main?.name ?? "main"}
          </Link>
        )}
        {canEdit && !isMain ? (
          <Menu>
            <MenuTrigger asChild>
              <button type="button" className="icon-btn" aria-label={`More for ${b.name}`}>
                <Ellipsis aria-hidden size={16} />
              </button>
            </MenuTrigger>
            <MenuContent align="end">
              {b.state !== "closed" && b.ahead > 0 ? (
                <MenuItem
                  onSelect={() => {
                    onAsk("merge");
                  }}
                >
                  <GitMerge aria-hidden size={14} /> Merge
                </MenuItem>
              ) : null}
              <MenuItem
                onSelect={() => {
                  onAsk("rename");
                }}
              >
                <Pencil aria-hidden size={14} /> Rename
              </MenuItem>
              {b.state === "open" ? (
                <MenuItem
                  onSelect={() => {
                    setState("closed");
                  }}
                >
                  <XCircle aria-hidden size={14} /> Close
                </MenuItem>
              ) : b.state === "closed" ? (
                <MenuItem
                  onSelect={() => {
                    setState("open");
                  }}
                >
                  <RotateCcw aria-hidden size={14} /> Open again
                </MenuItem>
              ) : null}
              <MenuSeparator />
              <MenuItem
                danger
                onSelect={() => {
                  onAsk("delete");
                }}
              >
                <Trash2 aria-hidden size={14} /> Delete
              </MenuItem>
            </MenuContent>
          </Menu>
        ) : null}
      </div>
    </li>
  );
}
