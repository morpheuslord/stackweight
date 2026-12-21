"use client";

import { useRef, type UIEvent } from "react";
import type { LineDiagnostic } from "@/lib/definitions/lineDiagnostic";
import { cn } from "@/lib/cn";

interface TextScriptProps {
  value: string;
  onChange: (text: string) => void;
  diagnostics: LineDiagnostic[];
}

/**
 * The plain text fallback of the script editor: a textarea with line numbers, and lines that
 * carry a diagnostic underlined in a layer under the text. Used in tests (no web workers) and
 * when Monaco cannot load.
 */
export function TextScript({ value, onChange, diagnostics }: TextScriptProps) {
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
  );
}
