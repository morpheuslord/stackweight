"use client";

import {
  ArrowRightLeft,
  Bell,
  Boxes,
  Building2,
  ChevronDown,
  FileCode2,
  FolderKanban,
  Gauge,
  GitBranch,
  GitCompare,
  History,
  KeyRound,
  ListOrdered,
  LogOut,
  Moon,
  Plus,
  Radar,
  Search,
  Settings,
  ShieldCheck,
  Terminal,
  User,
  Users,
  Workflow,
} from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useRef } from "react";
import { ScanMenu } from "@/components/project/ScanActions";
import { Kbd } from "@/components/ui/Kbd";
import { Logo } from "@/components/ui/Logo";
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
import { MockBadge } from "@/components/ui/MockBadge";
import { ThemeToggle, toggleTheme } from "@/components/ui/ThemeToggle";
import { useMe, useSignOut } from "@/lib/api/hooks/auth";
import { useProject, useScans } from "@/lib/api/hooks/projects";
import type { ScanSummary } from "@/lib/api/types";
import { useCommands, useRegisterCommands, type Command } from "@/lib/commands";
import { cn } from "@/lib/cn";
import { STACK_KIND_LABELS } from "@/lib/stack-kinds";
import { CommandPalette } from "./CommandPalette";
import { SessionGate } from "./SessionGate";
import { UserMenu } from "./UserMenu";

type Params = { org?: string; project?: string; scan?: string };

interface Tab {
  href: string;
  label: string;
  active: boolean;
  count?: number | undefined;
}

/** Organisation pages: projects and people; for those who manage it, the rest as well. */
export function orgTabs(org: string, pathname: string, manages = true): Tab[] {
  const at = (p: string) => pathname === `/${org}/${p}` || pathname.startsWith(`/${org}/${p}/`);
  return [
    { href: `/${org}/projects`, label: "Projects", active: at("projects") },
    { href: `/${org}/members`, label: "Members", active: at("members") },
    { href: `/${org}/teams`, label: "Teams", active: at("teams") },
    ...(manages
      ? [
          { href: `/${org}/invitations`, label: "Invitations", active: at("invitations") },
          { href: `/${org}/audit`, label: "Audit log", active: at("audit") },
          { href: `/${org}/settings`, label: "Settings", active: at("settings") },
        ]
      : []),
  ];
}

/** How many deployments the newest scan of the main line has; nothing while there is none. */
function liveDeployments(scans: ScanSummary[] | undefined): number | undefined {
  const head = scans?.find((s) => s.branch === "main" && s.status === "done");
  return head?.deployments.filter((d) => d.role === "live").length || undefined;
}

/**
 * Project pages, from the overview to settings. Security is optional: its tab is there once the
 * project has it switched on, or while you are on the page that does so.
 */
export function projectTabs(base: string, pathname: string, security = false): Tab[] {
  const at = (p: string) => pathname === `${base}/${p}` || pathname.startsWith(`${base}/${p}/`);
  return [
    { href: base, label: "Overview", active: pathname === base },
    {
      href: `${base}/deployments`,
      label: "Deployments",
      active: at("deployments") || at("agent"),
    },
    { href: `${base}/load`, label: "Load", active: at("load") || at("definitions") },
    {
      href: `${base}/scans`,
      label: "History",
      active: at("scans") || at("compare") || at("branches") || at("resource"),
    },
    ...(security || at("security")
      ? [{ href: `${base}/security`, label: "Security", active: at("security") }]
      : []),
    { href: `${base}/alerts`, label: "Alerts", active: at("alerts") },
    { href: `${base}/benchmarks`, label: "Benchmarks", active: at("benchmarks") },
    { href: `${base}/coverage`, label: "Coverage", active: at("coverage") },
    { href: `${base}/access`, label: "Access", active: at("access") },
    { href: `${base}/settings`, label: "Settings", active: at("settings") },
  ];
}

/**
 * The top bar (brand, where you are, search, theme, account) and, under it, the tabs of the
 * organisation or project you are in. The scan workspace has no tab row: it needs the room.
 */
export function AppHeader() {
  const params = useParams<Params>();
  const pathname = usePathname();
  const me = useMe();
  const org = params.org ?? me.data?.orgs[0]?.slug;
  const inOrg = Boolean(params.org);
  // A member can't open the pages that manage the organisation, so they aren't offered.
  const manages =
    me.data?.is_superadmin === true || me.data?.orgs.find((o) => o.slug === org)?.role !== "member";
  const projectBase = params.project && org ? `/${org}/p/${params.project}` : null;
  const project = useProject(org ?? "", params.project ?? "");
  const p = params.project ? project.data : undefined;
  const scans = useScans(p?.id);
  const { setOpen } = useCommands();

  let tabs: Tab[] = [];
  if (projectBase && !params.scan) {
    tabs = projectTabs(projectBase, pathname, p?.settings.cloud_security?.enabled).map((t) =>
      t.label === "History"
        ? { ...t, count: scans.data?.length }
        : t.label === "Deployments"
          ? { ...t, count: liveDeployments(scans.data) }
          : t,
    );
  } else if (inOrg && org && !projectBase) {
    tabs = orgTabs(org, pathname, manages);
  }

  useShellCommands(org, projectBase, me.data?.is_superadmin === true, manages);

  // On a phone the tabs are wider than the screen: bring the one you are on into view.
  const strip = useRef<HTMLElement>(null);
  const hasTabs = tabs.length > 0;
  const counts = tabs.map((t) => t.count).join();
  useEffect(() => {
    const nav = strip.current;
    const on = nav?.querySelector<HTMLElement>('[aria-current="page"]');
    if (nav && on) nav.scrollLeft = on.offsetLeft - (nav.clientWidth - on.offsetWidth) / 2;
  }, [pathname, hasTabs, counts]);

  return (
    <>
      <header className="sticky top-0 z-30 border-b border-line bg-surface">
        <div className="flex h-[52px] items-center gap-3.5 px-[18px] max-sm:gap-2">
          <SessionGate />
          <Link
            href={org ? `/${org}/projects` : "/"}
            aria-label="Stackweight projects"
            className="rounded-control no-underline"
          >
            <Logo />
          </Link>
          <nav
            aria-label="Location"
            className="flex min-w-0 items-center gap-1.5 text-[13.5px] text-ink-3 max-sm:flex-1"
          >
            {/* A phone has no room for the organisation once you are inside a scan. */}
            <span className={cn("flex items-center gap-1.5", params.scan && "max-sm:hidden")}>
              <Slash />
              <OrgSwitcher current={org} orgs={me.data?.orgs} />
            </span>
            {params.project && projectBase ? (
              <>
                <Slash />
                <Link
                  href={projectBase}
                  aria-current={pathname === projectBase ? "page" : undefined}
                  title={p?.name ?? params.project}
                  className="truncate rounded-[3px] py-0.5 text-ink-2 no-underline hover:text-ink"
                >
                  {p?.name ?? params.project}
                </Link>
                {p && !params.scan ? (
                  <span className="crumb-pill max-sm:hidden">{p.my_role}</span>
                ) : null}
              </>
            ) : null}
            {params.scan && params.project ? (
              <>
                <Slash />
                <ScanCrumb org={org ?? ""} project={params.project} scan={params.scan} />
              </>
            ) : null}
            {!params.project && pathname === "/account" ? (
              <>
                <Slash />
                <span className="font-medium text-ink" aria-current="page">
                  Account
                </span>
              </>
            ) : null}
            {!params.project && pathname.startsWith("/admin") ? (
              <>
                <Slash />
                <span className="truncate font-medium text-ink" aria-current="page">
                  Instance administration
                </span>
              </>
            ) : null}
          </nav>
          <span className="flex-1 max-sm:hidden" />
          <button
            type="button"
            onClick={() => {
              setOpen(true);
            }}
            className="hidden h-8 w-[260px] items-center gap-2.5 rounded-control border border-line bg-surface-2 pr-2 pl-2.5 text-[13px] whitespace-nowrap text-ink-3 hover:border-line-strong md:flex"
          >
            <Search aria-hidden size={14} strokeWidth={1.6} />
            <span>Search or run a command</span>
            <Kbd className="ml-auto">Ctrl K</Kbd>
          </button>
          <button
            type="button"
            aria-label="Search or run a command"
            onClick={() => {
              setOpen(true);
            }}
            className="icon-btn bordered md:hidden"
          >
            <Search aria-hidden size={15} />
          </button>
          <span className="max-sm:hidden">
            <MockBadge />
          </span>
          <ThemeToggle />
          <UserMenu me={me.data} org={org} />
        </div>
        {hasTabs ? (
          <nav
            ref={strip}
            aria-label={projectBase ? "Project" : "Organisation"}
            className="flex h-[42px] items-stretch gap-0.5 relative overflow-x-auto border-t border-line px-[18px]"
          >
            {tabs.map((t) => (
              <Link
                key={t.href}
                href={t.href}
                aria-current={t.active ? "page" : undefined}
                className={cn("subnav-link", t.active && "on")}
              >
                {t.label}
                {t.count !== undefined ? <span className="count">{t.count}</span> : null}
              </Link>
            ))}
          </nav>
        ) : null}
      </header>
      <CommandPalette />
    </>
  );
}

function Slash() {
  return (
    <span aria-hidden className="mx-0.5 text-[18px] font-light text-line-strong">
      /
    </span>
  );
}

function OrgSwitcher({
  current,
  orgs,
}: {
  current: string | undefined;
  orgs: { slug: string; name: string }[] | undefined;
}) {
  const router = useRouter();
  const list = orgs ?? (current ? [{ slug: current, name: current }] : []);
  const name = list.find((o) => o.slug === current)?.name ?? current ?? "";
  return (
    <Menu>
      <MenuTrigger
        aria-label={`Organisation: ${name}. Switch organisation`}
        className="flex items-center gap-[7px] rounded-[5px] px-1 py-0.5 hover:bg-surface-3"
      >
        <span
          aria-hidden
          className="grid size-[18px] place-items-center rounded-[5px] border border-line-2 text-[10px] font-semibold text-ink before:content-[attr(data-initial)]"
          data-initial={name.slice(0, 1).toUpperCase()}
        />
        <span className="font-medium text-ink max-sm:sr-only">{name}</span>
        <ChevronDown aria-hidden size={12} className="text-ink-3" />
      </MenuTrigger>
      <MenuContent className="w-60">
        <MenuLabel>organisations</MenuLabel>
        <MenuRadioGroup
          value={current ?? ""}
          onValueChange={(slug) => {
            router.push(`/${slug}/projects`);
          }}
        >
          {list.map((o) => (
            <MenuRadioItem key={o.slug} value={o.slug}>
              {o.name}
            </MenuRadioItem>
          ))}
        </MenuRadioGroup>
        {current ? (
          <>
            <MenuSeparator />
            <MenuItem
              onSelect={() => {
                router.push(`/${current}/settings`);
              }}
            >
              <Settings aria-hidden size={14} /> Organisation settings
            </MenuItem>
          </>
        ) : null}
      </MenuContent>
    </Menu>
  );
}

/** "Scan #14" and what it read, once the scan list is in. */
function ScanCrumb({ org, project, scan }: { org: string; project: string; scan: string }) {
  const p = useProject(org, project);
  const scans = useScans(p.data?.id);
  const s = scans.data?.find((x) => x.id === scan);
  const short = scan.replace(/^scan_/, "");
  return (
    <>
      <span
        className="max-w-[28ch] min-w-[7ch] truncate font-medium text-ink"
        aria-current="page"
        title={s?.label}
      >
        {s ? s.label : `Scan ${short.length > 8 ? short.slice(0, 8) : short}`}
      </span>
      {s ? (
        <span className="crumb-pill max-md:hidden">
          {STACK_KIND_LABELS[s.stack_kind]}
          {s.resource_count !== null ? ` · ${String(s.resource_count)} resources` : ""}
        </span>
      ) : null}
      {s && p.data ? (
        <ScanMenu
          base={`/${org}/p/${project}`}
          project={p.data}
          scan={s}
          scans={scans.data}
          compact
        />
      ) : null}
    </>
  );
}

/** Pages and actions every signed-in screen offers in the command palette. */
function useShellCommands(
  org: string | undefined,
  projectBase: string | null,
  admin: boolean,
  manages: boolean,
) {
  const router = useRouter();
  const signOut = useSignOut();
  const commands = useMemo<Command[]>(() => {
    const go = (href: string) => () => {
      router.push(href);
    };
    const list: Command[] = [];
    if (projectBase) {
      for (const [label, path, icon] of [
        ["Project overview", "", <Gauge key="g" size={15} />],
        ["History", "/scans", <History key="s" size={15} />],
        ["New scan", "/scans?new=1", <Plus key="n" size={15} />],
        ["Compare two scans", "/compare", <GitCompare key="c2" size={15} />],
        ["Branches", "/branches", <GitBranch key="br" size={15} />],
        ["Deployments", "/deployments", <Boxes key="d2" size={15} />],
        ["Request flow", "/load", <Workflow key="f" size={15} />],
        ["Load versions", "/load/versions", <ListOrdered key="lv" size={15} />],
        ["Edit the load definition", "/definitions", <FileCode2 key="d" size={15} />],
        ["Connect a repo with the agent", "/agent", <Terminal key="t" size={15} />],
        ["Security map of the running cloud", "/security", <Radar key="sm" size={15} />],
        ["Alerts", "/alerts", <Bell key="al" size={15} />],
        ["Benchmarks", "/benchmarks", <Gauge key="b" size={15} />],
        ["Coverage and unknowns", "/coverage", <ShieldCheck key="c" size={15} />],
        ["Access and agent keys", "/access", <KeyRound key="a" size={15} />],
        ["Project settings", "/settings", <Settings key="p" size={15} />],
      ] as const) {
        list.push({
          id: `project${path}`,
          group: "project",
          label,
          icon,
          run: go(`${projectBase}${path}`),
        });
      }
    }
    if (org) {
      for (const [label, path, icon] of [
        ["Projects", "projects", <FolderKanban key="p" size={15} />],
        ["Members", "members", <Users key="m" size={15} />],
        ["Teams", "teams", <Users key="t" size={15} />],
        ["Invitations", "invitations", <ArrowRightLeft key="i" size={15} />],
        ["Audit log", "audit", <ShieldCheck key="a" size={15} />],
        ["Organisation settings", "settings", <Building2 key="s" size={15} />],
      ] as const) {
        if (!manages && ["invitations", "audit", "settings"].includes(path)) continue;
        list.push({
          id: `org-${path}`,
          group: "organisation",
          label,
          icon,
          run: go(`/${org}/${path}`),
        });
      }
    }
    list.push(
      {
        id: "account",
        group: "you",
        label: "Account and two-step sign-in",
        icon: <User size={15} />,
        run: go("/account"),
      },
      {
        id: "theme",
        group: "you",
        label: "Switch light and dark",
        icon: <Moon size={15} />,
        keys: ["Ctrl", "Shift", "L"],
        run: toggleTheme,
      },
      {
        id: "sign-out",
        group: "you",
        label: "Sign out",
        icon: <LogOut size={15} />,
        run: () => {
          signOut.mutate(undefined, {
            onSettled: () => {
              router.replace("/sign-in");
            },
          });
        },
      },
    );
    if (admin)
      list.push({
        id: "admin",
        group: "you",
        label: "Instance administration",
        icon: <Settings size={15} />,
        run: go("/admin"),
      });
    return list;
    // signOut.mutate is stable; the object identity changes on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [org, projectBase, admin, router]);
  useRegisterCommands("shell", commands);
}
