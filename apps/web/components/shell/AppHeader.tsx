"use client";

import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import { LogoMark } from "@/components/ui/Logo";
import { MockBadge } from "@/components/ui/MockBadge";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { useMe } from "@/lib/api/hooks/auth";
import { useProject, useScans } from "@/lib/api/hooks/projects";
import { cn } from "@/lib/cn";
import { SessionGate } from "./SessionGate";
import { UserMenu } from "./UserMenu";

type Params = { org?: string; project?: string; scan?: string };

export function AppHeader() {
  const params = useParams<Params>();
  const pathname = usePathname();
  const router = useRouter();
  const me = useMe();
  const org = params.org ?? me.data?.orgs[0]?.slug;
  const orgSettings = org && pathname.startsWith(`/${org}/settings`);
  const projectBase = params.project ? `/${org}/p/${params.project}` : null;
  const tabs = projectBase
    ? [
        {
          href: projectBase,
          label: "Scans",
          active: pathname === projectBase || pathname.includes("/scans/"),
        },
        {
          href: `${projectBase}/definitions`,
          label: "Definitions",
          active: pathname.endsWith("/definitions"),
        },
        {
          href: `${projectBase}/benchmarks`,
          label: "Benchmarks",
          active: pathname.endsWith("/benchmarks"),
        },
        {
          href: `${projectBase}/settings`,
          label: "Settings",
          active: pathname.endsWith("/settings"),
        },
      ]
    : [];

  return (
    <header className="sticky top-0 z-30 flex h-[52px] items-center gap-4 border-b border-line bg-surface px-4">
      <SessionGate />
      <Link
        href={org ? `/${org}/projects` : "/"}
        aria-label="Stackweight projects"
        className="text-ink"
      >
        <LogoMark />
      </Link>
      <nav aria-label="Location" className="flex min-w-0 items-center gap-1.5 text-caption">
        <label className="sr-only" htmlFor="org-switch">
          Organisation
        </label>
        <select
          id="org-switch"
          value={org ?? ""}
          onChange={(e) => {
            router.push(`/${e.target.value}/${orgSettings ? "settings" : "projects"}`);
          }}
          className="h-7 rounded-control border border-transparent bg-transparent px-1.5 font-medium text-ink hover:border-line"
        >
          {(me.data?.orgs ?? (org ? [{ slug: org, name: org, id: org }] : [])).map((o) => (
            <option key={o.slug} value={o.slug}>
              {o.name}
            </option>
          ))}
        </select>
        {orgSettings ? (
          <>
            <span aria-hidden className="text-ink-3">
              /
            </span>
            <span className="truncate text-ink-2" aria-current="page">
              Settings
            </span>
          </>
        ) : null}
        {params.project ? (
          <>
            <span aria-hidden className="text-ink-3">
              /
            </span>
            <Link
              href={projectBase ?? "#"}
              className="truncate font-medium text-ink hover:underline"
            >
              {params.project}
            </Link>
          </>
        ) : null}
        {params.scan ? (
          <>
            <span aria-hidden className="text-ink-3">
              /
            </span>
            <span className="truncate text-ink-2" aria-current="page">
              <ScanCrumb org={org ?? ""} project={params.project ?? ""} scan={params.scan} />
            </span>
          </>
        ) : null}
      </nav>
      {tabs.length ? (
        <nav
          aria-label="Project"
          className="ml-2 flex min-w-0 items-center gap-0.5 overflow-x-auto"
        >
          {tabs.map((t) => (
            <Link
              key={t.href}
              href={t.href}
              aria-current={t.active ? "page" : undefined}
              className={cn(
                "rounded-control px-2.5 py-1.5 text-caption font-medium",
                t.active
                  ? "bg-accent-weak text-accent"
                  : "text-ink-2 hover:bg-surface-3 hover:text-ink",
              )}
            >
              {t.label}
            </Link>
          ))}
        </nav>
      ) : null}
      <div className="ml-auto flex items-center gap-2">
        <MockBadge />
        <ThemeToggle />
        <UserMenu me={me.data} org={org} />
      </div>
    </header>
  );
}

/** "Scan 14": the scan's number in its project, not its id, once the scan list is in. */
function ScanCrumb({ org, project, scan }: { org: string; project: string; scan: string }) {
  const p = useProject(org, project);
  const scans = useScans(p.data?.id);
  const number = scans.data?.find((s) => s.id === scan)?.number;
  const short = scan.replace(/^scan_/, "");
  return <>Scan {number ?? (short.length > 8 ? short.slice(0, 8) : short)}</>;
}
