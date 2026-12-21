"use client";

import { Component, useEffect, useId, useState, type ComponentType, type ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";
import { inlineStylesAllowed, reloadOnceForEditor } from "@/lib/definitions/inlineStyles";
import type { LineDiagnostic } from "@/lib/definitions/lineDiagnostic";
import type { MonacoScriptProps } from "./MonacoScript";
import { TextScript } from "./TextScript";

export type { LineDiagnostic } from "@/lib/definitions/lineDiagnostic";

type MonacoComponent = ComponentType<MonacoScriptProps>;

interface ScriptEditorProps {
  value: string;
  onChange: (text: string) => void;
  diagnostics: LineDiagnostic[];
  /** Loads the Monaco editor. Tests pass a fake; the default loads the bundled chunk. */
  loadMonaco?: () => Promise<MonacoComponent>;
}

const loadBundledMonaco = () => import("./MonacoScript").then((m) => m.MonacoScript);

/**
 * Why the plain text editor is showing. `unsupported`: no web workers (tests run in jsdom),
 * and no note is shown. `loading`: Monaco's chunk is on its way. The other two show a note.
 */
type Fallback = "unsupported" | "loading" | "failed" | "blocked";

function initialState(): Fallback {
  return typeof window !== "undefined" && typeof window.Worker === "function"
    ? "loading"
    : "unsupported";
}

const NOTES: Record<"failed" | "blocked", string> = {
  failed: "The code editor did not load, so the script is shown as plain text.",
  blocked:
    "The code editor needs a fresh load of this page, so the script is shown as plain text until then.",
};

class MonacoBoundary extends Component<{ onError: () => void; children: ReactNode }> {
  override state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  override componentDidCatch() {
    this.props.onError();
  }

  override render() {
    return this.state.failed ? null : this.props.children;
  }
}

/**
 * The script view of the definition set. Monaco (YAML highlighting, schema checks, the
 * server's diagnostics as markers) when the browser can run it; otherwise a plain textarea
 * with the same diagnostics. Both edit the same text, so the form and the document model in
 * lib/definitions work the same way with either.
 */
export function ScriptEditor({
  value,
  onChange,
  diagnostics,
  loadMonaco = loadBundledMonaco,
}: ScriptEditorProps) {
  const [fallback, setFallback] = useState<Fallback>(initialState);
  const [Monaco, setMonaco] = useState<MonacoComponent | null>(null);
  const hintId = useId();

  useEffect(() => {
    if (fallback !== "loading") return;
    let live = true;
    // Reached by client-side navigation under another page's policy, Monaco's styles would be
    // refused: load this page anew once, and keep the textarea if that does not help.
    const attempt: Promise<MonacoComponent | "blocked"> = inlineStylesAllowed()
      ? loadMonaco()
      : Promise.resolve("blocked");
    attempt.then(
      (result) => {
        if (!live) return;
        if (result !== "blocked") setMonaco(() => result);
        else if (!reloadOnceForEditor()) setFallback("blocked");
      },
      () => {
        if (live) setFallback("failed");
      },
    );
    return () => {
      live = false;
    };
  }, [fallback, loadMonaco]);

  const note = fallback === "failed" || fallback === "blocked" ? NOTES[fallback] : null;

  return (
    <div className="flex flex-col">
      {Monaco ? (
        <MonacoBoundary
          onError={() => {
            setMonaco(null);
            setFallback("failed");
          }}
        >
          <Monaco
            value={value}
            onChange={onChange}
            diagnostics={diagnostics}
            describedBy={hintId}
          />
        </MonacoBoundary>
      ) : (
        <TextScript value={value} onChange={onChange} diagnostics={diagnostics} />
      )}
      {Monaco ? (
        <p id={hintId} className="mt-2 text-caption text-ink-3">
          Press Escape, then Tab, to move focus out of the editor.
        </p>
      ) : null}
      {note ? (
        <div role="status" className="mt-2 flex flex-wrap items-center gap-2 text-caption">
          <span className="text-ink-2">{note}</span>
          {fallback === "blocked" ? (
            <Button
              onClick={() => {
                window.location.reload();
              }}
            >
              Reload page
            </Button>
          ) : null}
        </div>
      ) : null}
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
