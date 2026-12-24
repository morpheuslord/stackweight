"use client";

import type { RequestDef, StepDef, StepField } from "@/lib/definitions/request";
import { KIND_WORDS } from "@/lib/diagram/requests";
import { humanise } from "@/lib/summary/names";

const FIELD =
  "h-8 w-full min-w-0 rounded-control border border-line-strong bg-surface px-2 font-mono text-[12px]";

const stepWords = (s: StepDef): string => s.label ?? KIND_WORDS[s.kind] ?? humanise(s.kind);

interface RequestFormProps {
  action: string;
  request: RequestDef;
  onSize: (field: "body" | "reply", value: string) => void;
  onStep: (step: number, field: StepField, value: string) => void;
}

/** What one request does, step by step. An empty box means Stackweight's assumed value. */
export function RequestForm({ action, request, onSize, onStep }: RequestFormProps) {
  return (
    <div className="flex flex-col gap-2 border-t border-line pt-3">
      <p className="text-caption text-ink-2">
        Request{request.way.length ? ": " : ""}
        <span className="text-ink">{request.way.join(", then ")}</span>
      </p>
      {request.way.length ? (
        <div className="grid grid-cols-2 gap-2">
          {(["body", "reply"] as const).map((field) => (
            <label key={field} className="text-micro text-ink-3">
              {field === "body" ? "Bytes from the client" : "Bytes sent back"}
              <input
                value={request[field]}
                onChange={(e) => {
                  onSize(field, e.target.value);
                }}
                className={`${FIELD} mt-1 text-ink`}
              />
            </label>
          ))}
        </div>
      ) : null}
      <table className="w-full table-fixed text-caption">
        <caption className="sr-only">Steps of {action}</caption>
        <colgroup>
          <col />
          <col className="w-[76px]" />
          <col className="w-[76px]" />
          <col className="w-[76px]" />
        </colgroup>
        <thead>
          <tr className="text-left text-micro text-ink-3">
            <th scope="col" className="py-1 font-medium">
              Step
            </th>
            <th scope="col" className="px-1 py-1 font-medium">
              Time
            </th>
            <th scope="col" className="px-1 py-1 font-medium">
              Sends
            </th>
            <th scope="col" className="px-1 py-1 font-medium">
              Receives
            </th>
          </tr>
        </thead>
        <tbody>
          {request.steps.map((s) => {
            const compute = s.kind === "compute";
            const fields: StepField[] = compute ? ["time"] : ["wait", "send", "receive"];
            const name = stepWords(s);
            return (
              <tr key={s.index} className="border-t border-line align-top">
                <th scope="row" className="py-1.5 pr-2 text-left font-normal">
                  <span className="block text-ink">{name}</span>
                  {s.target ? (
                    <span className="block font-mono text-micro break-all text-ink-3">
                      {s.target}
                    </span>
                  ) : null}
                  {s.notes.length ? (
                    <span className="block text-micro text-ink-3">{s.notes.join(", ")}</span>
                  ) : null}
                </th>
                {fields.map((f) => (
                  <td key={f} className="px-1 py-1.5">
                    <input
                      aria-label={`${name}, step ${String(s.index + 1)}: ${
                        f === "time" || f === "wait" ? "time" : f === "send" ? "sends" : "receives"
                      }`}
                      value={s.values[f]}
                      placeholder="assumed"
                      onChange={(e) => {
                        onStep(s.index, f, e.target.value);
                      }}
                      className={FIELD}
                    />
                  </td>
                ))}
                {compute ? <td colSpan={2} /> : null}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
