"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { CopyButton } from "@/components/ui/CopyButton";
import { Dialog, DialogContent } from "@/components/ui/Dialog";

const WAYS = {
  repo: {
    title: "From this repo",
    note: "Scan again. New folders are picked up by themselves.",
    say: "Run this in the repo. The scan reads every folder together and lists the new one, then the push records them as one.",
    commands: "stackweight scan\nstackweight push",
  },
  other: {
    title: "From another repo",
    note: "Clone the project there and add its folder.",
    say: "Run this in the other repo. It gets the project's history, adds that repo's folders to it, and leaves the other deployments as they were.",
    commands: "stackweight clone PROJECT\nstackweight scan\nstackweight push",
  },
  upload: {
    title: "With an upload",
    note: "No agent needed. Send a zip that holds every folder.",
    say: "",
    commands: "",
  },
} as const;
type Way = keyof typeof WAYS;

/** Three ways to add a deployment; each shows just the commands it takes. */
export function AddDeploymentDialog({
  base,
  open,
  onOpenChange,
}: {
  base: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const router = useRouter();
  const [way, setWay] = useState<Way | null>(null);
  const slug = base.split("/").at(-1) ?? "";
  const chosen = way ? WAYS[way] : null;
  const commands = chosen?.commands.replace("PROJECT", slug) ?? "";
  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) setWay(null);
        onOpenChange(o);
      }}
    >
      <DialogContent
        width={560}
        title="Add a deployment"
        description="A deployment is anything deployed by itself: a Terraform folder, a CloudFormation stack, a set of Kubernetes manifests."
      >
        {chosen ? (
          <div className="flex flex-col gap-4">
            <p className="text-control">{chosen.say}</p>
            <div className="flex flex-col gap-1.5">
              <div className="flex justify-end">
                <CopyButton text={commands} label="Copy" size="sm" variant="ghost" />
              </div>
              <CodeBlock label="Commands">{commands}</CodeBlock>
            </div>
            <div className="flex justify-end gap-2 border-t border-line pt-4">
              <Button
                onClick={() => {
                  setWay(null);
                }}
              >
                Back
              </Button>
              <Button
                variant="primary"
                onClick={() => {
                  setWay(null);
                  onOpenChange(false);
                }}
              >
                Done
              </Button>
            </div>
          </div>
        ) : (
          <div className="hx-options">
            {(Object.keys(WAYS) as Way[]).map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => {
                  if (w === "upload") router.push(`${base}/scans?new=1`);
                  else setWay(w);
                }}
              >
                <b className="font-semibold">{WAYS[w].title}</b>
                <span className="block text-control text-ink-3">{WAYS[w].note}</span>
              </button>
            ))}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
