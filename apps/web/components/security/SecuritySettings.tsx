"use client";

import { Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input, Select } from "@/components/ui/Field";
import { Switch } from "@/components/ui/Switch";
import { useForgetCloud, useSecuritySettings } from "@/lib/api/hooks/security";
import type { CloudSecurity } from "@/lib/api/security-source";
import type { Project } from "@/lib/api/types";
import { toast } from "@/lib/toast";
import { SCANNER_DOCS } from "./SecurityScreen";

const failed = (e: Error) => {
  toast({ title: e.message, tone: "err" });
};

const REGION = /^[a-z][a-z0-9-]{1,39}$/;

interface Props {
  org: string;
  project: Project;
  settings: CloudSecurity;
}

/** What the page shows while the map is off: what it is, and the switch. */
export function SwitchOn({ org, project, settings }: Props) {
  const save = useSecuritySettings(org, project.slug, project.id);
  const mayChange = project.my_permissions.includes("project.settings.update");
  return (
    <section className="sheet max-w-[860px] px-[18px] py-4" data-settle>
      <h2 className="text-h3 font-semibold">It is off for this project</h2>
      <p className="mt-2 max-w-[65ch] text-ink-2">
        Everything else works from your code alone. This is an extra step after a deployment: a
        scanner reads your cloud account, and the map shows what the internet really reaches, where
        the cloud differs from the code, and what to do about it.
      </p>
      <ol className="mt-3 flex max-w-[65ch] list-decimal flex-col gap-1 pl-5 text-ink-2">
        <li>
          Start the scanner next to the server, once for all projects.{" "}
          <a href={SCANNER_DOCS} rel="noreferrer" target="_blank">
            How to set it up
          </a>
        </li>
        <li>Switch the map on here.</li>
        <li>Give it a sign-in to your cloud that may only read, without a key when you can.</li>
        <li>Read the cloud whenever you want, or on a schedule.</li>
      </ol>
      <div className="mt-4">
        {mayChange ? (
          <Button
            variant="primary"
            disabled={save.isPending}
            onClick={() => {
              save.mutate({ ...settings, enabled: true }, { onError: failed });
            }}
          >
            Switch it on
          </Button>
        ) : (
          <p className="text-caption text-ink-3">Only maintainers can switch it on.</p>
        )}
      </div>
    </section>
  );
}

/** How deep and how often the cloud is read, and the way to switch it off. */
export function SecuritySettings({ org, project, settings }: Props) {
  const save = useSecuritySettings(org, project.slug, project.id);
  const forget = useForgetCloud(project.id);
  const mayChange = project.my_permissions.includes("project.settings.update");
  const [regions, setRegions] = useState((settings.regions ?? []).join(", "));
  const [asked, setAsked] = useState(false);
  const named = regions.split(/[\s,]+/).filter(Boolean);
  const wrong = named.find((r) => !REGION.test(r));
  const change = (patch: Partial<CloudSecurity>) => {
    save.mutate({ ...settings, ...patch }, { onError: failed });
  };
  const off = !mayChange || save.isPending;
  return (
    <section className="sheet" aria-labelledby="how-heading" data-settle>
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-[18px] py-3.5">
        <h2 id="how-heading" className="text-h3 font-semibold">
          How the cloud is read
        </h2>
        <p className="min-w-0 flex-1 basis-60 text-caption text-ink-3">
          {mayChange ? "The scanner only reads." : "Only maintainers can change this."}
        </p>
        <Switch
          label="On for this project"
          checked={settings.enabled}
          disabled={off}
          onChange={(enabled) => {
            change({ enabled });
          }}
        />
      </header>
      <div className="grid gap-4 px-[18px] py-4 sm:grid-cols-3">
        <Field
          label="How deep"
          hint={
            settings.depth === "full"
              ? "Also runs Prowler, Checkov and Trivy. It can take an hour and more."
              : "cloudg alone, which takes minutes."
          }
        >
          {({ id, describedBy }) => (
            <Select
              id={id}
              aria-describedby={describedBy}
              disabled={off}
              value={settings.depth}
              onChange={(e) => {
                change({ depth: e.target.value as CloudSecurity["depth"] });
              }}
            >
              <option value="map">Map</option>
              <option value="full">Full scan</option>
            </Select>
          )}
        </Field>
        <Field label="By itself" hint="When a scanner is connected.">
          {({ id, describedBy }) => (
            <Select
              id={id}
              aria-describedby={describedBy}
              disabled={off}
              value={settings.schedule}
              onChange={(e) => {
                change({ schedule: e.target.value as CloudSecurity["schedule"] });
              }}
            >
              <option value="off">Never</option>
              <option value="daily">Every day</option>
              <option value="weekly">Every week</option>
            </Select>
          )}
        </Field>
        <Field
          label="Regions"
          hint="Empty for those the code uses, or all."
          error={wrong ? `${wrong} is not a region's name.` : undefined}
        >
          {({ id, describedBy, invalid }) => (
            <Input
              id={id}
              aria-describedby={describedBy}
              aria-invalid={invalid}
              disabled={!mayChange}
              placeholder="those of the code"
              value={regions}
              onChange={(e) => {
                setRegions(e.target.value);
              }}
              onBlur={() => {
                if (!wrong && named.join() !== (settings.regions ?? []).join())
                  change({ regions: named });
              }}
            />
          )}
        </Field>
      </div>
      {mayChange ? (
        <footer className="flex flex-wrap items-center gap-3 border-t border-line px-[18px] py-3">
          <p className="min-w-0 flex-1 basis-60 text-caption text-ink-3">
            {asked
              ? "This deletes what was read of the cloud, and cancels a scan. The next one brings it back."
              : "What was read is kept until the next reading, or until you delete it."}
          </p>
          {asked ? (
            <>
              <Button
                size="sm"
                onClick={() => {
                  setAsked(false);
                }}
              >
                Keep it
              </Button>
              <Button
                size="sm"
                variant="danger"
                disabled={forget.isPending}
                onClick={() => {
                  forget.mutate(null, {
                    onError: failed,
                    onSuccess: () => {
                      setAsked(false);
                    },
                  });
                }}
              >
                Delete it
              </Button>
            </>
          ) : (
            <Button
              size="sm"
              onClick={() => {
                setAsked(true);
              }}
            >
              <Trash2 aria-hidden size={13} /> Delete the reading
            </Button>
          )}
        </footer>
      ) : null}
    </section>
  );
}
