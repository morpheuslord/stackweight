"use client";

import { BookOpen, Radar } from "lucide-react";
import { useRef } from "react";
import { Button } from "@/components/ui/Button";
import { Note } from "@/components/ui/Note";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { useProject } from "@/lib/api/hooks/projects";
import {
  isActive,
  useSecurity,
  useSecurityMap,
  useSecuritySettings,
  useStartCloudScan,
} from "@/lib/api/hooks/security";
import type { Accepted, CloudSecurity } from "@/lib/api/security-source";
import type { Project } from "@/lib/api/types";
import { useSettle } from "@/lib/motion";
import { toast } from "@/lib/toast";
import { CloudScanStrip } from "./CloudScanStrip";
import { CloudSignIns } from "./CloudSignIns";
import type { Leaving } from "./LeaveIt";
import { SecurityFindings } from "./SecurityFindings";
import { SecuritySettings, SwitchOn } from "./SecuritySettings";

export const SECURITY_DOCS =
  "https://morpheuslord.github.io/stackweight/getting-started/security-map/";
export const SCANNER_DOCS = "https://morpheuslord.github.io/stackweight/deploy/security-scan/";

/** The security map: what really runs in the cloud, over the project's code. Off by default. */
export function SecurityScreen({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const p = project.data;
  const environment = p?.latest_scan?.environment ?? "";
  const security = useSecurity(p?.id, environment);
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [security.isSuccess]);
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        title="Security map"
        lede="What really runs in your cloud, over your code: what is open, and what somebody changed. An early version: check a problem before you act on it."
        actions={
          <>
            <a href={SECURITY_DOCS} className="btn no-underline" rel="noreferrer" target="_blank">
              <BookOpen aria-hidden size={14} /> How to read it
            </a>
            {p && security.data?.settings.enabled ? (
              <ReadButton
                project={p}
                environment={security.data.environment}
                busy={
                  isActive(security.data.scan) &&
                  security.data.scan?.environment === security.data.environment
                }
                ready={security.data.scanner_connected}
              />
            ) : null}
          </>
        }
      />
      <QueryState query={project.isError ? project : security} what="the security map" rows={5}>
        {p && security.data ? (
          security.data.settings.enabled ? (
            <div className="flex flex-col gap-[18px]">
              <CloudScanStrip project={p} state={security.data} environment={environment} />
              <Map
                org={org}
                project={p}
                readAt={security.data.reading?.read_at}
                settings={security.data.settings}
              />
              <SecuritySettings org={org} project={p} settings={security.data.settings} />
              {p.my_permissions.includes("project.settings.update") ? (
                <CloudSignIns project={p} environment={security.data.environment} />
              ) : null}
            </div>
          ) : (
            <SwitchOn org={org} project={p} settings={security.data.settings} />
          )
        ) : null}
      </QueryState>
      <SheetFoot sheet="13" title="Security map" extra={[{ k: "ref", v: slug }]} />
    </main>
  );
}

function ReadButton({
  project,
  environment,
  busy,
  ready,
}: {
  project: Project;
  environment: string;
  busy: boolean;
  ready: boolean;
}) {
  const start = useStartCloudScan(project.id);
  if (!project.my_permissions.includes("scan.create")) return null;
  return (
    <Button
      variant="primary"
      disabled={busy || start.isPending || !ready}
      onClick={() => {
        start.mutate(environment, {
          onError: (e) => {
            toast({ title: e.message, tone: "err" });
          },
        });
      }}
    >
      <Radar aria-hidden size={14} /> {busy ? "Reading the cloud" : "Read the cloud now"}
    </Button>
  );
}

function Map({
  org,
  project,
  readAt,
  settings,
}: {
  org: string;
  project: Project;
  readAt: string | undefined;
  settings: CloudSecurity;
}) {
  const scan = project.latest_scan;
  const save = useSecuritySettings(org, project.slug, project.id);
  const said = settings.accepted ?? [];
  const map = useSecurityMap(scan?.id, readAt, said);
  const put = (accepted: Accepted[], done?: () => void) => {
    save.mutate(
      { ...settings, accepted },
      {
        onError: (e) => {
          toast({ title: e.message, tone: "err" });
        },
        onSuccess: done,
      },
    );
  };
  const leaving: Leaving | undefined = project.my_permissions.includes("project.settings.update")
    ? {
        busy: save.isPending,
        leave: (one, done) => {
          put([...said.filter((a) => a.key !== one.key), one], done);
        },
        takeBack: (key) => {
          put(said.filter((a) => a.key !== key));
        },
      }
    : undefined;
  if (!scan) return <Note>Push the code first. The map lays the running cloud over it.</Note>;
  if (!readAt) return null;
  return (
    <QueryState query={map} what="the map" rows={5}>
      {map.data ? (
        <SecurityFindings
          map={map.data}
          diagram={`/${org}/p/${project.slug}/scans/${scan.id}`}
          leaving={leaving}
        />
      ) : null}
    </QueryState>
  );
}
