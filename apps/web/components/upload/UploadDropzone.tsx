"use client";

import { Upload } from "lucide-react";
import { useRef, useState, type DragEvent } from "react";
import { Button } from "@/components/ui/Button";
import { useUpload } from "@/lib/api/hooks/projects";
import type { UploadProgress as Progress } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { UploadProgress } from "./UploadProgress";

/** Drop zone for a .zip of the stack, then byte progress and the scan's stage events. */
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

  const start = (file: File | undefined) => {
    if (!file) return;
    setProgress(null);
    upload.mutate({ file, onProgress: setProgress });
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
          "flex flex-col items-center gap-2 rounded-panel border-2 border-dashed px-6 py-7 text-center transition-colors",
          over ? "border-accent bg-accent-weak" : "border-line-strong bg-surface-2",
        )}
      >
        <Upload aria-hidden size={20} className="text-ink-2" />
        <p className="font-medium text-ink">Drop a .zip of your Terraform or Ansible stack</p>
        <p className="text-caption text-ink-3">
          Up to 200 MiB. Nothing in it runs. The archive is deleted after parsing.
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
      {upload.isError ? (
        <p
          role="alert"
          className="rounded-control border border-band-high bg-band-high-weak px-3 py-2 text-caption text-ink"
        >
          {upload.error.message}
        </p>
      ) : null}
      {shown ? <UploadProgress progress={shown} /> : null}
    </div>
  );
}
