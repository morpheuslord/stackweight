import { useState } from "react";
import { Delta } from "@/components/history/parts";
import { QueryState } from "@/components/ui/QueryState";
import { Tabs } from "@/components/ui/Tabs";
import { useCodeChange } from "@/lib/api/hooks/history";
import type { CodeFile, CodeLine } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { plural } from "@/lib/history/format";
import type { Side } from "@/lib/history/sides";

type Colours = "plain" | "git";
const KEY = "stackweight.code-colours";

function saved(): Colours {
  try {
    return window.localStorage.getItem(KEY) === "git" ? "git" : "plain";
  } catch {
    return "plain";
  }
}

const NEW: Record<CodeFile["status"], string> = {
  added: " (new file)",
  removed: " (removed)",
  changed: "",
};

/** The lines that changed, each with what it did to the price. */
export function CodeTab({ projectId, from, to }: { projectId: string; from: Side; to: Side }) {
  const code = useCodeChange(projectId, from.ref, to.ref);
  const [colours, setColours] = useState<Colours>(saved);
  const files = code.data?.files ?? [];
  return (
    <section
      className={cn("sheet", colours === "git" && "hx-git")}
      aria-label="Code that changed"
      data-settle
    >
      <div className="hx-tools justify-between">
        <span className="font-medium">{plural(files.length, "file")}</span>
        <span className="flex flex-wrap items-center gap-2">
          <span className="text-caption text-ink-3">Line colours</span>
          <Tabs
            idBase="hx-code"
            label="Line colours"
            size="sm"
            items={[
              { id: "plain", label: "Black and white" },
              { id: "git", label: "Git green and red" },
            ]}
            value={colours}
            onChange={(c) => {
              setColours(c);
              try {
                window.localStorage.setItem(KEY, c);
              } catch {
                // Private windows may refuse storage; the choice then lasts for this view.
              }
            }}
          />
        </span>
      </div>
      <div
        role="tabpanel"
        id={`hx-code-panel-${colours}`}
        aria-labelledby={`hx-code-tab-${colours}`}
      >
        <QueryState query={code} what="the code">
          {files.length ? (
            files.map((f) => <File key={f.path} file={f} />)
          ) : (
            <p className="px-5 py-6 text-control text-ink-2">
              No file changed between these two scans.
            </p>
          )}
        </QueryState>
      </div>
      <p className="hx-foot">
        {code.data?.source === "settings"
          ? "The code of these scans wasn't kept, so the lines are rebuilt from the settings they hold. To see your own lines from the next scan on, a maintainer can keep uploaded files in the project's settings, and allow the agent to send code on the Agent page."
          : "These are the files that were sent. Who may only view the project sees lines rebuilt from the settings."}
      </p>
    </section>
  );
}

function File({ file }: { file: CodeFile }) {
  return (
    <section className="hx-file">
      <h3>
        <span>
          {file.path}
          {NEW[file.status]}
        </span>
        <Delta value={file.usd ?? 0} className={file.usd === null ? "hidden" : ""} />
      </h3>
      {file.hunks.map((h, i) => {
        let before = h.before_start;
        let after = h.after_start;
        return (
          <div key={`${String(h.before_start)}-${String(h.after_start)}`}>
            {i > 0 ? (
              <p className="hx-gap" aria-hidden>
                ...
              </p>
            ) : null}
            {h.lines.map((l, k) => {
              const a = l.op === "+" ? null : before++;
              const b = l.op === "-" ? null : after++;
              return <Line key={k} line={l} before={a} after={b} />;
            })}
          </div>
        );
      })}
    </section>
  );
}

const SIGN = { "+": "+", "-": "−", " ": "" } as const;
const SAID = { "+": "Added: ", "-": "Removed: ", " ": "" } as const;

function Line({
  line: l,
  before,
  after,
}: {
  line: CodeLine;
  before: number | null;
  after: number | null;
}) {
  return (
    <div className={cn("hx-line", l.op === "+" && "plus", l.op === "-" && "minus")}>
      <span className="no" aria-hidden>
        {before}
      </span>
      <span className="no" aria-hidden>
        {after}
      </span>
      <span className="sign" aria-hidden>
        {SIGN[l.op]}
      </span>
      <pre>
        {l.op === " " ? null : <span className="sr-only">{SAID[l.op]}</span>}
        {l.text}
      </pre>
      <span className="effect">
        {l.usd === null ? null : Math.abs(l.usd) < 0.005 ? (
          <span className="text-ink-3">no price of its own</span>
        ) : (
          <Delta value={l.usd} />
        )}
      </span>
    </div>
  );
}
