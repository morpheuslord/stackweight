import { Select } from "@/components/ui/Field";
import { cn } from "@/lib/cn";
import type { PreviewLine } from "@/lib/definitions/preview";

interface PreviewProps {
  actions: string[];
  action: string;
  onAction: (a: string) => void;
  lines: PreviewLine[];
  scanLabel: string;
}

/** Runs the definition against the latest scan and shows the trace for one action. */
export function PreviewTrace({ actions, action, onAction, lines, scanLabel }: PreviewProps) {
  const warnings = lines.filter((l) => l.warning);
  return (
    <section
      aria-labelledby="preview-heading"
      className="rounded-panel border border-line bg-surface p-4"
    >
      <div className="flex items-center justify-between gap-3">
        <h2 id="preview-heading" className="type-heading text-lead">
          Preview against {scanLabel}
        </h2>
        <Select
          aria-label="Action to preview"
          value={action}
          onChange={(e) => {
            onAction(e.target.value);
          }}
          className="h-8 w-[170px] text-caption"
        >
          {actions.map((a) => (
            <option key={a} value={a}>
              {a}
            </option>
          ))}
        </Select>
      </div>
      <ol
        aria-label={`Trace for ${action}`}
        className="mt-3 rounded-control bg-surface-2 px-3 py-2.5 font-mono text-[12px] leading-relaxed"
      >
        {lines.map((l, i) => (
          <li
            key={i}
            style={{ paddingLeft: `${String(l.depth * 1.25)}rem` }}
            className={cn(l.warning ? "text-band-mid" : "text-ink")}
          >
            {l.text}
          </li>
        ))}
      </ol>
      {warnings.length ? (
        <p className="mt-2 rounded-control bg-band-mid-weak px-3 py-2 text-caption text-ink">
          {warnings.length === 1
            ? "One operation in this action reaches no resource in the scan. Its demand shows as unserved."
            : `${String(warnings.length)} operations in this action reach no resource in the scan. Their demand shows as unserved.`}
        </p>
      ) : null}
    </section>
  );
}
