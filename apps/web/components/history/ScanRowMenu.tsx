"use client";

import {
  GitBranchPlus,
  GitCompare,
  History,
  Radio,
  SquareDashedMousePointer,
  Tag as TagIcon,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ScanMenu } from "@/components/project/ScanActions";
import { MenuItem } from "@/components/ui/Menu";
import { useTag } from "@/lib/api/hooks/history";
import type { Project, ScanSummary } from "@/lib/api/types";
import { toast } from "@/lib/toast";
import { NewBranchDialog } from "./NewBranchDialog";
import { RestoreDialog } from "./RestoreDialog";
import { TagDialog } from "./TagDialog";

/** Everything one scan can be used for. Items a role can't use aren't shown. */
export function ScanRowMenu({
  base,
  project,
  scan,
  scans,
  live,
}: {
  base: string;
  project: Project;
  scan: ScanSummary;
  scans: ScanSummary[];
  /** The scan marked live, if any. */
  live: ScanSummary | undefined;
}) {
  const router = useRouter();
  const tag = useTag(project.id);
  const [dialog, setDialog] = useState<"restore" | "branch" | "tag" | null>(null);
  const can = (p: Project["my_permissions"][number]) => project.my_permissions.includes(p);
  const edits = can("history.write");
  const runs = can("project.settings.update");
  const parent = scans.find((s) => s.id === scan.parents[0]);
  const close = () => {
    setDialog(null);
  };
  const go = (path: string) => () => {
    router.push(`${base}/${path}`);
  };
  const done = scan.status === "done";
  const n = String(scan.number);
  return (
    <>
      <ScanMenu
        base={base}
        project={project}
        scan={scan}
        scans={scans}
        compact
        before={
          done ? (
            <>
              <MenuItem onSelect={go(`scans/${scan.id}`)}>
                <SquareDashedMousePointer aria-hidden size={14} /> Open the diagram
              </MenuItem>
              {parent ? (
                <MenuItem onSelect={go(`compare?from=${String(parent.number)}&to=${n}`)}>
                  <GitCompare aria-hidden size={14} /> What changed in this scan
                </MenuItem>
              ) : null}
              {live && live.id !== scan.id ? (
                <MenuItem onSelect={go(`compare?from=${String(live.number)}&to=${n}`)}>
                  <GitCompare aria-hidden size={14} /> Compare with live
                </MenuItem>
              ) : null}
              {edits ? (
                <>
                  <MenuItem
                    onSelect={() => {
                      setDialog("restore");
                    }}
                  >
                    <History aria-hidden size={14} /> Bring this version back
                  </MenuItem>
                  <MenuItem
                    onSelect={() => {
                      setDialog("branch");
                    }}
                  >
                    <GitBranchPlus aria-hidden size={14} /> Start a branch here
                  </MenuItem>
                  <MenuItem
                    onSelect={() => {
                      setDialog("tag");
                    }}
                  >
                    <TagIcon aria-hidden size={14} /> Tags
                  </MenuItem>
                </>
              ) : null}
              {runs ? (
                <MenuItem
                  onSelect={() => {
                    tag.mutate(
                      { name: "live", scan: scan.live ? null : scan.id },
                      {
                        onSuccess: () => {
                          toast({
                            title: scan.live
                              ? `Scan #${n} is no longer marked as live`
                              : `Scan #${n} is marked as live`,
                            tone: "ok",
                          });
                        },
                        onError: (e) => {
                          toast({ title: e.message, tone: "err" });
                        },
                      },
                    );
                  }}
                >
                  <Radio aria-hidden size={14} />{" "}
                  {scan.live ? "Take the live mark off" : "Mark as live"}
                </MenuItem>
              ) : null}
            </>
          ) : undefined
        }
      />
      {dialog === "restore" ? (
        <RestoreDialog base={base} projectId={project.id} scan={scan} onClose={close} />
      ) : null}
      {dialog === "branch" ? (
        <NewBranchDialog projectId={project.id} scans={scans} from={scan} onClose={close} />
      ) : null}
      {dialog === "tag" ? <TagDialog projectId={project.id} scan={scan} onClose={close} /> : null}
    </>
  );
}
