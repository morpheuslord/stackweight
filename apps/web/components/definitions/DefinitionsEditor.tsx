"use client";

import { useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { ApiError } from "@/lib/api/errors";
import { useDefinitionDiagnostics, useSaveDefinitions } from "@/lib/api/hooks/definitions";
import { useEvaluation, useGraph } from "@/lib/api/hooks/scans";
import type { DefinitionSet, DefinitionVersion, Scenario } from "@/lib/api/types";
import { previewTrace } from "@/lib/definitions/preview";
import {
  addDriver,
  lineOf,
  parse,
  textLike,
  readActions,
  readDrivers,
  readRelations,
  setActionRate,
  setDriverField,
  setRelationTarget,
  type DefDoc,
} from "@/lib/definitions/yamlDoc";
import {
  readServices,
  setRequestSize,
  setServicePrice,
  setStepField,
} from "@/lib/definitions/request";
import { useDebouncedValue } from "@/lib/scenario/debounce";
import { ActionForm } from "./ActionForm";
import { DriverForm } from "./DriverForm";
import { PreviewTrace } from "./PreviewTrace";
import { RelationForm } from "./RelationForm";
import { ServiceForm } from "./ServiceForm";
import { ScriptEditor } from "./ScriptEditor";

interface EditorProps {
  projectId: string;
  set: DefinitionSet;
  /** The scan it is tried against; empty in a project without one. */
  scanId: string;
  scanLabel: string | null;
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
  // The version the text was made from. The set itself can move on while somebody types here.
  const [edited, setEdited] = useState(set.latest);
  const [action, setAction] = useState("send_message");
  const [saved, setSaved] = useState<number | null>(null);
  const doc = useMemo(() => parse(text), [text]);
  const parsedOk = doc.errors.length === 0;
  const debounced = useDebouncedValue(text, 400);
  const diagnostics = useDefinitionDiagnostics(debounced, scanId || undefined);
  const graph = useGraph(scanId);
  const save = useSaveDefinitions(projectId, set.id);

  const drivers = useMemo(() => (parsedOk ? readDrivers(doc) : []), [doc, parsedOk]);
  const actions = useMemo(() => (parsedOk ? readActions(doc) : []), [doc, parsedOk]);
  const services = useMemo(() => (parsedOk ? readServices(doc) : []), [doc, parsedOk]);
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
    setText(textLike(next, text));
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
      <div className="page-head mb-0">
        <div className="min-w-0 max-w-[70ch] flex-1">
          <p className="eyebrow">definitions · {set.name}</p>
          <h1 className="page-title mt-1.5">Definitions</h1>
          <p className="lede mt-1.5">{set.description || ABOUT}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="badge soft">{editing(version)}</span>
          <span role="status" className={`badge ${errors ? "err" : warnings ? "warn" : "ok"}`}>
            {errors} {errors === 1 ? "error" : "errors"}, {warnings}{" "}
            {warnings === 1 ? "warning" : "warnings"}
          </span>
          {canWrite ? (
            <Button
              variant="primary"
              disabled={errors > 0}
              className="ml-1"
              pending={save.isPending}
              onClick={() => {
                save.mutate(
                  { yaml: text, ...(edited ? { edited } : {}) },
                  {
                    onSuccess: (s) => {
                      setSaved(s.versions[0]?.version ?? null);
                      setEdited(s.latest);
                    },
                    onError: (e) => {
                      // Told once that there is a newer one, saving again is a decision.
                      if (e instanceof ApiError && e.code === "not_latest")
                        setEdited(e.problem.latest);
                    },
                  },
                );
              }}
            >
              Save as v{(version?.version ?? 0) + 1}
            </Button>
          ) : null}
        </div>
      </div>
      <ErrorNote error={save.error} />
      {saved ? (
        <p role="status" className="note">
          Saved as version {saved}. Scenarios that use the latest version pick it up on their next
          evaluation.
        </p>
      ) : null}
      {!parsedOk ? (
        <p role="alert" className="note err">
          The script is not valid YAML, so the form is paused. Fix the script to edit with the form
          again.
        </p>
      ) : null}
      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-5">
          <section aria-labelledby="script-heading" className="sheet overflow-hidden">
            <div className="flex items-baseline justify-between gap-3 border-b border-line px-[18px] py-3">
              <h2 id="script-heading" className="text-h3 font-semibold">
                Script
              </h2>
              <span className="text-caption text-ink-3">
                YAML with CEL expressions. No code runs on the server.
              </span>
            </div>
            <div className="p-2">
              <ScriptEditor
                value={text}
                onChange={(t) => {
                  setText(t);
                  setSaved(null);
                }}
                diagnostics={lineDiagnostics}
              />
            </div>
          </section>
          {scanLabel === null ? (
            <p className="note">
              Nothing has been scanned yet, so there are no resources to send this to. The numbers
              can be set and saved already; the first scan uses them.
            </p>
          ) : current && evaluation.data ? (
            <PreviewTrace
              actions={actions.map((a) => a.name)}
              action={current.name}
              onAction={setAction}
              scanLabel={scanLabel}
              lines={previewTrace(current, relations, evaluation.data, new Set(targets))}
            />
          ) : null}
        </div>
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
            onSize={(n, f, v) => {
              edit((d) => {
                setRequestSize(d, n, f, v);
              });
            }}
            onStep={(n, i, f, v) => {
              edit((d) => {
                setStepField(d, n, i, f, v);
              });
            }}
          />
          <ServiceForm
            services={services}
            onPrice={(n, f, v) => {
              edit((d) => {
                setServicePrice(d, n, f, v);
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
      </div>
    </div>
  );
}
