"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { Switch } from "@/components/ui/Switch";
import { useUpdateOrg } from "@/lib/api/hooks/org";
import type { OrgDetail, OrgSettings } from "@/lib/api/types";
import { ErrorNote } from "./shared";

/** Only the settings that differ from the saved ones, so the audit log names real changes. */
export function settingsChanges(
  saved: OrgSettings,
  draft: OrgSettings,
): Partial<OrgSettings> | null {
  const changed = Object.fromEntries(
    (Object.keys(draft) as (keyof OrgSettings)[])
      .filter((k) => draft[k] !== saved[k])
      .map((k) => [k, draft[k]]),
  ) as Partial<OrgSettings>;
  return Object.keys(changed).length ? changed : null;
}

/** The organisation's name and its policies: MFA, project creation, SSO sign-up, currency. */
export function GeneralPanel({ org }: { org: OrgDetail }) {
  const update = useUpdateOrg(org.id);
  const [name, setName] = useState(org.name);
  const [draft, setDraft] = useState<OrgSettings>(org.settings);
  const [error, setError] = useState<string | undefined>();
  const [saved, setSaved] = useState(false);
  const set = <K extends keyof OrgSettings>(key: K, value: OrgSettings[K]) => {
    setDraft((d) => ({ ...d, [key]: value }));
    setSaved(false);
  };
  const changes = settingsChanges(org.settings, draft);
  const renamed = name.trim() !== org.name;

  return (
    <form
      noValidate
      aria-labelledby="general-heading"
      className="flex max-w-[640px] flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        if (!name.trim()) {
          setError("Enter a name.");
          return;
        }
        if (!/^[A-Z]{3}$/.test(draft.display_currency)) {
          setError("Use a three-letter currency code, for example EUR.");
          return;
        }
        update.mutate(
          { name: renamed ? name.trim() : null, settings: changes },
          {
            onSuccess: () => {
              setSaved(true);
            },
          },
        );
      }}
    >
      <h2 id="general-heading" className="sr-only">
        General
      </h2>
      <Field label="Name" className="w-[320px] max-w-full">
        {({ id }) => (
          <Input
            id={id}
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              setError(undefined);
              setSaved(false);
            }}
          />
        )}
      </Field>
      <fieldset className="sheet flex flex-col gap-3 p-[18px]">
        <legend className="px-1 text-caption font-medium text-ink-2">Policies</legend>
        <Switch
          label="Require two-step sign-in for every member"
          checked={draft.require_mfa}
          onChange={(v) => {
            set("require_mfa", v);
          }}
        />
        <Switch
          label="Members can create projects (not only owners and admins)"
          checked={draft.members_can_create_projects}
          onChange={(v) => {
            set("members_can_create_projects", v);
          }}
        />
        <Switch
          label="People who sign in with single sign-on join as members"
          checked={draft.allow_sso_signup}
          onChange={(v) => {
            set("allow_sso_signup", v);
          }}
        />
        <Switch
          label="Members can ask AI to explain results"
          checked={draft.ai_explanations}
          onChange={(v) => {
            set("ai_explanations", v);
          }}
        />
        <p className="text-caption text-ink-3">
          Uses the provider an instance administrator set up. Only computed results are sent, never
          uploaded files or secrets.
        </p>
      </fieldset>
      <fieldset className="sheet flex flex-wrap items-end gap-3 p-[18px]">
        <legend className="px-1 text-caption font-medium text-ink-2">Display currency</legend>
        <Field label="Currency" className="w-[110px]">
          {({ id }) => (
            <Input
              id={id}
              value={draft.display_currency}
              maxLength={3}
              onChange={(e) => {
                set("display_currency", e.target.value.toUpperCase());
                setError(undefined);
              }}
            />
          )}
        </Field>
        <Field label="Units per US dollar" className="w-[160px]">
          {({ id }) => (
            <Input
              id={id}
              inputMode="decimal"
              value={draft.fx_rate ?? ""}
              placeholder="1"
              onChange={(e) => {
                set("fx_rate", e.target.value.trim() || null);
              }}
            />
          )}
        </Field>
        <Field label="Rate taken on" className="w-[170px]">
          {({ id }) => (
            <Input
              id={id}
              type="date"
              value={draft.fx_date ?? ""}
              onChange={(e) => {
                set("fx_date", e.target.value || null);
              }}
            />
          )}
        </Field>
        <p className="w-full text-caption text-ink-3">
          Estimates stay in US dollars; this rate only converts what the screens show.
        </p>
      </fieldset>
      {error ? (
        <p role="alert" className="text-caption font-medium text-error">
          {error}
        </p>
      ) : null}
      <ErrorNote error={update.error} />
      <div className="flex items-center gap-3">
        <Button
          type="submit"
          variant="primary"
          disabled={!changes && !renamed}
          pending={update.isPending}
        >
          Save changes
        </Button>
        {saved ? (
          <span role="status" className="text-caption text-ink-2">
            Saved
          </span>
        ) : null}
      </div>
    </form>
  );
}
