"use client";

import { Component, useEffect, useId, useState, type ComponentType, type ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { inlineStylesAllowed, reloadOnceForEditor } from "@/lib/definitions/inlineStyles";
import type { MonacoSourceProps } from "./MonacoSource";

type MonacoComponent = ComponentType<MonacoSourceProps>;

const loadBundledMonaco = () => import("./MonacoSource").then((m) => m.MonacoSource);

type Fallback = "unsupported" | "loading" | "failed" | "blocked";

function initialState(): Fallback {
  return typeof window !== "undefined" && typeof window.Worker === "function"
    ? "loading"
    : "unsupported";
}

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
 * A source file in the same Monaco editor the definitions use, or a plain textarea when the
 * browser cannot run it (tests, or the editor did not load). Both edit the same text.
 */
export function SourceEditor({
  scanId,
  path,
  language,
  value,
  onChange,
  readOnly = false,
  loadMonaco = loadBundledMonaco,
}: Omit<MonacoSourceProps, "describedBy" | "readOnly"> & {
  readOnly?: boolean;
  loadMonaco?: () => Promise<MonacoComponent>;
}) {
  const [fallback, setFallback] = useState<Fallback>(initialState);
  const [Monaco, setMonaco] = useState<MonacoComponent | null>(null);
  const hintId = useId();

  useEffect(() => {
    if (fallback !== "loading") return;
    let live = true;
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

  return (
    <div className="flex h-full flex-col">
      {Monaco ? (
        <MonacoBoundary
          onError={() => {
            setMonaco(null);
            setFallback("failed");
          }}
        >
          <Monaco
            scanId={scanId}
            path={path}
            language={language}
            value={value}
            onChange={onChange}
            readOnly={readOnly}
            describedBy={hintId}
          />
        </MonacoBoundary>
      ) : (
        <textarea
          aria-label={`${path}, source file${readOnly ? ", read only" : ""}`}
          value={value}
          readOnly={readOnly}
          spellCheck={false}
          wrap="off"
          onChange={(e) => {
            onChange(e.target.value);
          }}
          className="h-full min-h-[420px] w-full resize-none rounded-control bg-code-bg px-3 py-3 font-mono text-[12.5px] leading-[19px] whitespace-pre text-code-ink caret-white outline-none focus-visible:outline-2 focus-visible:outline-[var(--focus)]"
        />
      )}
      {Monaco ? (
        <p id={hintId} className="mt-2 text-caption text-ink-3">
          Press Escape, then Tab, to move focus out of the editor.
        </p>
      ) : null}
      {fallback === "failed" || fallback === "blocked" ? (
        <div role="status" className="mt-2 flex flex-wrap items-center gap-2 text-caption">
          <span className="text-ink-2">
            {fallback === "failed"
              ? "The code editor did not load, so the file is shown as plain text."
              : "The code editor needs a fresh load of this page, so the file is shown as plain text until then."}
          </span>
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
    </div>
  );
}
