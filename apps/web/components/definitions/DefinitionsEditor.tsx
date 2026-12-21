"use client";

import { useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { useDefinitionDiagnostics, useSaveDefinitions } from "@/lib/api/hooks/definitions";
import { useEvaluation, useGraph } from "@/lib/api/hooks/scans";
import type { DefinitionSet, DefinitionVersion, Scenario } from "@/lib/api/types";
import { previewTrace } from "@/lib/definitions/preview";
import {
  addDriver,
  lineOf,
  parse,
  readActions,
  readDrivers,
  readRelations,
  setActionRate,
  setDriverField,
  setRelationTarget,
  type DefDoc,
} from "@/lib/definitions/yamlDoc";
import { useDebouncedValue } from "@/lib/scenario/debounce";
import { ActionForm } from "./ActionForm";
import { DriverForm } from "./DriverForm";
import { PreviewTrace } from "./PreviewTrace";
import { RelationForm } from "./RelationForm";
import { ScriptEditor } from "./ScriptEditor";

interface EditorProps {
  projectId: string;
  set: DefinitionSet;
  scanId: string;
  scanLabel: string;
  baseline: Scenario | undefined;
  canWrite: boolean;
}

const ABOUT =
  "What your business does, what each action costs the infrastructure, and which resource handles it. The form and the script edit the same file.";

/** Which version is open, and who saved it when the name is known. */
function editing(version: DefinitionVersion | undefined): string {
  if (!version) return "Not saved yet";
  return version.created_by
    ? `Editing v${String(version.version)}, saved by ${version.created_by}`
    : `Editing v${String(version.version)}`;
}

/** Two views of one definition set: the input menu and the script edit the same YAML document. */
export function DefinitionsEditor({
  projectId,
  set,
  scanId,
  scanLabel,
  baseline,
  canWrite,
}: EditorProps) {
  const [text, setText] = useState(set.source_yaml);
  const [action, setAction] = useState("send_message");
  const [saved, setSaved] = useState<number | null>(null);
  const doc = useMemo(() => parse(text), [text]);
  const parsedOk = doc.errors.length === 0;
  const debounced = useDebouncedValue(text, 400);
  const diagnostics = useDefinitionDiagnostics(debounced, scanId);
  const graph = useGraph(scanId);
  const save = useSaveDefinitions(projectId, set.id);

  const drivers = useMemo(() => (parsedOk ? readDrivers(doc) : []), [doc, parsedOk]);
  const actions = useMemo(() => (parsedOk ? readActions(doc) : []), [doc, parsedOk]);
  const relations = useMemo(() => (parsedOk ? readRelations(doc) : []), [doc, parsedOk]);
  const targets = useMemo(
    () => [
      ...new Set(
        (graph.data?.resources ?? [])
          .filter((r) => !r.free && !r.derived)
          .map((r) => r.address.replace(/\[\d+\]$/, "[*]")),
      ),
    ],
    [graph.data],
  );
  const input = useMemo(() => {
    if (!baseline) return undefined;
    const values = Object.fromEntries(drivers.map((d) => [d.name, d.value]));
    return {
      ...baseline,
      load_inputs: {
        ...baseline.load_inputs,
        drivers: values,
        peak_factor: values.peak_factor ?? baseline.load_inputs.peak_factor,
      },
    };
  }, [baseline, drivers]);
  const evaluation = useEvaluation(scanId, baseline?.id, input);

  const edit = (fn: (d: DefDoc) => void) => {
    const next = parse(text);
    fn(next);
    setText(next.toString());
    setSaved(null);
  };
  const lineDiagnostics = (diagnostics.data ?? []).map((d) => ({
    ...d,
    line: d.path ? lineOf(doc, text, d.path) : null,
  }));
  const errors = lineDiagnostics.filter((d) => d.severity === "error").length + doc.errors.length;
  const warnings = lineDiagnostics.filter((d) => d.severity === "warning").length;
  const current = actions.find((a) => a.name === action) ?? actions[0];
  const version = set.versions[0];

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-[70ch]">
          <h1 className="type-heading text-display leading-none">{set.name}</h1>
          <p className="mt-2 text-ink-2">{set.description || ABOUT}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-caption text-ink-2">{editing(version)}</span>
          <span
            role="status"
            className={`rounded-chip px-2 py-1 text-caption font-medium ${errors ? "bg-band-high-weak text-band-high" : warnings ? "bg-band-mid-weak text-band-mid" : "bg-band-low-weak text-band-low"}`}
          >
            {errors} {errors === 1 ? "error" : "errors"}, {warnings}{" "}
            {warnings === 1 ? "warning" : "warnings"}
          </span>
          {canWrite ? (
            <Button
              variant="primary"
              disabled={errors > 0}
              pending={save.isPending}
              onClick={() => {
                save.mutate(text, {
                  onSuccess: (s) => {
                    setSaved(s.versions[0]?.version ?? null);
                  },
                });
              }}
            >
              Save as v{(version?.version ?? 0) + 1}
            </Button>
          ) : null}
        </div>
      </div>
      <ErrorNote error={save.error} />
      {saved ? (
        <p
          role="status"
          className="rounded-control bg-band-low-weak px-3 py-2 text-caption text-ink"
        >
          Saved as version {saved}. Scenarios that use the latest version pick it up on their next
          evaluation.
        </p>
      ) : null}
      {!parsedOk ? (
        <p
          role="alert"
          className="rounded-control bg-band-high-weak px-3 py-2 text-caption text-ink"
        >
          The script is not valid YAML, so the form is paused. Fix the script to edit with the form
          again.
        </p>
      ) : null}
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
        <div className="flex min-w-0 flex-col gap-5">
          <DriverForm
            drivers={drivers}
            onField={(n, f, v) => {
              edit((d) => {
                setDriverField(d, n, f, v);
              });
            }}
            onAdd={() => {
              edit((d) => {
                addDriver(d, `driver_${String(drivers.length + 1)}`);
              });
            }}
          />
          <ActionForm
            actions={actions}
            selected={current?.name ?? ""}
            onSelect={setAction}
            evaluation={evaluation.data}
            onRate={(n, r) => {
              edit((d) => {
                setActionRate(d, n, r);
              });
            }}
          />
          <RelationForm
            relations={relations}
            targets={targets}
            scanLabel={scanLabel}
            onTarget={(i, t) => {
              edit((d) => {
                setRelationTarget(d, i, t);
              });
            }}
          />
        </div>
        <div className="flex min-w-0 flex-col gap-5">
          <section
            aria-labelledby="script-heading"
            className="rounded-panel border border-line bg-surface p-4"
          >
            <div className="mb-3 flex items-baseline justify-between gap-3">
              <h2 id="script-heading" className="type-heading text-lead">
                Script
              </h2>
              <span className="text-caption text-ink-3">
                YAML with CEL expressions. No code runs on the server.
              </span>
            </div>
            <ScriptEditor
              value={text}
              onChange={(t) => {
                setText(t);
                setSaved(null);
              }}
              diagnostics={lineDiagnostics}
            />
          </section>
          {current && evaluation.data ? (
            <PreviewTrace
              actions={actions.map((a) => a.name)}
              action={current.name}
              onAction={setAction}
              scanLabel={scanLabel}
              lines={previewTrace(current, relations, evaluation.data, new Set(targets))}
            />
          ) : null}
        </div>
      </div>
    </div>
  );
}
