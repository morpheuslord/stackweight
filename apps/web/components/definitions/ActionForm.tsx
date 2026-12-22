"use client";

import { Panel } from "@/components/ui/Panel";
import type { Evaluation } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import type { ActionDef } from "@/lib/definitions/yamlDoc";
import { count } from "@/lib/format";

interface ActionFormProps {
  actions: ActionDef[];
  selected: string;
  onSelect: (name: string) => void;
  evaluation: Evaluation | undefined;
  onRate: (name: string, rate: string) => void;
}

/** Actions: the open one shows its rate expression and the operations each event causes. */
export function ActionForm({ actions, selected, onSelect, evaluation, onRate }: ActionFormProps) {
  return (
    <Panel ruled title="Actions">
      <ul className="flex flex-col gap-2">
        {actions.map((a) => {
          const open = a.name === selected;
          const rate = evaluation?.load.actions[a.name];
          return (
            <li
              key={a.name}
              className={cn("rounded-control border", open ? "border-ink" : "border-line")}
            >
              <button
                type="button"
                aria-expanded={open}
                onClick={() => {
                  onSelect(a.name);
                }}
                className="flex w-full items-baseline justify-between gap-3 px-3 py-2 text-left"
              >
                <span className="font-mono text-caption font-medium text-ink">{a.name}</span>
                <span className="text-caption text-ink-3">
                  {rate === undefined ? "" : `${count(rate)} events/s now`}
                </span>
              </button>
              {open ? <ActionDetail action={a} onRate={onRate} /> : null}
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}

function ActionDetail({
  action,
  onRate,
}: {
  action: ActionDef;
  onRate: (name: string, rate: string) => void;
}) {
  const id = `rate-${action.name}`;
  return (
    <div className="flex flex-col gap-2 border-t border-line px-3 py-3">
      <label htmlFor={id} className="text-caption text-ink-2">
        Rate (events per second), a CEL expression
      </label>
      <input
        id={id}
        value={action.rate}
        onChange={(e) => {
          onRate(action.name, e.target.value);
        }}
        className="h-9 rounded-control border border-line-strong bg-surface px-2.5 font-mono text-caption"
      />
      <p className="text-caption text-ink-2">Each event causes</p>
      <ul className="flex flex-wrap gap-1.5">
        {Object.entries(action.ops).map(([op, amount]) => (
          <li
            key={op}
            className="rounded-chip border border-line bg-surface-2 px-1.5 py-0.5 font-mono text-micro text-ink"
          >
            {op} {String(amount)}
          </li>
        ))}
      </ul>
      {action.latency_ms !== null ? (
        <p className="text-caption text-ink-3">
          Latency {action.latency_ms} ms, used for connections and memory (rate × latency).
        </p>
      ) : null}
    </div>
  );
}
