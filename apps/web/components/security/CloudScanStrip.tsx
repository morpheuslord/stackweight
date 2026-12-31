"use client";

import { CircleX } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Note } from "@/components/ui/Note";
import { isActive, useCancelCloudScan, useCloudScans } from "@/lib/api/hooks/security";
import type { CloudScan, SecurityState } from "@/lib/api/security-source";
import type { Project } from "@/lib/api/types";
import { ago, duration, shortDate } from "@/lib/format";
import { now } from "@/lib/now";
import { toast } from "@/lib/toast";
import { SCANNER_DOCS } from "./SecurityScreen";

const STATUS: Record<CloudScan["status"], { word: string; tone: "low" | "high" | "neutral" }> = {
  waiting: { word: "waiting", tone: "neutral" },
  running: { word: "reading", tone: "neutral" },
  done: { word: "done", tone: "low" },
  failed: { word: "failed", tone: "high" },
  cancelled: { word: "cancelled", tone: "neutral" },
};

const DEPTH: Record<string, string> = { map: "Map", full: "Full scan" };

/**
 * How the reading of the cloud goes. It runs on the server's side: this only looks at it, so the
 * page can be left and opened again. ``environment`` is the one the code was read for.
 */
export function CloudScanStrip({
  project,
  state,
  environment,
}: {
  project: Project;
  state: SecurityState;
  environment: string;
}) {
  const { scan, reading } = state;
  const cancel = useCancelCloudScan(project.id);
  const mayStart = project.my_permissions.includes("scan.create");
  const active = isActive(scan);
  return (
    <section className="sheet" aria-labelledby="reading-heading" data-settle>
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-[18px] py-3.5">
        <h2 id="reading-heading" className="text-h3 font-semibold">
          The reading
        </h2>
        <p className="min-w-0 flex-1 basis-60 text-caption text-ink-3">
          {reading
            ? `The map below is from ${ago(reading.read_at, now())}.`
            : "The cloud was not read yet."}
          {reading && environment && !reading.environment
            ? ` ${environment} has no reading of its own, so this is the general one.`
            : ""}
        </p>
        {reading?.environment ? <Badge>{reading.environment}</Badge> : null}
        <Badge
          tone={state.scanner_connected ? "low" : "neutral"}
          dashed={!state.scanner_connected}
          dot
        >
          {state.scanner_connected ? "scanner connected" : "no scanner"}
        </Badge>
      </header>
      <div className="flex flex-col gap-3 px-[18px] py-3.5">
        {scan && active ? (
          <div role="status" className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <span
              aria-hidden
              className="size-2 shrink-0 animate-pulse rounded-full bg-ink motion-reduce:animate-none"
            />
            <p className="min-w-0 flex-1 basis-56">
              <span className="font-medium">{scan.step ?? "Starting"}</span>
              <span className="block text-caption text-ink-3">
                {scan.started_at
                  ? `For ${duration(now().getTime() - Date.parse(scan.started_at))} now. `
                  : null}
                You can leave this page; it goes on.
              </span>
            </p>
            {mayStart ? (
              <Button
                size="sm"
                disabled={cancel.isPending}
                onClick={() => {
                  cancel.mutate(scan.id, {
                    onError: (e) => {
                      toast({ title: e.message, tone: "err" });
                    },
                  });
                }}
              >
                <CircleX aria-hidden size={13} /> Cancel
              </Button>
            ) : null}
          </div>
        ) : null}
        {scan?.status === "failed" ? (
          <Note tone="err" role="alert">
            The last reading failed. {scan.error}
            {reading ? " The map below is the one from before." : ""}
          </Note>
        ) : null}
        {state.scanner_connected ? null : (
          <Note tone={active ? "warn" : "info"}>
            No scanner is asking for work{state.environment ? ` for ${state.environment}` : ""}.
            Start the container with the compose profile <code>security-scan</code> and a scanner
            key
            {state.signed_in.length
              ? ", which an administrator makes under Administration, Scanner. "
              : ", and add a sign-in to your cloud at the end of this page. "}
            <a href={SCANNER_DOCS} rel="noreferrer" target="_blank">
              How to set it up
            </a>
            . Or send a map from a terminal with <code>stackweight security --run --push</code>.
          </Note>
        )}
        {scan ? <Past projectId={project.id} newest={`${scan.id} ${scan.status}`} /> : null}
      </div>
    </section>
  );
}

function Past({ projectId, newest }: { projectId: string; newest: string }) {
  const scans = useCloudScans(projectId, newest);
  const past = scans.data?.filter((s) => !isActive(s)) ?? [];
  if (!past.length) return null;
  return (
    <details>
      <summary className="cursor-pointer text-caption text-ink-2">Earlier readings</summary>
      <ul className="mt-2">
        {past.slice(0, 10).map((s) => (
          <li
            key={s.id}
            className="flex flex-wrap items-baseline gap-x-4 gap-y-1 border-t border-line py-2 text-caption"
          >
            <span className="w-24 text-ink">{shortDate(s.created_at)}</span>
            <Badge tone={STATUS[s.status].tone}>{STATUS[s.status].word}</Badge>
            <span className="min-w-0 flex-1 text-ink-3">
              {DEPTH[s.depth] ?? s.depth}
              {s.environment ? ` of ${s.environment}` : ""}
              {s.scheduled ? ", by the schedule" : ""}
              {s.started_at && s.finished_at
                ? `, took ${duration(Date.parse(s.finished_at) - Date.parse(s.started_at))}`
                : ""}
              {s.error ? <span className="block text-ink-2">{s.error}</span> : null}
            </span>
          </li>
        ))}
      </ul>
    </details>
  );
}
