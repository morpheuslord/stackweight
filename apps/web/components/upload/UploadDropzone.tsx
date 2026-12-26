"use client";

import { Upload } from "lucide-react";
import { useRef, useState, type DragEvent } from "react";
import { Button } from "@/components/ui/Button";
import { EnvironmentSelect } from "@/components/environments/EnvironmentSelect";
import { api } from "@/lib/api/source";
import { useUpload } from "@/lib/api/hooks/projects";
import type { FoundEnvironment, UploadProgress as Progress } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { namesOf } from "@/lib/environments";
import { UploadProgress } from "./UploadProgress";

interface Asked {
  file: File;
  found: FoundEnvironment[];
}

/**
 * Drop zone for a .zip of the stack, then byte progress and the scan's stage events. When the code
 * has values for several environments, it asks which one before the scan starts.
 */
export function UploadDropzone({
  projectId,
  current,
}: {
  projectId: string;
  current: Progress | null;
}) {
  const input = useRef<HTMLInputElement>(null);
  const upload = useUpload(projectId);
  const [progress, setProgress] = useState<Progress | null>(current);
  const [over, setOver] = useState(false);
  const shown = progress ?? current;

  const [asked, setAsked] = useState<Asked | null>(null);
  const [environment, setEnvironment] = useState("");

  const send = (file: File, picked = "") => {
    setAsked(null);
    upload.mutate({ file, onProgress: setProgress, place: { environment: picked } });
  };
  const start = (file: File | undefined) => {
    if (!file) return;
    setProgress(null);
    setEnvironment("");
    // Without an answer the scan goes on as it is; it names what it did not use.
    api.uploadEnvironments(projectId, file).then(
      (found) => {
        if (found.length) setAsked({ file, found });
        else send(file);
      },
      () => {
        send(file);
      },
    );
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    start(e.dataTransfer.files[0]);
  };

  return (
    <div className="flex flex-col gap-3">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => {
          setOver(false);
        }}
        onDrop={onDrop}
        className={cn(
          "flex flex-col items-center gap-2 rounded-panel border border-dashed px-6 py-8 text-center transition-colors",
          over ? "border-ink bg-surface-3" : "border-line-strong bg-surface",
        )}
      >
        <Upload aria-hidden size={18} strokeWidth={1.6} className="text-ink-2" />
        <p className="text-[15px] font-medium text-ink">Drop a zip of your infrastructure code</p>
        <p className="max-w-[34ch] text-caption text-ink-3">
          Up to 200 MiB. Include .terraform/modules or cdk.out if you have them. Nothing in it runs.
        </p>
        <Button size="sm" onClick={() => input.current?.click()} className="mt-1">
          Choose file
        </Button>
        <input
          ref={input}
          type="file"
          accept=".zip,application/zip"
          className="sr-only"
          aria-label="Choose a .zip file to upload"
          onChange={(e) => {
            start(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      </div>
      {asked ? (
        <form
          className="flex flex-col gap-3 rounded-control border border-line bg-surface px-4 py-3"
          onSubmit={(e) => {
            e.preventDefault();
            send(asked.file, environment);
          }}
        >
          <p className="text-control" role="status">
            <code className="text-ink">{asked.file.name}</code> has values for{" "}
            {namesOf(asked.found.map((e) => e.name))}. Which environment is this scan for?
          </p>
          <EnvironmentSelect found={asked.found} value={environment} onChange={setEnvironment} />
          <Button type="submit" variant="primary" size="sm" className="self-start">
            Scan
          </Button>
        </form>
      ) : null}
      {upload.isError ? (
        <p role="alert" className="note err">
          {upload.error.message}
        </p>
      ) : null}
      {shown ? <UploadProgress progress={shown} /> : null}
    </div>
  );
}
