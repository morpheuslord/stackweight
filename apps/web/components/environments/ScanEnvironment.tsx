"use client";

import Link from "next/link";
import { useId, useState } from "react";
import { RackPair } from "@/components/scaling/ScalingChanges";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Select } from "@/components/ui/Field";
import { useReviseScan, useScanEnvironments, useScans } from "@/lib/api/hooks/projects";
import type { Project, Scales } from "@/lib/api/types";
import { byName, changeText, valuesOf } from "@/lib/environments";
import { boundsText, nameOf, withValues } from "@/lib/scaling";

const MOST = 3;

/**
 * The environment a scan's code was read for, what the values of the others would change about
 * its size, and reading the same files for another one. Nothing when the code has none.
 */
export function ScanEnvironment({
  base,
  project,
  scanId,
  scaling = [],
}: {
  base: string;
  project: Project | undefined;
  scanId: string;
  /** What scales in this scan, to show what other values would make of it. */
  scaling?: readonly Scales[];
}) {
  if (!project) return null;
  return <Loaded key={scanId} base={base} project={project} scanId={scanId} scaling={scaling} />;
}

function Loaded({
  base,
  project,
  scanId,
  scaling,
}: {
  base: string;
  project: Project;
  scanId: string;
  scaling: readonly Scales[];
}) {
  const found = useScanEnvironments(scanId);
  const again = useReviseScan(project.id, scanId);
  const scans = useScans(project.id);
  const [wanted, setWanted] = useState<string | null>(null);
  const select = useId();
  const all = found.data?.environments ?? [];
  const names = byName(all).filter((e) => e.name !== "default");
  if (!names.length) return null;
  const now = found.data?.environment ?? "";
  const value = wanted ?? now;
  const canScan = project.my_permissions.includes("scan.create");
  const told = now ? [] : names.filter((e) => e.status === "unused" && e.sets?.length);
  const made = again.data;
  const scan = scans.data?.find((s) => s.id === scanId);
  // The files of a scan from a terminal are there and not here.
  const here = scan?.source !== "agent";
  return (
    <section
      aria-labelledby={`${select}-heading`}
      className="flex flex-col gap-3 border-b border-line p-[18px]"
    >
      <div className="flex items-center gap-2">
        <h2 id={`${select}-heading`} className="flex-1 text-[14.5px] font-semibold">
          <label htmlFor={select}>Environment</label>
        </h2>
        <Select
          id={select}
          compact
          value={value}
          disabled={!canScan || !here || again.isPending}
          className="w-[128px]"
          onChange={(e) => {
            setWanted(e.target.value);
          }}
        >
          <option value="">None</option>
          {names.map((e) => (
            <option key={e.name}>{e.name}</option>
          ))}
        </Select>
      </div>
      <p className="text-caption text-ink-3">
        {now
          ? `The code was read for ${now}.`
          : `The code was read as it is, without ${names.map(valuesOf).slice(0, MOST).join(", ")}.`}
      </p>
      {told.length ? (
        <ul className="flex flex-col gap-1.5 text-caption text-ink-2">
          {told.slice(0, MOST).map((e) => (
            <li key={e.name} className="break-words">
              <b className="font-medium text-ink">{valuesOf(e)}</b>{" "}
              {changeText((e.sets ?? [])[0] ?? { address: "" })}
              {(e.sets?.length ?? 0) > 1
                ? ` and changes ${String((e.sets?.length ?? 1) - 1)} more`
                : ""}
              .
              {withValues(scaling, e.sets ?? [])
                .slice(0, MOST)
                .map(({ before, after }) => (
                  <span
                    key={`${before.address} ${before.unit}`}
                    className="mt-1.5 flex flex-wrap items-end gap-x-3 gap-y-1"
                  >
                    <RackPair before={before} after={after} label={nameOf(before.address)} />
                    <span>
                      {nameOf(before.address)}{" "}
                      {boundsText({ low: after.low, high: after.high ?? null })} {after.unit}
                    </span>
                  </span>
                ))}
            </li>
          ))}
        </ul>
      ) : null}
      {here || !canScan ? null : (
        <p className="text-caption text-ink-3">
          To read it for another one, run <code>stackweight push --env {names[0]?.name}</code> where
          the code is.
        </p>
      )}
      {made ? (
        <p role="status" className="text-caption text-ink-2">
          {made.label} is queued.{" "}
          {scan === undefined ? null : (
            <Link
              className="link"
              href={`${base}/compare?from=${String(scan.number)}&to=${String(made.number)}`}
            >
              Compare it with this one
            </Link>
          )}
        </p>
      ) : value !== now ? (
        <Button
          size="sm"
          pending={again.isPending}
          className="self-start"
          onClick={() => {
            again.mutate({ changes: [], deleted: [], name: null, environment: value });
          }}
        >
          {value ? `Scan the same code for ${value}` : "Scan the code as it is"}
        </Button>
      ) : null}
      <ErrorNote error={again.error} />
    </section>
  );
}
