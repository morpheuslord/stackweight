"use client";

import { FileArchive, Upload } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState, type DragEvent } from "react";
import { Button } from "@/components/ui/Button";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { CopyButton } from "@/components/ui/CopyButton";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { Tabs } from "@/components/ui/Tabs";
import { EnvironmentSelect } from "@/components/environments/EnvironmentSelect";
import { UploadProgress as ProgressView } from "@/components/upload/UploadProgress";
import { useChange } from "@/lib/api/hooks/history";
import { useDeleteScan, useUpload, useUploadEnvironments } from "@/lib/api/hooks/projects";
import type { Branch, Project, UploadProgress } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { toast } from "@/lib/toast";
import { ChangePreview } from "./ChangePreview";

type Way = "upload" | "agent";

const COMMANDS = [
  "stackweight scan      # read base and every other deployment",
  "stackweight define    # say what it couldn't tell",
  'stackweight push -m "What you changed"',
];

/**
 * A new scan: a zip with a message and a branch, or the agent's commands. After an upload it
 * shows what the scan changed, and the scan can still be thrown away.
 */
export function NewScanDialog({
  base,
  project,
  branches,
  onClose,
}: {
  base: string;
  project: Project;
  branches: Branch[];
  onClose: () => void;
}) {
  const router = useRouter();
  const [way, setWay] = useState<Way>("upload");
  const [file, setFile] = useState<File | null>(null);
  const [message, setMessage] = useState("");
  const open = branches.filter((b) => b.state === "open");
  const [branch, setBranch] = useState(open[0]?.name ?? "main");
  const [fresh, setFresh] = useState(false);
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const upload = useUpload(project.id);
  const environments = useUploadEnvironments(project.id, file);
  const [picked, setPicked] = useState<string | null>(null);
  const remove = useDeleteScan(project.id);
  const head = open.find((b) => b.name === branch)?.head ?? null;
  // The scan it follows, as it was before this one was recorded.
  const [against, setAgainst] = useState<number | null>(null);
  const made = upload.isSuccess ? progress : null;
  const change = useChange(
    made && against !== null ? project.id : undefined,
    against === null ? "" : String(against),
    made ? String(made.scan_number) : "",
    false,
  );
  const busy = upload.isPending;
  // The one the branch's last scan was read for, when this code still has it.
  const before = project.latest_scan?.environment ?? "";
  const found = environments.data ?? [];
  const environment = picked ?? (found.some((e) => e.name === before) ? before : "");

  const start = () => {
    if (!file) return;
    setAgainst(fresh ? null : (head?.number ?? null));
    upload.mutate({
      file,
      onProgress: setProgress,
      place: { branch, message: message.trim(), newHistory: fresh, environment },
    });
  };

  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        width={620}
        title={made ? `Scan #${String(made.scan_number)} is in` : "New scan"}
        footer={
          made ? (
            <>
              <Button
                pending={remove.isPending}
                onClick={() => {
                  if (!made.scan_id) return;
                  remove.mutate(made.scan_id, {
                    onSuccess: () => {
                      toast({
                        title: `Scan #${String(made.scan_number)} was thrown away`,
                        tone: "ok",
                      });
                      onClose();
                    },
                  });
                }}
              >
                Throw it away
              </Button>
              {against !== null ? (
                <Button
                  variant="primary"
                  onClick={() => {
                    router.push(
                      `${base}/compare?from=${String(against)}&to=${String(made.scan_number)}`,
                    );
                    onClose();
                  }}
                >
                  See what changed
                </Button>
              ) : (
                <Button variant="primary" onClick={onClose}>
                  Done
                </Button>
              )}
            </>
          ) : way === "upload" ? (
            <>
              <Button onClick={onClose}>Cancel</Button>
              <Button
                variant="primary"
                disabled={!file || busy || environments.isLoading}
                pending={busy}
                onClick={start}
              >
                Scan and save
              </Button>
            </>
          ) : undefined
        }
      >
        {made ? (
          <div className="flex flex-col gap-4">
            {change.data?.state === "done" ? (
              <ChangePreview
                title={`Against scan #${String(against)}`}
                change={change.data.change}
                max={6}
              />
            ) : against !== null && !change.isError ? (
              <p role="status" className="text-control text-ink-2">
                Working out what changed. You can close this; the scan is saved.
              </p>
            ) : (
              <p className="text-control text-ink-2">It starts a history of its own.</p>
            )}
            <ErrorNote error={remove.error} />
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            <Tabs
              idBase="new-scan"
              label="How to scan"
              items={[
                { id: "upload", label: "Upload a zip" },
                { id: "agent", label: "From your terminal" },
              ]}
              value={way}
              onChange={setWay}
              className="self-start"
            />
            {way === "agent" ? (
              <div
                role="tabpanel"
                id="new-scan-panel-agent"
                aria-labelledby="new-scan-tab-agent"
                className="flex flex-col gap-3"
              >
                <p className="text-control text-ink-2">
                  Run these in the repository. The scan happens on your machine, and the code stays
                  there.
                </p>
                <CodeBlock label="Commands">{COMMANDS.join("\n")}</CodeBlock>
                <div className="flex items-center justify-between gap-3">
                  <Link className="link text-control" href={`${base}/agent`}>
                    How the agent works
                  </Link>
                  <CopyButton
                    text={COMMANDS.map((c) => c.replace(/\s+#.*$/, "")).join("\n")}
                    label="Copy commands"
                    size="sm"
                  />
                </div>
              </div>
            ) : (
              <div
                role="tabpanel"
                id="new-scan-panel-upload"
                aria-labelledby="new-scan-tab-upload"
                className="flex flex-col gap-4"
              >
                <DropFile
                  file={file}
                  onFile={(f) => {
                    setPicked(null);
                    setFile(f);
                  }}
                  disabled={busy}
                />
                {environments.isLoading ? (
                  <p role="status" className="text-caption text-ink-3">
                    Looking for environments in the zip
                  </p>
                ) : null}
                {found.length ? (
                  <EnvironmentSelect
                    found={found}
                    value={environment}
                    disabled={busy}
                    onChange={setPicked}
                  />
                ) : null}
                <Field label="What did you change?">
                  {({ id }) => (
                    <Input
                      id={id}
                      value={message}
                      maxLength={500}
                      disabled={busy}
                      placeholder="Autoscale the API servers"
                      onChange={(e) => {
                        setMessage(e.target.value);
                      }}
                    />
                  )}
                </Field>
                <Field label="Branch">
                  {({ id }) => (
                    <Select
                      id={id}
                      value={branch}
                      disabled={busy}
                      onChange={(e) => {
                        setBranch(e.target.value);
                      }}
                    >
                      {(open.length ? open.map((b) => b.name) : ["main"]).map((b) => (
                        <option key={b}>{b}</option>
                      ))}
                    </Select>
                  )}
                </Field>
                {head ? (
                  <fieldset disabled={busy}>
                    <legend className="mb-2 text-control font-medium">Save it as</legend>
                    <div className="hx-choices">
                      <label className="hx-choice">
                        <input
                          type="radio"
                          className="radio"
                          name="save"
                          checked={!fresh}
                          onChange={() => {
                            setFresh(false);
                          }}
                        />
                        <span>
                          The next scan on {branch}
                          <small>Continues the history after #{head.number}</small>
                        </span>
                      </label>
                      <label className="hx-choice">
                        <input
                          type="radio"
                          className="radio"
                          name="save"
                          checked={fresh}
                          onChange={() => {
                            setFresh(true);
                          }}
                        />
                        <span>
                          A new start
                          <small>Begins a history of its own</small>
                        </span>
                      </label>
                    </div>
                  </fieldset>
                ) : null}
                {progress ? <ProgressView progress={progress} /> : null}
                <ErrorNote error={upload.error} />
                <p className="text-caption text-ink-3">
                  Every deployment in the zip is found by itself, whatever it is written in. Nothing
                  in it runs.
                </p>
              </div>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function DropFile({
  file,
  onFile,
  disabled,
}: {
  file: File | null;
  onFile: (f: File) => void;
  disabled: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const take = (f: File | undefined) => {
    if (f) onFile(f);
  };
  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => {
        setOver(false);
      }}
      onDrop={(e: DragEvent) => {
        e.preventDefault();
        setOver(false);
        if (!disabled) take(e.dataTransfer.files[0]);
      }}
      className={cn(
        "flex flex-wrap items-center gap-3 rounded-panel border border-dashed px-4 py-3.5",
        over ? "border-ink bg-surface-3" : "border-line-strong",
      )}
    >
      {file ? (
        <>
          <FileArchive aria-hidden size={17} className="text-ink-2" />
          <span className="mono min-w-0 flex-1 truncate">{file.name}</span>
        </>
      ) : (
        <>
          <Upload aria-hidden size={17} className="text-ink-2" />
          <span className="min-w-0 flex-1">
            <span className="block text-control font-medium">Drop a zip of your repository</span>
            <span className="block text-caption text-ink-3">Up to 200 MiB</span>
          </span>
        </>
      )}
      <Button size="sm" disabled={disabled} onClick={() => input.current?.click()}>
        {file ? "Choose another" : "Choose file"}
      </Button>
      <input
        ref={input}
        type="file"
        accept=".zip,application/zip"
        className="sr-only"
        aria-label="Choose a .zip file to upload"
        onChange={(e) => {
          take(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
    </div>
  );
}
