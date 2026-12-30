import { Check } from "lucide-react";
import { CalcProgressView } from "@/components/ui/CalcProgress";
import type { UploadProgress as Progress } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { dataSize } from "@/lib/format";
import { progressText } from "@/lib/progress";

export function UploadProgress({ progress }: { progress: Progress }) {
  const bytes = progress.uploaded_bytes / Math.max(1, progress.size_bytes);
  const stagesDone = progress.stages.filter((s) => s.state === "done").length;
  const evaluating = progress.stages.find((s) => s.state === "active")?.id === "evaluating";
  const calc = evaluating ? (progress.calc ?? null) : null;
  // The evaluating stage fills its share as the server reports how far the baseline got.
  const within = calc?.fraction ?? 0;
  const overall = (bytes + stagesDone + within) / (progress.stages.length + 1);
  const finished = stagesDone === progress.stages.length;
  return (
    <div className="rounded-control border border-line bg-surface px-4 py-3">
      <div className="flex items-baseline justify-between gap-3 text-caption">
        <code className="truncate text-ink" title={progress.file_name}>
          {progress.file_name}
        </code>
        <span className="tnum shrink-0 text-ink-3">
          {progress.uploaded_bytes < progress.size_bytes
            ? `${dataSize(progress.uploaded_bytes)} of `
            : ""}
          {dataSize(progress.size_bytes)}, Scan {progress.scan_number}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={`Scan ${String(progress.scan_number)} progress`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(overall * 100)}
        {...(calc
          ? { "aria-valuetext": `${String(Math.round(overall * 100))}%, ${progressText(calc)}` }
          : {})}
        className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-3"
      >
        <div
          className="h-full bg-primary transition-[width] duration-[var(--dur-meter)]"
          style={{ width: `${String(overall * 100)}%` }}
        />
      </div>
      <ol className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 text-caption" aria-live="polite">
        {progress.stages.map((s) => (
          <li
            key={s.id}
            className={cn(
              "inline-flex items-center gap-1",
              s.state === "done"
                ? "text-band-low"
                : s.state === "active"
                  ? "font-medium text-ink"
                  : "text-ink-3",
            )}
          >
            {s.state === "done" ? <Check aria-hidden size={12} /> : null}
            {s.label}
            <span className="sr-only">
              {s.state === "done" ? ", done" : s.state === "active" ? ", in progress" : ", waiting"}
            </span>
          </li>
        ))}
      </ol>
      {calc ? (
        <CalcProgressView
          variant="block"
          label="Baseline evaluation progress"
          progress={calc}
          className="mt-2.5"
        />
      ) : null}
      {finished ? (
        <p className="mt-2 text-caption text-ink-2">Scan {progress.scan_number} is ready.</p>
      ) : null}
    </div>
  );
}
