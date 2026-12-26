"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { NumberField } from "@/components/ui/NumberField";
import { QueryState } from "@/components/ui/QueryState";
import { useDefinitionSet, useSaveDefinitions } from "@/lib/api/hooks/definitions";
import type { DriverDef } from "@/lib/definitions/yamlDoc";
import { parse, readDrivers, setDriverField, textLike } from "@/lib/definitions/yamlDoc";
import { lineDiff } from "@/lib/history/diff";
import { toast } from "@/lib/toast";
import { DiffLines } from "./LoadVersionsScreen";

/** "images_per_user" reads as "Images per user, each second". */
export function driverLabel(d: Pick<DriverDef, "name" | "kind" | "every">): string {
  const text = d.name.replaceAll("_", " ");
  const words = text.charAt(0).toUpperCase() + text.slice(1);
  return d.kind === "rate" && d.every ? `${words}, each ${d.every}` : words;
}

/** The numbers of the load definition as plain fields; a save makes the next version. */
export function ChangeLoadDialog({
  base,
  projectId,
  next,
  onClose,
}: {
  base: string;
  projectId: string;
  next: number;
  onClose: () => void;
}) {
  const set = useDefinitionSet(projectId);
  const save = useSaveDefinitions(projectId, set.data?.id ?? "");
  const [values, setValues] = useState<Record<string, number>>({});
  const [message, setMessage] = useState("");
  const source = set.data?.source_yaml ?? "";
  const drivers = useMemo(() => (source ? readDrivers(parse(source)) : []), [source]);
  const edited = useMemo(() => {
    const doc = parse(source);
    for (const d of drivers) {
      const v = values[d.name];
      if (v !== undefined && v !== d.value) setDriverField(doc, d.name, "value", v);
    }
    return textLike(doc, source);
  }, [source, drivers, values]);
  const lines = lineDiff(source, edited);
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        width={560}
        title="Change the load"
        description="The numbers behind your load. Scans you already have keep the version they were worked out with."
      >
        <QueryState query={set} what="the load definition" rows={3}>
          <form
            noValidate
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (!lines.length) return;
              save.mutate(
                {
                  yaml: edited,
                  ...(message.trim() ? { message: message.trim() } : {}),
                  ...(set.data?.latest ? { edited: set.data.latest } : {}),
                },
                {
                  onSuccess: () => {
                    toast({ title: `Saved as load v${String(next)}`, tone: "ok" });
                    onClose();
                  },
                },
              );
            }}
          >
            {drivers.length ? (
              <div className="grid gap-3 sm:grid-cols-2">
                {drivers.map((d) => (
                  <Field key={d.name} label={driverLabel(d)}>
                    {({ id }) => (
                      <NumberField
                        id={id}
                        value={values[d.name] ?? d.value}
                        onCommit={(v) => {
                          setValues({ ...values, [d.name]: v });
                        }}
                      />
                    )}
                  </Field>
                ))}
              </div>
            ) : (
              <p className="text-control text-ink-2">
                This definition has no numbers of its own. Open the editor to add some.
              </p>
            )}
            {lines.length ? <DiffLines lines={lines} /> : null}
            <Field label="What did you change?">
              {({ id }) => (
                <Input
                  id={id}
                  value={message}
                  maxLength={500}
                  placeholder="Plan for the evening peak"
                  onChange={(e) => {
                    setMessage(e.target.value);
                  }}
                />
              )}
            </Field>
            <ErrorNote error={save.error} />
            <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
              <Link className="link mr-auto text-control" href={`${base}/definitions`}>
                Open the full editor
              </Link>
              <Button onClick={onClose}>Not now</Button>
              <Button
                type="submit"
                variant="primary"
                pending={save.isPending}
                disabled={!lines.length}
              >
                Save as load v{next}
              </Button>
            </div>
          </form>
        </QueryState>
      </DialogContent>
    </Dialog>
  );
}
