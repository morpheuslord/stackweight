"use client";

import { useRef, type UIEvent } from "react";
import type { Diagnostic } from "@/lib/api/types";
import { cn } from "@/lib/cn";

export interface LineDiagnostic extends Diagnostic {
  line: number | null;
}

interface ScriptEditorProps {
  value: string;
  onChange: (text: string) => void;
  diagnostics: LineDiagnostic[];
}

/**
 * The script view of the definition set: a plain text editor with line numbers, and lines
 * that carry a diagnostic underlined in a layer under the text. Monaco with the YAML schema
 * is the planned replacement; the document model in lib/definitions stays the same.
 */
export function ScriptEditor({ value, onChange, diagnostics }: ScriptEditorProps) {
  const gutter = useRef<HTMLDivElement>(null);
  const under = useRef<HTMLPreElement>(null);
  const lines = value.split("\n");
  const byLine = new Map(diagnostics.filter((d) => d.line !== null).map((d) => [d.line, d]));
  const sync = (e: UIEvent<HTMLTextAreaElement>) => {
    const t = e.currentTarget.scrollTop;
    if (gutter.current) gutter.current.scrollTop = t;
    if (under.current) {
      under.current.scrollTop = t;
      under.current.scrollLeft = e.currentTarget.scrollLeft;
    }
  };
  const lineClass = "h-[19px] leading-[19px]";
  return (
    <div className="flex flex-col">
      <div className="relative flex h-[420px] overflow-hidden rounded-control bg-code-bg font-mono text-[12.5px]">
        <div
          ref={gutter}
          aria-hidden
          className="w-11 shrink-0 overflow-hidden border-r border-white/10 py-3 pr-2 text-right text-code-muted select-none"
        >
          {lines.map((_, i) => (
            <div
              key={i}
              className={cn(lineClass, byLine.has(i + 1) && "font-semibold text-[var(--band-mid)]")}
            >
              {i + 1}
            </div>
          ))}
        </div>
        <div className="relative min-w-0 flex-1">
          <pre
            ref={under}
            aria-hidden
            className="pointer-events-none absolute inset-0 overflow-hidden px-3 py-3 whitespace-pre text-transparent"
          >
            {lines.map((l, i) => {
              const d = byLine.get(i + 1);
              return (
                <div
                  key={i}
                  data-line={i + 1}
                  data-diagnostic={d?.severity}
                  className={cn(
                    lineClass,
                    d && "bg-white/5 underline decoration-wavy underline-offset-4",
                    d?.severity === "error"
                      ? "decoration-[var(--band-high)]"
                      : "decoration-[var(--band-mid)]",
                  )}
                >
                  {l || " "}
                </div>
              );
            })}
          </pre>
          <textarea
            aria-label="Definition script, YAML"
            value={value}
            spellCheck={false}
            onChange={(e) => {
              onChange(e.target.value);
            }}
            onScroll={sync}
            wrap="off"
            className="absolute inset-0 resize-none overflow-auto bg-transparent px-3 py-3 leading-[19px] whitespace-pre text-code-ink caret-white outline-none focus-visible:outline-2 focus-visible:outline-[var(--focus)]"
          />
        </div>
      </div>
      <ul aria-live="polite" aria-label="Problems" className="mt-2 flex flex-col gap-1">
        {diagnostics.map((d) => (
          <li
            key={`${d.path}-${d.message}`}
            className={cn(
              "rounded-control px-3 py-2 text-caption",
              d.severity === "error" ? "bg-band-high-weak text-ink" : "bg-band-mid-weak text-ink",
            )}
          >
            <span
              className={cn(
                "font-semibold",
                d.severity === "error" ? "text-band-high" : "text-band-mid",
              )}
            >
              {d.severity === "error" ? "Error" : "Warning"}
              {d.line ? ` on line ${String(d.line)}` : ""}:
            </span>{" "}
            {d.message}
          </li>
        ))}
      </ul>
    </div>
  );
}
