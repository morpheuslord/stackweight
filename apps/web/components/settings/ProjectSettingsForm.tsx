"use client";

import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { Switch } from "@/components/ui/Switch";
import { useUpdateProjectSettings } from "@/lib/api/hooks/projects";
import type { Commitment, Project, ProjectSettings } from "@/lib/api/types";

type Provider = Commitment["provider"];

export const PROVIDERS: { id: Provider; label: string }[] = [
  { id: "aws", label: "AWS" },
  { id: "azure", label: "Azure" },
  { id: "gcp", label: "Google Cloud" },
];

const KINDS: { id: Commitment["kind"]; label: string }[] = [
  { id: "savings_plan", label: "Savings plan" },
  { id: "reserved", label: "Reserved capacity" },
];

/** The server keeps at most this many commitments per project. */
export const MAX_COMMITMENTS = 20;

interface CommitmentRow {
  key: number;
  provider: Provider;
  kind: Commitment["kind"];
  coverage: string;
  term: Commitment["term_years"];
}

/** Returns an error sentence for a percentage field, or null when it is valid. */
export function percentError(text: string, required: boolean): string | null {
  const t = text.trim();
  if (t === "") return required ? "Enter a percentage from 0 to 100." : null;
  const n = Number(t);
  if (!Number.isFinite(n) || n < 0 || n > 100) return "Enter a percentage from 0 to 100.";
  return null;
}

/** Turns the form's text into the settings the server stores; blank discounts are dropped. */
export function toSettings(
  retain: boolean,
  discounts: Record<Provider, string>,
  commitments: CommitmentRow[],
): Partial<ProjectSettings> {
  const kept: Record<string, string> = {};
  for (const { id } of PROVIDERS) {
    const t = discounts[id].trim();
    if (t !== "") kept[id] = String(Number(t));
  }
  return {
    retain_uploads: retain,
    discounts: kept,
    commitments: commitments.map((c) => ({
      provider: c.provider,
      kind: c.kind,
      coverage_percent: String(Number(c.coverage.trim())),
      term_years: c.term,
    })),
  };
}

/** Upload retention, per-provider discounts and commitments. Read only without permission. */
export function ProjectSettingsForm({ org, project }: { org: string; project: Project }) {
  const canEdit = project.my_permissions.includes("project.settings.update");
  const save = useUpdateProjectSettings(org, project.slug, project.id);
  const initial = project.settings;
  const [retain, setRetain] = useState(initial.retain_uploads);
  const [discounts, setDiscounts] = useState<Record<Provider, string>>({
    aws: initial.discounts?.aws ?? "",
    azure: initial.discounts?.azure ?? "",
    gcp: initial.discounts?.gcp ?? "",
  });
  const [nextKey, setNextKey] = useState((initial.commitments ?? []).length);
  const [rows, setRows] = useState<CommitmentRow[]>(
    (initial.commitments ?? []).map((c, i) => ({
      key: i,
      provider: c.provider,
      kind: c.kind,
      coverage: c.coverage_percent,
      term: c.term_years,
    })),
  );
  const [tried, setTried] = useState(false);
  const [saved, setSaved] = useState(false);

  const discountErrors = Object.fromEntries(
    PROVIDERS.map(({ id }) => [id, percentError(discounts[id], false)]),
  ) as Record<Provider, string | null>;
  const rowErrors = rows.map((r) => percentError(r.coverage, true));
  const invalid = Object.values(discountErrors).some(Boolean) || rowErrors.some((e) => e !== null);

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
    save.mutate(toSettings(retain, discounts, rows), {
      onSuccess: () => {
        setSaved(true);
      },
    });
  };
  const show = (error: string | null) => (tried && error ? error : undefined);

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

      <fieldset className="sheet flex flex-col gap-3 overflow-hidden px-[18px] pb-[18px] [&>*:not(legend)]:clear-both">
        <legend className="float-left mb-4 w-full border-b border-line px-[18px] py-3.5 text-h3 font-semibold text-ink">
          Discounts
        </legend>
        <p className="max-w-[68ch] text-caption text-ink-3">
          A negotiated discount on list prices, per provider. Estimates show it as an adjustment
          next to the list price. Leave blank for none.
        </p>
        <div className="grid gap-4 sm:grid-cols-3">
          {PROVIDERS.map(({ id, label }) => (
            <Field key={id} label={`${label} discount (%)`} error={show(discountErrors[id])}>
              {({ id: inputId, describedBy, invalid: bad }) => (
                <Input
                  id={inputId}
                  inputMode="decimal"
                  placeholder="None"
                  aria-describedby={describedBy}
                  aria-invalid={bad}
                  disabled={!canEdit}
                  value={discounts[id]}
                  onChange={(e) => {
                    change();
                    setDiscounts((d) => ({ ...d, [id]: e.target.value }));
                  }}
                />
              )}
            </Field>
          ))}
        </div>
      </fieldset>

      <fieldset className="sheet flex flex-col gap-3 overflow-hidden px-[18px] pb-[18px] [&>*:not(legend)]:clear-both">
        <legend className="float-left mb-4 w-full border-b border-line px-[18px] py-3.5 text-h3 font-semibold text-ink">
          Commitments
        </legend>
        <p className="max-w-[68ch] text-caption text-ink-3">
          Savings plans and reserved capacity you already hold. Coverage is the share of eligible
          usage the commitment pays for.
        </p>
        {rows.length === 0 ? (
          <p className="text-caption text-ink-3">No commitments.</p>
        ) : (
          <ul className="flex flex-col gap-3">
            {rows.map((r, i) => (
              <li
                key={r.key}
                aria-label={`Commitment ${String(i + 1)}`}
                className="inset grid items-start gap-3 p-3 sm:grid-cols-[1fr_1.2fr_0.9fr_0.8fr_auto]"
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
                  { key: nextKey, provider: "aws", kind: "savings_plan", coverage: "", term: 1 },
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
          <Button type="submit" variant="primary" pending={save.isPending}>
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
          <ErrorNote error={save.error} />
        </div>
      ) : null}
    </form>
  );
}
