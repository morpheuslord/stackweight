"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { KINDS, amountProblem, kindOf, plainAmount } from "@/lib/alerts";
import type { AlertKind, AlertRule } from "@/lib/api/alerts-source";
import { useSaveRule } from "@/lib/api/hooks/alerts";
import { toast } from "@/lib/toast";

/** Add an alert, or change the limit of one. */
export function RuleDialog({
  projectId,
  rule,
  onClose,
}: {
  projectId: string;
  rule: AlertRule | null;
  onClose: () => void;
}) {
  const save = useSaveRule(projectId);
  const [kind, setKind] = useState<AlertKind>(rule?.kind ?? "cost_rise");
  const [amount, setAmount] = useState(rule?.amount ?? "");
  const [percent, setPercent] = useState(rule?.percent ?? false);
  const [tried, setTried] = useState(false);
  const words = kindOf(kind);
  const problem = amountProblem(kind, amount);
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        title={rule ? words.title : "New alert"}
        description={
          rule ? "A new limit starts it afresh." : "It looks at the newest scan of the main branch."
        }
      >
        <form
          noValidate
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            setTried(true);
            if (problem) return;
            save.mutate(
              {
                id: rule?.id ?? null,
                input: {
                  kind,
                  amount: words.unit ? plainAmount(amount) : null,
                  percent: kind === "cost_rise" && percent,
                },
              },
              {
                onSuccess: () => {
                  toast({ title: rule ? "The alert is changed" : "The alert is on", tone: "ok" });
                  onClose();
                },
              },
            );
          }}
        >
          {rule ? null : (
            <fieldset className="field">
              <legend className="field-label">What to watch</legend>
              <div className="flex flex-col gap-1.5">
                {KINDS.map((k) => (
                  <label
                    key={k.id}
                    className={`flex cursor-pointer items-start gap-3 rounded-control border px-3.5 py-2.5 ${k.id === kind ? "border-ink" : "border-line-2"}`}
                  >
                    <input
                      type="radio"
                      name="kind"
                      className="mt-1 accent-[var(--ink)]"
                      checked={k.id === kind}
                      onChange={() => {
                        setKind(k.id);
                        setAmount("");
                        setTried(false);
                      }}
                    />
                    <span>
                      <span className="block font-medium">{k.title}</span>
                      <span className="block text-caption text-ink-3">{k.about}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          {words.unit ? (
            <div className="flex items-start gap-2">
              <Field
                label={words.field ?? ""}
                hint={words.hint}
                error={tried ? problem : undefined}
                className="flex-1"
              >
                {({ id, describedBy, invalid }) => (
                  <Input
                    id={id}
                    inputMode="decimal"
                    value={amount}
                    aria-describedby={describedBy}
                    aria-invalid={invalid}
                    onChange={(e) => {
                      setAmount(e.target.value);
                    }}
                  />
                )}
              </Field>
              {kind === "cost_rise" ? (
                <Field label="In" className="w-40">
                  {({ id }) => (
                    <Select
                      id={id}
                      value={percent ? "percent" : "usd"}
                      onChange={(e) => {
                        setPercent(e.target.value === "percent");
                      }}
                    >
                      <option value="usd">dollars a month</option>
                      <option value="percent">percent</option>
                    </Select>
                  )}
                </Field>
              ) : null}
            </div>
          ) : null}
          <ErrorNote error={save.error} />
          <div className="flex justify-end gap-2 border-t border-line pt-4">
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" pending={save.isPending}>
              {rule ? "Save" : "Turn it on"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
