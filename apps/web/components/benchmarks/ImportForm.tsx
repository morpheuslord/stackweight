"use client";

import { FileUp } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { usePreviewImport, useSaveImport } from "@/lib/api/hooks/benchmarks";
import { capacityText } from "@/lib/benchmarks/format";
import { TOOLS, type BenchmarkImportInput, type BenchmarkTool } from "@/lib/benchmarks/types";
import { cn } from "@/lib/cn";
import { dimensionName } from "@/lib/dimensions";
import { PROVIDER_NAMES, providerLabel } from "@/lib/providers";
import { now } from "@/lib/now";

const MAX_FILE_BYTES = 1_000_000;

function Step({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <fieldset className="flex flex-col gap-3 border-t border-line pt-4 first:border-t-0 first:pt-0">
      <legend className="float-left mb-1 flex w-full items-center gap-2 text-caption font-semibold text-ink">
        <span
          aria-hidden
          className="grid size-5 place-items-center rounded-full border border-line-strong font-mono text-micro text-ink-2"
        >
          {n}
        </span>
        {title}
      </legend>
      <div className="clear-both flex flex-col gap-3">{children}</div>
    </fieldset>
  );
}

/**
 * Turns a pgbench, sysbench, k6 or JMeter run into project entries. Reading shows the parsed
 * figures first; nothing is stored until the person saves them.
 */
export function ImportForm({ projectId }: { projectId: string }) {
  const toolName = useId();
  const [tool, setTool] = useState<BenchmarkTool>("pgbench");
  const [provider, setProvider] = useState("aws");
  const [type, setType] = useState("");
  const [attrKey, setAttrKey] = useState("");
  const [attrValue, setAttrValue] = useState("");
  const [retrieved, setRetrieved] = useState(() => now().toISOString().slice(0, 10));
  const [output, setOutput] = useState("");
  const [fileError, setFileError] = useState<string | null>(null);
  const [saved, setSaved] = useState<number | null>(null);
  const preview = usePreviewImport(projectId);
  const save = useSaveImport(projectId);
  const spec = TOOLS.find((t) => t.id === tool) ?? TOOLS[0];

  const input = (): BenchmarkImportInput => {
    const match: Record<string, string> = { provider, type: type.trim() };
    if (attrKey.trim() && attrValue.trim()) match[attrKey.trim()] = attrValue.trim();
    return { tool, output, match, retrieved };
  };

  const changed = () => {
    preview.reset();
    save.reset();
    setSaved(null);
  };

  const onRead = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    changed();
    preview.mutate(input());
  };

  const onFile = async (file: File | undefined) => {
    setFileError(null);
    if (!file) return;
    if (file.size > MAX_FILE_BYTES) {
      setFileError("The file is larger than 1 MB. Export the summary only.");
      return;
    }
    setOutput(await file.text());
    changed();
  };

  const entries = preview.data ?? [];

  return (
    <form onSubmit={onRead} className="flex flex-col gap-4" aria-label="Import benchmark results">
      <Step n={1} title="Tool">
        <div role="radiogroup" aria-label="Tool" className="grid grid-cols-4 gap-1">
          {TOOLS.map((t) => (
            <label
              key={t.id}
              className={cn(
                "relative grid h-9 cursor-pointer place-items-center rounded-control border text-caption font-medium",
                "has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-[var(--focus)]",
                tool === t.id
                  ? "border-ink bg-surface-3 text-ink"
                  : "border-line-strong text-ink-2 hover:bg-surface-2",
              )}
            >
              <input
                type="radio"
                name={toolName}
                value={t.id}
                checked={tool === t.id}
                onChange={() => {
                  setTool(t.id);
                  changed();
                }}
                className="sr-only"
              />
              {t.label}
            </label>
          ))}
        </div>
        <p className="text-caption text-ink-3">{spec?.hint}</p>
      </Step>

      <Step n={2} title="What was tested">
        <div className="grid grid-cols-[110px_1fr] gap-3">
          <Field label="Provider">
            {({ id }) => (
              <Select
                id={id}
                value={provider}
                onChange={(e) => {
                  setProvider(e.target.value);
                  changed();
                }}
              >
                {PROVIDER_NAMES.map((name) => (
                  <option key={name} value={name}>
                    {providerLabel(name)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Resource type">
            {({ id }) => (
              <Input
                id={id}
                required
                value={type}
                placeholder="aws_db_instance"
                spellCheck={false}
                className="font-mono text-caption"
                onChange={(e) => {
                  setType(e.target.value);
                  changed();
                }}
              />
            )}
          </Field>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Attribute (optional)">
            {({ id }) => (
              <Input
                id={id}
                value={attrKey}
                placeholder="instance_class"
                spellCheck={false}
                className="font-mono text-caption"
                onChange={(e) => {
                  setAttrKey(e.target.value);
                  changed();
                }}
              />
            )}
          </Field>
          <Field label="Value">
            {({ id }) => (
              <Input
                id={id}
                value={attrValue}
                placeholder="db.m6g.large"
                spellCheck={false}
                className="font-mono text-caption"
                onChange={(e) => {
                  setAttrValue(e.target.value);
                  changed();
                }}
              />
            )}
          </Field>
        </div>
        <Field label="Run date">
          {({ id }) => (
            <Input
              id={id}
              type="date"
              required
              value={retrieved}
              onChange={(e) => {
                setRetrieved(e.target.value);
                changed();
              }}
            />
          )}
        </Field>
      </Step>

      <Step n={3} title="Output">
        <Field label={`${spec?.label ?? "Tool"} output`} error={fileError ?? undefined}>
          {({ id, describedBy, invalid }) => (
            <textarea
              id={id}
              aria-describedby={describedBy}
              aria-invalid={invalid}
              required
              rows={7}
              value={output}
              spellCheck={false}
              placeholder="Paste the output here, or choose a file"
              onChange={(e) => {
                setOutput(e.target.value);
                changed();
              }}
              className="w-full resize-y rounded-control border border-line-strong bg-code-bg p-2.5 font-mono text-micro leading-relaxed text-code-ink placeholder:text-code-muted"
            />
          )}
        </Field>
        <label className="inline-flex w-fit cursor-pointer items-center gap-1.5 rounded-control border border-line-strong px-2.5 py-1.5 text-caption font-medium text-ink hover:bg-surface-2 has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-[var(--focus)]">
          <FileUp aria-hidden size={14} />
          Choose a file
          <input
            type="file"
            accept={spec?.accepts}
            className="sr-only"
            onChange={(e) => {
              void onFile(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </label>
      </Step>

      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
        <Button type="submit" variant="secondary" pending={preview.isPending}>
          Read output
        </Button>
        <ErrorNote error={preview.error} />
      </div>

      {preview.isSuccess ? (
        <section
          aria-labelledby="import-preview-heading"
          aria-live="polite"
          className="rounded-node border border-dashed border-ink bg-surface-2 p-3"
        >
          <h3 id="import-preview-heading" className="text-caption font-semibold text-ink">
            {entries.length === 1 ? "1 entry read" : `${String(entries.length)} entries read`}, not
            saved yet
          </h3>
          <ul className="mt-2 flex flex-col gap-1.5">
            {entries.map((e) => (
              <li
                key={e.id}
                className="flex items-baseline justify-between gap-3 border-t border-line pt-1.5 first:border-t-0 first:pt-0"
              >
                <span className="text-caption text-ink-2">{dimensionName(e.dimension)}</span>
                <span className="type-figure text-body text-ink">{capacityText(e)}</span>
              </li>
            ))}
          </ul>
          {entries[0]?.conditions ? (
            <p className="mt-2 text-micro text-ink-3">{entries[0].conditions}</p>
          ) : null}
          <div className="mt-3 flex items-center gap-2">
            <Button
              variant="primary"
              size="sm"
              pending={save.isPending}
              onClick={() => {
                save.mutate(input(), {
                  onSuccess: (added) => {
                    preview.reset();
                    setSaved(added.length);
                    setOutput("");
                  },
                });
              }}
            >
              Save {entries.length === 1 ? "1 entry" : `${String(entries.length)} entries`}
            </Button>
            <Button variant="ghost" size="sm" onClick={changed}>
              Discard
            </Button>
          </div>
          <ErrorNote error={save.error} />
        </section>
      ) : null}
      {saved !== null ? (
        <p role="status" className="text-caption font-medium text-band-low">
          Saved {saved === 1 ? "1 entry" : `${String(saved)} entries`}. They replace library entries
          for this configuration in the next evaluation.
        </p>
      ) : null}
    </form>
  );
}
