"use client";

import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { Switch } from "@/components/ui/Switch";
import { useRenameProject, useUpdateProjectSettings } from "@/lib/api/hooks/projects";
import type { Commitment, Project, ProjectSettings } from "@/lib/api/types";
import { PLATFORMS, PROVIDER_NAMES, type ProviderName } from "@/lib/providers";

type Provider = Commitment["provider"];

export const PROVIDERS: { id: Provider; label: string }[] = [
  { id: "aws", label: "AWS" },
  { id: "azure", label: "Azure" },
  { id: "gcp", label: "Google Cloud" },
];

/** Platforms besides the clouds, whose bills can carry a negotiated discount too. */
const OTHER_PLATFORMS = PROVIDER_NAMES.filter(
  (id) => PLATFORMS[id].kind !== "cloud" && PLATFORMS[id].kind !== "outside",
).map((id) => ({ id, label: PLATFORMS[id].label }));
const DISCOUNTED: { id: ProviderName; label: string }[] = [...PROVIDERS, ...OTHER_PLATFORMS];

const KINDS: { id: Commitment["kind"]; label: string }[] = [
  { id: "savings_plan", label: "Savings plan" },
  { id: "reserved", label: "Reserved capacity" },
];

/** Common regions per provider, offered as suggestions; any region name the provider uses works. */
export const REGION_SUGGESTIONS: Record<Provider, string[]> = {
  aws: [
    "us-east-1",
    "us-east-2",
    "us-west-2",
    "eu-west-1",
    "eu-central-1",
    "ap-south-1",
    "ap-southeast-1",
    "ap-northeast-1",
  ],
  azure: [
    "eastus",
    "eastus2",
    "westus2",
    "westeurope",
    "northeurope",
    "centralindia",
    "southeastasia",
  ],
  gcp: [
    "us-central1",
    "us-east1",
    "europe-west1",
    "europe-west4",
    "asia-south1",
    "asia-southeast1",
  ],
};

const REGION = /^[a-z][a-z0-9-]{1,39}$/;

/** Returns an error sentence for a region field, or null when it is blank or valid. */
export function regionError(text: string): string | null {
  const t = text.trim();
  if (t === "" || REGION.test(t)) return null;
  return "Use the provider's region name in lowercase, for example ap-south-1.";
}

/** Where viewers can be, as the server names them; a CDN prices each one at its own rates. */
export const VIEWER_GEOGRAPHIES: { id: string; label: string }[] = [
  { id: "united_states", label: "United States" },
  { id: "canada", label: "Canada" },
  { id: "europe", label: "Europe" },
  { id: "india", label: "India" },
  { id: "japan", label: "Japan" },
  { id: "australia", label: "Australia" },
  { id: "asia_pacific", label: "Rest of Asia Pacific" },
  { id: "middle_east", label: "Middle East" },
  { id: "south_africa", label: "Africa" },
  { id: "south_america", label: "South America" },
];

/** The latest month of a stack's life the server prices. */
export const MAX_MONTH = 120;

/** Returns an error sentence for the month field, or null when it is valid. */
export function monthError(text: string): string | null {
  const n = Number(text.trim());
  if (!Number.isInteger(n) || n < 1 || n > MAX_MONTH) {
    return `Enter a whole month from 1 to ${String(MAX_MONTH)}.`;
  }
  return null;
}

/**
 * Turns the viewer percentages into shares that add up to 1, or null when every field is
 * blank (viewers are near the stack's region). The error says what to fix.
 */
export function viewerShares(text: Record<string, string>): {
  viewers: Record<string, number> | null;
  error: string | null;
} {
  const shares: Record<string, number> = {};
  let total = 0;
  for (const { id } of VIEWER_GEOGRAPHIES) {
    const t = (text[id] ?? "").trim();
    if (t === "") continue;
    const n = Number(t);
    if (!Number.isFinite(n) || n < 0 || n > 100) {
      return { viewers: null, error: "Each share is a percentage from 0 to 100." };
    }
    if (n > 0) shares[id] = n / 100;
    total += n;
  }
  if (Object.keys(shares).length === 0) return { viewers: null, error: null };
  if (Math.abs(total - 100) > 0.1) {
    return {
      viewers: null,
      error: `The shares add up to ${String(Math.round(total * 10) / 10)}%; they must add up to 100%.`,
    };
  }
  return { viewers: shares, error: null };
}

/** The server keeps at most this many commitments per project. */
export const MAX_COMMITMENTS = 20;

interface CommitmentRow {
  key: number;
  provider: Provider;
  kind: Commitment["kind"];
  coverage: string;
  term: Commitment["term_years"];
  /** What the commitment takes off, when the price list is not to be asked; blank asks it. */
  saving: string;
  /** How much of the commitment is used; blank is all of it. */
  used: string;
  payment: Commitment["payment"];
}

/** Returns an error sentence for how much of a commitment is used, or null when it is valid. */
export function usedError(text: string): string | null {
  if (text.trim() === "") return null;
  const n = Number(text.trim());
  return Number.isFinite(n) && n > 0 && n <= 100 ? null : "Enter a percentage above 0, up to 100.";
}

/** Returns an error sentence for a percentage field, or null when it is valid. */
export function percentError(text: string, required: boolean): string | null {
  const t = text.trim();
  if (t === "") return required ? "Enter a percentage from 0 to 100." : null;
  const n = Number(t);
  if (!Number.isFinite(n) || n < 0 || n > 100) return "Enter a percentage from 0 to 100.";
  return null;
}

/** The longest month has this many hours. */
export const MAX_MONTH_HOURS = 744;

/** Returns an error sentence for the hours of the month, or null when it is valid. */
export function monthHoursError(text: string): string | null {
  const n = Number(text.trim());
  if (!Number.isInteger(n) || n < 1 || n > MAX_MONTH_HOURS) {
    return `Enter whole hours from 1 to ${String(MAX_MONTH_HOURS)}; an average month has 730.`;
  }
  return null;
}

/** Returns an error sentence for a credit in dollars, or null when it is blank or valid. */
export function creditError(text: string): string | null {
  const t = text.trim();
  if (t === "") return null;
  const n = Number(t);
  if (!Number.isFinite(n) || n < 0 || n > 10_000_000) {
    return "Enter US dollars a month, 0 or more.";
  }
  return null;
}

/** Turns the form's text into the settings the server stores; blank fields are dropped. */
export function toSettings(
  retain: boolean,
  discounts: Partial<Record<ProviderName, string>>,
  commitments: CommitmentRow[],
  regions: Record<Provider, string> = { aws: "", azure: "", gcp: "" },
  estimate?: { month: number; viewers: Record<string, number> | null },
  freeAllowances = true,
  keptRegions: Record<string, string> = {},
  bill?: { monthHours: number; credits: Partial<Record<Provider, string>> },
): Partial<ProjectSettings> {
  const kept: Record<string, string> = {};
  const shown = new Set<string>(PROVIDERS.map((p) => p.id));
  const defaults = Object.fromEntries(Object.entries(keptRegions).filter(([k]) => !shown.has(k)));
  for (const { id } of DISCOUNTED) {
    const t = (discounts[id] ?? "").trim();
    if (t !== "") kept[id] = String(Number(t));
  }
  for (const { id } of PROVIDERS) {
    const r = regions[id].trim();
    if (r !== "") defaults[id] = r;
  }
  return {
    ...(estimate ? { estimate_month: estimate.month, viewers: estimate.viewers } : {}),
    retain_uploads: retain,
    apply_free_allowances: freeAllowances,
    default_regions: defaults,
    ...(bill
      ? {
          month_hours: bill.monthHours,
          credits: Object.fromEntries(
            Object.entries(bill.credits)
              .filter(([, v]) => v.trim() !== "" && Number(v) > 0)
              .map(([k, v]) => [k, String(Number(v))]),
          ),
        }
      : {}),
    discounts: kept,
    commitments: commitments.map((c) => ({
      provider: c.provider,
      kind: c.kind,
      coverage_percent: String(Number(c.coverage.trim())),
      term_years: c.term,
      payment: c.payment,
      discount_percent: c.saving.trim() === "" ? null : String(Number(c.saving.trim())),
      used_percent: c.used.trim() === "" ? "100" : String(Number(c.used.trim())),
    })),
  };
}

/**
 * The project's name, default regions, display currency, upload retention, free allowances,
 * per-provider discounts and commitments. Read only without permission.
 */
export function ProjectSettingsForm({ org, project }: { org: string; project: Project }) {
  const canEdit = project.my_permissions.includes("project.settings.update");
  const save = useUpdateProjectSettings(org, project.slug, project.id);
  const rename = useRenameProject(org, project.slug, project.id);
  const initial = project.settings;
  const [name, setName] = useState(project.name);
  const [regions, setRegions] = useState<Record<Provider, string>>({
    aws: initial.default_regions?.aws ?? "",
    azure: initial.default_regions?.azure ?? "",
    gcp: initial.default_regions?.gcp ?? "",
  });
  const [retain, setRetain] = useState(initial.retain_uploads);
  const [freeAllowances, setFreeAllowances] = useState(initial.apply_free_allowances);
  const [discounts, setDiscounts] = useState<Partial<Record<ProviderName, string>>>(
    initial.discounts ?? {},
  );
  const [nextKey, setNextKey] = useState((initial.commitments ?? []).length);
  const [rows, setRows] = useState<CommitmentRow[]>(
    (initial.commitments ?? []).map((c, i) => ({
      key: i,
      provider: c.provider,
      kind: c.kind,
      coverage: c.coverage_percent,
      term: c.term_years,
      saving: c.discount_percent ?? "",
      used: Number(c.used_percent) === 100 ? "" : c.used_percent,
      payment: c.payment,
    })),
  );
  const [monthHours, setMonthHours] = useState(String(initial.month_hours));
  const [credits, setCredits] = useState<Partial<Record<Provider, string>>>(initial.credits ?? {});
  const [month, setMonth] = useState(String(initial.estimate_month));
  const [viewerText, setViewerText] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(initial.viewers ?? {}).map(([k, v]) => [k, String(Math.round(v * 1000) / 10)]),
    ),
  );
  const [tried, setTried] = useState(false);
  const [saved, setSaved] = useState(false);

  const discountErrors = Object.fromEntries(
    DISCOUNTED.map(({ id }) => [id, percentError(discounts[id] ?? "", false)]),
  ) as Record<ProviderName, string | null>;
  const rowErrors = rows.map((r) => percentError(r.coverage, true));
  const savingErrors = rows.map((r) => percentError(r.saving, false));
  const usedErrors = rows.map((r) => usedError(r.used));
  const hoursProblem = monthHoursError(monthHours);
  const creditErrors = Object.fromEntries(
    PROVIDERS.map(({ id }) => [id, creditError(credits[id] ?? "")]),
  ) as Record<Provider, string | null>;
  const regionErrors = Object.fromEntries(
    PROVIDERS.map(({ id }) => [id, regionError(regions[id])]),
  ) as Record<Provider, string | null>;
  const nameError = name.trim() === "" ? "Enter a name." : null;
  const monthProblem = monthError(month);
  const viewers = viewerShares(viewerText);
  const invalid =
    monthProblem !== null ||
    hoursProblem !== null ||
    Object.values(creditErrors).some(Boolean) ||
    savingErrors.some((e) => e !== null) ||
    usedErrors.some((e) => e !== null) ||
    viewers.error !== null ||
    Object.values(discountErrors).some(Boolean) ||
    Object.values(regionErrors).some(Boolean) ||
    nameError !== null ||
    rowErrors.some((e) => e !== null);

  const change = () => {
    setSaved(false);
  };
  const updateRow = (key: number, patch: Partial<CommitmentRow>) => {
    change();
    setRows((all) => all.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  };
  const submit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    setTried(true);
    if (invalid || !canEdit) return;
    const settings = toSettings(
      retain,
      discounts,
      rows,
      regions,
      { month: Number(month.trim()), viewers: viewers.viewers },
      freeAllowances,
      initial.default_regions ?? {},
      { monthHours: Number(monthHours.trim()), credits },
    );
    const renamed = name.trim() !== project.name;
    void (async () => {
      try {
        if (renamed) await rename.mutateAsync(name.trim());
        await save.mutateAsync(settings);
        setSaved(true);
      } catch {
        /* The error shows from the mutation's state. */
      }
    })();
  };
  const show = (error: string | null) => (tried && error ? error : undefined);

  const discountField = ({ id, label }: { id: ProviderName; label: string }) => (
    <Field key={id} label={`${label} discount (%)`} error={show(discountErrors[id])}>
      {({ id: inputId, describedBy, invalid: bad }) => (
        <Input
          id={inputId}
          inputMode="decimal"
          placeholder="None"
          aria-describedby={describedBy}
          aria-invalid={bad}
          disabled={!canEdit}
          value={discounts[id] ?? ""}
          onChange={(e) => {
            change();
            setDiscounts((d) => ({ ...d, [id]: e.target.value }));
          }}
        />
      )}
    </Field>
  );

  return (
    <form
      onSubmit={submit}
      aria-label="Project settings"
      className="flex max-w-[860px] flex-col gap-5"
      noValidate
    >
      {canEdit ? null : (
        <p className="text-caption text-ink-3">
          Only maintainers can change these settings. You are a {project.my_role}.
        </p>
      )}
      <fieldset className="sheet flex flex-col gap-4 overflow-hidden px-[18px] pb-[18px] [&>*:not(legend)]:clear-both">
        <legend className="float-left mb-4 flex w-full items-center border-b border-line px-[18px] py-3.5 text-h3 font-semibold text-ink">
          Project
          <span className="ml-auto font-mono text-[11px] font-normal tracking-[0.04em] text-ink-3">
            {project.slug}
          </span>
        </legend>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" error={show(nameError)}>
            {({ id, describedBy, invalid: bad }) => (
              <Input
                id={id}
                aria-describedby={describedBy}
                aria-invalid={bad}
                disabled={!canEdit}
                maxLength={200}
                value={name}
                onChange={(e) => {
                  change();
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <Field label="Slug" hint="Part of every address; it does not change.">
            {({ id, describedBy }) => (
              <Input
                id={id}
                aria-describedby={describedBy}
                readOnly
                className="font-mono"
                value={`/${org}/p/${project.slug}`}
              />
            )}
          </Field>
        </div>
        <div className="border-t border-line pt-4">
          <p className="font-medium text-ink">Default region when a resource has none</p>
          <p className="max-w-[68ch] text-caption text-ink-3">
            Used for pricing when the stack does not say where a resource runs. Every source badge
            marks it as a default. Leave blank to keep such resources unpriced.
          </p>
          <div className="mt-3 grid gap-4 sm:grid-cols-3">
            {PROVIDERS.map(({ id, label }) => (
              <Field key={id} label={`${label} region`} error={show(regionErrors[id])}>
                {({ id: inputId, describedBy, invalid: bad }) => (
                  <>
                    <Input
                      id={inputId}
                      list={`regions-${id}`}
                      placeholder="None"
                      autoComplete="off"
                      spellCheck={false}
                      className="font-mono"
                      aria-describedby={describedBy}
                      aria-invalid={bad}
                      disabled={!canEdit}
                      value={regions[id]}
                      onChange={(e) => {
                        change();
                        setRegions((r) => ({ ...r, [id]: e.target.value }));
                      }}
                    />
                    <datalist id={`regions-${id}`}>
                      {REGION_SUGGESTIONS[id].map((r) => (
                        <option key={r} value={r} />
                      ))}
                    </datalist>
                  </>
                )}
              </Field>
            ))}
          </div>
        </div>
        <div className="grid items-start gap-4 border-t border-line pt-4 sm:grid-cols-2">
          <Field label="Display currency" hint="USD only for now.">
            {({ id, describedBy }) => (
              <Select
                id={id}
                aria-describedby={describedBy}
                disabled
                value="USD"
                onChange={() => {}}
              >
                <option value="USD">USD, US dollar</option>
              </Select>
            )}
          </Field>
          <p className="text-caption text-ink-3 sm:mt-6">
            Catalog prices are in US dollars. Other currencies need an exchange rate source, which
            the server does not have yet.
          </p>
        </div>
      </fieldset>

      <fieldset className="sheet flex flex-col gap-3 overflow-hidden px-[18px] pb-[18px] [&>*:not(legend)]:clear-both">
        <legend className="float-left mb-4 w-full border-b border-line px-[18px] py-3.5 text-h3 font-semibold text-ink">
          Estimate
        </legend>
        <div className="grid items-start gap-4 sm:grid-cols-2">
          <Field
            label="Month of the stack's life"
            hint="Stored data is what it holds at the start plus the growth up to the middle of this month."
            error={show(monthProblem)}
          >
            {({ id, describedBy, invalid: bad }) => (
              <Input
                id={id}
                inputMode="numeric"
                aria-describedby={describedBy}
                aria-invalid={bad}
                disabled={!canEdit}
                value={month}
                onChange={(e) => {
                  change();
                  setMonth(e.target.value);
                }}
              />
            )}
          </Field>
          <p className="text-caption text-ink-3 sm:mt-6">
            Month 1 prices the first month. Buckets, tables and logs that keep what users upload
            cost more each month; a scenario can price another month.
          </p>
          <Field
            label="Hours in the month"
            hint="730 is the average month. A calendar month has 672 to 744."
            error={show(hoursProblem)}
          >
            {({ id, describedBy, invalid: bad }) => (
              <Input
                id={id}
                inputMode="numeric"
                aria-describedby={describedBy}
                aria-invalid={bad}
                disabled={!canEdit}
                value={monthHours}
                onChange={(e) => {
                  change();
                  setMonthHours(e.target.value);
                }}
              />
            )}
          </Field>
          <p className="text-caption text-ink-3 sm:mt-6">
            Set the hours of one month to compare with its bill, or fewer for a stack that is
            switched off at night. Everything billed by the hour follows it.
          </p>
        </div>
        <div className="border-t border-line pt-4">
          <p className="font-medium text-ink">Where your users are (%)</p>
          <p className="max-w-[68ch] text-caption text-ink-3">
            A CDN charges by the place it serves each viewer from. Leave every field blank when the
            users are near the stack&apos;s region. Shares must add up to 100%; a scenario or a
            definition set can say otherwise.
          </p>
          <div className="mt-3 grid gap-3 sm:grid-cols-5">
            {VIEWER_GEOGRAPHIES.map(({ id, label }) => (
              <Field key={id} label={label}>
                {({ id: inputId, describedBy }) => (
                  <Input
                    id={inputId}
                    inputMode="decimal"
                    placeholder="0"
                    aria-describedby={describedBy}
                    disabled={!canEdit}
                    value={viewerText[id] ?? ""}
                    onChange={(e) => {
                      change();
                      setViewerText((v) => ({ ...v, [id]: e.target.value }));
                    }}
                  />
                )}
              </Field>
            ))}
          </div>
          {tried && viewers.error ? (
            <p role="alert" className="mt-2 text-caption font-medium text-error">
              {viewers.error}
            </p>
          ) : null}
        </div>
      </fieldset>

      <fieldset className="sheet flex flex-col gap-2 overflow-hidden px-[18px] pb-[18px] [&>*:not(legend)]:clear-both">
        <legend className="float-left mb-4 w-full border-b border-line px-[18px] py-3.5 text-h3 font-semibold text-ink">
          Uploads
        </legend>
        <Switch
          label="Keep uploaded archives after parsing"
          checked={retain}
          disabled={!canEdit}
          onChange={(v) => {
            change();
            setRetain(v);
          }}
        />
        <p className="max-w-[68ch] text-caption text-ink-3">
          Off by default: the server deletes each archive once it has parsed the stack. Turn this on
          only if you need the original files for an audit.
        </p>
      </fieldset>

      <fieldset className="sheet flex flex-col gap-2 overflow-hidden px-[18px] pb-[18px] [&>*:not(legend)]:clear-both">
        <legend className="float-left mb-4 w-full border-b border-line px-[18px] py-3.5 text-h3 font-semibold text-ink">
          Free allowances
        </legend>
        <Switch
          label="Apply free allowances"
          checked={freeAllowances}
          disabled={!canEdit}
          onChange={(v) => {
            change();
            setFreeAllowances(v);
          }}
        />
        <p className="max-w-[68ch] text-caption text-ink-3">
          On by default: every cloud account gets some use free each month, such as
          CloudFront&apos;s first 1 TB, the first 100 GB of internet egress and the first million
          SQS requests. Estimates take each allowance off once, as its own line. Turn this off when
          the account already uses these allowances for something else.
        </p>
      </fieldset>

      <fieldset className="sheet flex flex-col gap-3 overflow-hidden px-[18px] pb-[18px] [&>*:not(legend)]:clear-both">
        <legend className="float-left mb-4 w-full border-b border-line px-[18px] py-3.5 text-h3 font-semibold text-ink">
          Discounts
        </legend>
        <p className="max-w-[68ch] text-caption text-ink-3">
          A negotiated discount on list prices, per provider. Estimates show it as an adjustment
          next to the list price. Leave blank for none.
        </p>
        <div className="grid gap-4 sm:grid-cols-3">{PROVIDERS.map(discountField)}</div>
        <details open={OTHER_PLATFORMS.some(({ id }) => initial.discounts?.[id])}>
          <summary className="cursor-pointer text-caption font-medium text-ink-2">
            Other platforms
          </summary>
          <div className="mt-3 grid gap-4 sm:grid-cols-3">{OTHER_PLATFORMS.map(discountField)}</div>
        </details>
        <div className="border-t border-line pt-4">
          <p className="font-medium text-ink">Credits (USD a month)</p>
          <p className="max-w-[68ch] text-caption text-ink-3">
            Credits of a new account, a support plan or a startup programme that pay for part of the
            bill. A credit ends when it is used up, so give what falls in a month. It pays what is
            left after the discounts, as its own line.
          </p>
          <div className="mt-3 grid gap-4 sm:grid-cols-3">
            {PROVIDERS.map(({ id, label }) => (
              <Field key={id} label={`${label} credit`} error={show(creditErrors[id])}>
                {({ id: inputId, describedBy, invalid: bad }) => (
                  <Input
                    id={inputId}
                    inputMode="decimal"
                    placeholder="None"
                    aria-describedby={describedBy}
                    aria-invalid={bad}
                    disabled={!canEdit}
                    value={credits[id] ?? ""}
                    onChange={(e) => {
                      change();
                      setCredits((c) => ({ ...c, [id]: e.target.value }));
                    }}
                  />
                )}
              </Field>
            ))}
          </div>
        </div>
      </fieldset>

      <fieldset className="sheet flex flex-col gap-3 overflow-hidden px-[18px] pb-[18px] [&>*:not(legend)]:clear-both">
        <legend className="float-left mb-4 w-full border-b border-line px-[18px] py-3.5 text-h3 font-semibold text-ink">
          Commitments
        </legend>
        <p className="max-w-[68ch] text-caption text-ink-3">
          Savings plans and reserved capacity you already hold. Coverage is the share of eligible
          usage the commitment pays for. The rate comes from the price list; for a savings plan or a
          flexible commitment, whose rates it does not hold, enter the saving your console shows.
        </p>
        {rows.length === 0 ? (
          <p className="text-caption text-ink-3">No commitments.</p>
        ) : (
          <ul className="flex flex-col gap-3">
            {rows.map((r, i) => (
              <li
                key={r.key}
                aria-label={`Commitment ${String(i + 1)}`}
                className="inset grid items-start gap-3 p-3 sm:grid-cols-[1fr_1.2fr_0.8fr_0.8fr_1fr_0.8fr_0.8fr_auto]"
              >
                <Field label="Provider">
                  {({ id }) => (
                    <Select
                      id={id}
                      disabled={!canEdit}
                      value={r.provider}
                      onChange={(e) => {
                        updateRow(r.key, { provider: e.target.value as Provider });
                      }}
                    >
                      {PROVIDERS.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.label}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
                <Field label="Kind">
                  {({ id }) => (
                    <Select
                      id={id}
                      disabled={!canEdit}
                      value={r.kind}
                      onChange={(e) => {
                        updateRow(r.key, { kind: e.target.value as Commitment["kind"] });
                      }}
                    >
                      {KINDS.map((k) => (
                        <option key={k.id} value={k.id}>
                          {k.label}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
                <Field label="Coverage (%)" error={show(rowErrors[i] ?? null)}>
                  {({ id, describedBy, invalid: bad }) => (
                    <Input
                      id={id}
                      inputMode="decimal"
                      aria-describedby={describedBy}
                      aria-invalid={bad}
                      disabled={!canEdit}
                      value={r.coverage}
                      onChange={(e) => {
                        updateRow(r.key, { coverage: e.target.value });
                      }}
                    />
                  )}
                </Field>
                <Field label="Term">
                  {({ id }) => (
                    <Select
                      id={id}
                      disabled={!canEdit}
                      value={String(r.term)}
                      onChange={(e) => {
                        updateRow(r.key, { term: e.target.value === "3" ? 3 : 1 });
                      }}
                    >
                      <option value="1">1 year</option>
                      <option value="3">3 years</option>
                    </Select>
                  )}
                </Field>
                <Field label="Payment">
                  {({ id }) => (
                    <Select
                      id={id}
                      disabled={!canEdit}
                      value={r.payment}
                      onChange={(e) => {
                        updateRow(r.key, { payment: e.target.value as CommitmentRow["payment"] });
                      }}
                    >
                      <option value="no_upfront">Monthly</option>
                      <option value="partial_upfront">Part upfront</option>
                      <option value="all_upfront">All upfront</option>
                    </Select>
                  )}
                </Field>
                <Field label="Saving (%)" error={show(savingErrors[i] ?? null)}>
                  {({ id, describedBy, invalid: bad }) => (
                    <Input
                      id={id}
                      inputMode="decimal"
                      placeholder="From list"
                      aria-describedby={describedBy}
                      aria-invalid={bad}
                      disabled={!canEdit}
                      value={r.saving}
                      onChange={(e) => {
                        updateRow(r.key, { saving: e.target.value });
                      }}
                    />
                  )}
                </Field>
                <Field label="Used (%)" error={show(usedErrors[i] ?? null)}>
                  {({ id, describedBy, invalid: bad }) => (
                    <Input
                      id={id}
                      inputMode="decimal"
                      placeholder="100"
                      aria-describedby={describedBy}
                      aria-invalid={bad}
                      disabled={!canEdit}
                      value={r.used}
                      onChange={(e) => {
                        updateRow(r.key, { used: e.target.value });
                      }}
                    />
                  )}
                </Field>
                {canEdit ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="mt-6"
                    aria-label={`Remove commitment ${String(i + 1)}`}
                    onClick={() => {
                      change();
                      setRows((all) => all.filter((x) => x.key !== r.key));
                    }}
                  >
                    <Trash2 aria-hidden size={14} />
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        {canEdit ? (
          <div>
            <Button
              size="sm"
              disabled={rows.length >= MAX_COMMITMENTS}
              onClick={() => {
                change();
                setRows((all) => [
                  ...all,
                  {
                    key: nextKey,
                    provider: "aws",
                    kind: "savings_plan",
                    coverage: "",
                    term: 1,
                    saving: "",
                    used: "",
                    payment: "no_upfront",
                  },
                ]);
                setNextKey((k) => k + 1);
              }}
            >
              <Plus aria-hidden size={14} />
              Add commitment
            </Button>
          </div>
        ) : null}
      </fieldset>

      {canEdit ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" variant="primary" pending={save.isPending || rename.isPending}>
            Save settings
          </Button>
          {saved ? (
            <p role="status" className="badge ok">
              <span className="dot" />
              Saved. New estimates use these settings.
            </p>
          ) : null}
          {tried && invalid ? (
            <p role="alert" className="text-caption font-medium text-error">
              Fix the highlighted fields first.
            </p>
          ) : null}
          <ErrorNote error={rename.error ?? save.error} />
        </div>
      ) : null}
    </form>
  );
}
