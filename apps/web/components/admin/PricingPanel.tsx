"use client";

import { FileUp } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import {
  MAX_SNAPSHOT_BYTES,
  type Provider,
  type ProviderStatus,
  type Snapshot,
} from "@/lib/api/admin-source";
import { useImportPricing, usePricingStatus, useRefreshPricing } from "@/lib/api/hooks/admin";
import { cn } from "@/lib/cn";
import { ago } from "@/lib/format";
import { now } from "@/lib/now";

const PROVIDERS: { id: Provider; name: string }[] = [
  { id: "aws", name: "AWS" },
  { id: "azure", name: "Azure" },
  { id: "gcp", name: "Google Cloud" },
];

const rows = new Intl.NumberFormat("en-US");

const STATE: Record<Snapshot["status"], { text: string; tone: string; mark: string }> = {
  active: { text: "Active", tone: "text-band-low", mark: "bg-band-low" },
  building: { text: "Building", tone: "text-band-mid", mark: "hatch-mid" },
  superseded: { text: "Superseded", tone: "text-ink-3", mark: "bg-line-strong" },
  failed: { text: "Failed", tone: "text-band-high", mark: "hatch-high" },
};

function State({ status }: { status: Snapshot["status"] }) {
  const s = STATE[status];
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-caption font-semibold", s.tone)}>
      <span aria-hidden className={cn("inline-block size-2.5 rounded-[2px]", s.mark)} />
      {s.text}
    </span>
  );
}

function when(iso: string | null): string {
  if (!iso) return "never";
  return ago(iso, now());
}

/** One provider as a sheet: the snapshot prices come from, and the latest load attempt. */
function ProviderSheet({ status, name }: { status: ProviderStatus | undefined; name: string }) {
  const active = status?.active ?? null;
  const latest = status?.latest ?? null;
  const newer = latest && latest.id !== active?.id ? latest : null;
  return (
    <article
      aria-label={`${name} prices`}
      className="relative flex flex-col gap-3 overflow-hidden rounded-panel border border-line bg-surface p-5"
    >
      <span aria-hidden className="absolute inset-x-0 top-0 h-1 canvas-grid" />
      <header className="flex items-baseline justify-between gap-3">
        <h3 className="type-heading text-h3 text-ink">{name}</h3>
        {active ? (
          <State status="active" />
        ) : latest?.status === "building" ? (
          <State status="building" />
        ) : (
          <State status="failed" />
        )}
      </header>
      {active ? (
        <>
          <div>
            <span className="type-figure block text-display leading-none text-ink">
              {rows.format(active.row_count)}
            </span>
            <span className="text-caption text-ink-3">price rows in the active snapshot</span>
          </div>
          <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 border-t border-line pt-3 text-caption">
            <dt className="text-ink-3">Activated</dt>
            <dd className="text-ink">
              <time dateTime={active.activated_at ?? active.started_at}>
                {when(active.activated_at ?? active.started_at)}
              </time>
            </dd>
            <dt className="text-ink-3">Source</dt>
            <dd className="text-ink">{active.source}</dd>
          </dl>
        </>
      ) : (
        <p className="text-caption text-ink-2">
          {latest?.status === "building"
            ? `Downloading the first ${name} prices, started ${when(latest.started_at)}. Estimates show ${name} prices as unknown until it finishes, then update by themselves.`
            : `No active snapshot. Estimates for ${name} resources show their price as unknown until a refresh or import completes.`}
        </p>
      )}
      {newer ? (
        <div
          className={cn(
            "rounded-node border px-3 py-2 text-caption",
            newer.status === "failed"
              ? "border-band-high bg-band-high-weak"
              : "border-dashed border-line-strong bg-surface-2",
          )}
        >
          <p className="flex items-center justify-between gap-2">
            <span className="text-ink-2">Latest attempt</span>
            <State status={newer.status} />
          </p>
          <p className="mt-1 text-ink-2">
            Started {when(newer.started_at)}
            {newer.row_count ? `, ${rows.format(newer.row_count)} rows` : ""}.
            {newer.status === "failed"
              ? " It did not pass validation, so the active snapshot stays in use."
              : ""}
          </p>
        </div>
      ) : null}
    </article>
  );
}

function RefreshForm() {
  const refresh = useRefreshPricing();
  const [chosen, setChosen] = useState<Provider[]>(["aws", "azure", "gcp"]);
  const [force, setForce] = useState(false);
  const submit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    refresh.mutate({ providers: chosen, force });
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-3" aria-label="Refresh prices">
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
          Refresh prices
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

function ImportSnapshotForm() {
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

/** Snapshot status per provider, with refresh and import for air-gapped instances. */
export function PricingPanel() {
  const status = usePricingStatus();
  const byProvider = new Map((status.data ?? []).map((s) => [s.provider, s]));
  return (
    <div className="flex flex-col gap-6">
      <QueryState query={status} what="price snapshot status">
        <div className="grid gap-4 md:grid-cols-3">
          {PROVIDERS.map((p) => (
            <ProviderSheet key={p.id} name={p.name} status={byProvider.get(p.id)} />
          ))}
        </div>
      </QueryState>
      <div className="grid gap-6 lg:grid-cols-2">
        <Panel
          title="Refresh from the providers"
          description="Downloads each provider's public price list on the pricing worker. It also runs nightly."
        >
          <RefreshForm />
        </Panel>
        <Panel
          title="Import a snapshot file"
          description="For instances without internet access: build the file elsewhere with stackweight pricing snapshot, then upload it here."
        >
          <ImportSnapshotForm />
        </Panel>
      </div>
    </div>
  );
}
