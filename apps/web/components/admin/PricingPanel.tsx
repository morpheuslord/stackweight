"use client";

import { FileUp } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { useQueryClient } from "@tanstack/react-query";
import { MAX_SNAPSHOT_BYTES, type Provider } from "@/lib/api/admin-source";
import { useImportPricing, useRefreshPricing } from "@/lib/api/hooks/admin";
import { cn } from "@/lib/cn";

const PROVIDERS: { id: Provider; name: string }[] = [
  { id: "aws", name: "AWS" },
  { id: "azure", name: "Azure" },
  { id: "gcp", name: "Google Cloud" },
];

const rows = new Intl.NumberFormat("en-US");

/** Pull several providers at once, optionally skipping the row count check. */
export function RefreshForm() {
  const refresh = useRefreshPricing();
  const client = useQueryClient();
  const [chosen, setChosen] = useState<Provider[]>(["aws", "azure", "gcp"]);
  const [force, setForce] = useState(false);
  const submit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    refresh.mutate(
      { providers: chosen, force },
      { onSuccess: () => void client.invalidateQueries({ queryKey: ["prices"] }) },
    );
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-3" aria-label="Pull prices">
      <fieldset className="flex flex-wrap gap-2">
        <legend className="mb-2 text-caption font-medium text-ink-2">Providers</legend>
        {PROVIDERS.map((p) => {
          const on = chosen.includes(p.id);
          return (
            <label
              key={p.id}
              className={cn(
                "inline-flex h-8 cursor-pointer items-center gap-2 rounded-control border px-2.5 text-caption font-medium",
                "has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-[var(--focus)]",
                on ? "border-ink bg-surface-3 text-ink" : "border-line-strong text-ink-2",
              )}
            >
              <input
                type="checkbox"
                checked={on}
                className="accent-[var(--ink)]"
                onChange={() => {
                  refresh.reset();
                  setChosen((c) => (on ? c.filter((x) => x !== p.id) : [...c, p.id]));
                }}
              />
              {p.name}
            </label>
          );
        })}
      </fieldset>
      <label className="flex items-start gap-2 text-caption text-ink-2">
        <input
          type="checkbox"
          checked={force}
          className="mt-0.5 accent-[var(--ink)]"
          onChange={(e) => {
            setForce(e.target.checked);
          }}
        />
        <span>
          Skip the row count check. Without it, a new snapshot replaces the active one only when
          each service&apos;s row count is within 20 percent of the previous snapshot.
        </span>
      </label>
      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="submit"
          variant="primary"
          pending={refresh.isPending}
          disabled={!chosen.length}
        >
          Pull prices
        </Button>
        {!chosen.length ? (
          <span className="text-caption text-ink-3">Choose at least one provider.</span>
        ) : null}
        {refresh.isSuccess ? (
          <span role="status" className="text-caption text-band-low">
            Queued{" "}
            {refresh.data.job_ids.length === 1
              ? "1 job"
              : `${String(refresh.data.job_ids.length)} jobs`}{" "}
            on the pricing worker.
          </span>
        ) : null}
      </div>
      <ErrorNote error={refresh.error} />
    </form>
  );
}

/** Upload a snapshot file written by `stackweight pricing snapshot`. */
export function ImportSnapshotForm() {
  const upload = useImportPricing();
  const [file, setFile] = useState<File | null>(null);
  const [force, setForce] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const submit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    if (!file) {
      setProblem("Choose a snapshot file first.");
      return;
    }
    upload.mutate({ file, force });
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-3" aria-label="Import a price snapshot">
      <label className="flex cursor-pointer flex-col items-center gap-1 rounded-node border border-dashed border-line-strong bg-surface-2 px-4 py-5 text-center hover:border-ink has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-[var(--focus)]">
        <FileUp aria-hidden size={18} className="text-ink-3" />
        <span className="text-caption font-medium text-ink">
          {file ? file.name : "Choose a snapshot file (.json.gz)"}
        </span>
        <span className="text-micro text-ink-3">
          {file
            ? `${rows.format(Math.ceil(file.size / 1024))} KB`
            : "Written by stackweight pricing snapshot"}
        </span>
        <input
          type="file"
          accept=".gz,application/gzip"
          className="sr-only"
          onChange={(e) => {
            const f = e.target.files?.[0] ?? null;
            upload.reset();
            setProblem(null);
            if (f && f.size > MAX_SNAPSHOT_BYTES) {
              setProblem("The file is larger than the server accepts.");
              setFile(null);
              return;
            }
            setFile(f);
          }}
        />
      </label>
      {problem ? (
        <p role="alert" className="text-caption font-medium text-band-high">
          {problem}
        </p>
      ) : null}
      <label className="flex items-center gap-2 text-caption text-ink-2">
        <input
          type="checkbox"
          checked={force}
          className="accent-[var(--ink)]"
          onChange={(e) => {
            setForce(e.target.checked);
          }}
        />
        Skip the row count check
      </label>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" pending={upload.isPending}>
          Import snapshot
        </Button>
        {upload.isSuccess ? (
          <span role="status" className="text-caption text-band-low">
            Stored. The pricing worker imports it next.
          </span>
        ) : null}
      </div>
      <ErrorNote error={upload.error} />
    </form>
  );
}
