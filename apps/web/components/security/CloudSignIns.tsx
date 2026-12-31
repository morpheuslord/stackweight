"use client";

import { useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { CopyButton } from "@/components/ui/CopyButton";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select, Textarea } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { QueryState } from "@/components/ui/QueryState";
import { useScans } from "@/lib/api/hooks/projects";
import { useCloudSignIns, useForgetSignIn, useSaveSignIn } from "@/lib/api/hooks/security";
import type { Cloud, CloudSignIn, CloudSignIns as Found } from "@/lib/api/security-source";
import type { Project } from "@/lib/api/types";
import { ago } from "@/lib/format";
import { now } from "@/lib/now";
import { toast } from "@/lib/toast";
import { CLOUDS, KINDS, type Box, type Entry, detailsOf, wrongIn } from "./sign-in-forms";

/**
 * How a scan signs in to the project's clouds: with OpenID Connect or with a stored key, for each
 * environment. Only maintainers see it.
 */
export function CloudSignIns({
  project,
  environment: shown,
}: {
  project: Project;
  environment: string;
}) {
  const [environment, setEnvironment] = useState(shown);
  const scans = useScans(project.id);
  const found = useCloudSignIns(project.id, environment);
  const named = [...new Set([shown, ...(scans.data ?? []).map((s) => s.environment ?? "")])]
    .filter(Boolean)
    .sort();
  return (
    <section className="sheet" aria-labelledby="sign-in-heading" data-settle>
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-[18px] py-3.5">
        <h2 id="sign-in-heading" className="text-h3 font-semibold">
          Sign-in to your clouds
        </h2>
        <p className="min-w-0 flex-1 basis-60 text-caption text-ink-3">
          The scanner gets it for a scan of this project only. Give it an access that may only read.
        </p>
        {named.length ? (
          <label className="flex items-center gap-2 text-caption text-ink-2">
            Used for
            <Select
              compact
              value={environment}
              onChange={(e) => {
                setEnvironment(e.target.value);
              }}
            >
              <option value="">every other environment</option>
              {named.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </Select>
          </label>
        ) : null}
      </header>
      <QueryState query={found} what="the sign-ins" rows={3}>
        {found.data ? (
          <ul key={environment}>
            {CLOUDS.map(({ id, name }) => (
              <Row
                key={id}
                cloud={id}
                name={name}
                project={project}
                environment={environment}
                found={found.data}
              />
            ))}
          </ul>
        ) : null}
      </QueryState>
    </section>
  );
}

function Row({
  cloud,
  name,
  project,
  environment,
  found,
}: {
  cloud: Cloud;
  name: string;
  project: Project;
  environment: string;
  found: Found;
}) {
  const [open, setOpen] = useState(false);
  const [asked, setAsked] = useState(false);
  const forget = useForgetSignIn(project.id, environment);
  const kept = found.sign_ins.find((s) => s.cloud === cloud);
  const kind = KINDS.find((k) => k.kinds.includes(kept?.details.kind ?? ""));
  return (
    <li className="border-b border-line px-[18px] py-3.5 last:border-b-0">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1 basis-60">
          <h3 className="flex items-center gap-2 font-medium">
            {name}
            {kind ? (
              <Badge tone="low" dot>
                {kind.short}
              </Badge>
            ) : (
              <Badge dashed>not set</Badge>
            )}
          </h3>
          <p className="mt-0.5 text-caption break-words text-ink-3">
            {kept ? <Who kept={kept} /> : "A scan uses the scanner's own sign-in, when it has one."}
          </p>
        </div>
        {asked ? (
          <>
            <p className="text-caption text-ink-2">
              This forgets it here. What {name} trusts or issued is removed there.
            </p>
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
                forget.mutate(cloud, {
                  onError: (e) => {
                    toast({ title: e.message, tone: "err" });
                  },
                  onSuccess: () => {
                    setAsked(false);
                    setOpen(false);
                  },
                });
              }}
            >
              Remove it
            </Button>
          </>
        ) : (
          <>
            {kept ? (
              <Button
                size="sm"
                aria-label={`Remove the sign-in to ${name}`}
                onClick={() => {
                  setAsked(true);
                }}
              >
                Remove
              </Button>
            ) : null}
            <Button
              size="sm"
              aria-expanded={open}
              aria-label={`${kept ? "Change the" : "Set up a"} sign-in to ${name}`}
              onClick={() => {
                setOpen(!open);
              }}
            >
              {open ? "Close" : kept ? "Change" : "Set up"}
            </Button>
          </>
        )}
      </div>
      {open ? (
        <Form
          cloud={cloud}
          name={name}
          project={project}
          environment={environment}
          found={found}
          kept={kept}
          done={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </li>
  );
}

function Who({ kept }: { kept: CloudSignIn }) {
  const d = kept.details;
  const who =
    "role_arn" in d
      ? d.role_arn
      : "access_key_id" in d
        ? `Access key ${d.access_key_id}`
        : "client_id" in d
          ? `App ${d.client_id} in subscription ${d.subscription_id}`
          : `${d.service_account} for ${d.project_id}`;
  return (
    <>
      {who}.{" "}
      {kept.last_used_at ? `Last used ${ago(kept.last_used_at, now())}.` : "No scan used it yet."}
    </>
  );
}

function Form({
  cloud,
  name,
  project,
  environment,
  found,
  kept,
  done,
}: {
  cloud: Cloud;
  name: string;
  project: Project;
  environment: string;
  found: Found;
  kept: CloudSignIn | undefined;
  done: () => void;
}) {
  const save = useSaveSignIn(project.id, environment);
  const before = KINDS.find((k) => k.cloud === cloud && k.kinds.includes(kept?.details.kind ?? ""));
  const ways = KINDS.filter((k) => k.cloud === cloud);
  const [way, setWay] = useState(before ?? ways[found.oidc_problem ? 1 : 0] ?? KINDS[0]);
  const [entry, setEntry] = useState<Entry>(before ? { ...kept?.details } : {});
  const [tried, setTried] = useState(false);
  if (!way) return null;
  // A key that is kept can stay, as long as it is the same one.
  const wrong = wrongIn(way, entry, before === way);
  const blocked = way.oidc && found.oidc_problem;
  return (
    <form
      noValidate
      autoComplete="off"
      className="mt-3.5 flex flex-col gap-4 border-t border-line pt-3.5"
      onSubmit={(e) => {
        e.preventDefault();
        setTried(true);
        if (Object.keys(wrong).length || blocked) return;
        save.mutate(detailsOf(way, entry), {
          onSuccess: () => {
            setEntry({});
            toast({ title: `Saved. The next scan signs in to ${name} with it.` });
            done();
          },
        });
      }}
    >
      <fieldset className="flex flex-wrap gap-x-6 gap-y-2">
        <legend className="sr-only">How to sign in to {name}</legend>
        {ways.map((w) => (
          <label key={w.id} className="flex items-start gap-2">
            <input
              type="radio"
              name={`way-${cloud}`}
              className="mt-1"
              checked={w === way}
              onChange={() => {
                setWay(w);
                setTried(false);
                save.reset();
              }}
            />
            <span>
              {w.label}
              <span className="block text-caption text-ink-3">{w.detail}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {blocked ? (
        <Note tone="warn">{found.oidc_problem} Use a stored key, or change the address.</Note>
      ) : null}
      {way.oidc && !blocked ? (
        <div className="flex flex-col gap-1.5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-caption text-ink-2">
              1. Run this once in {way.shell}. It makes an access that may only read, for this
              project alone{environment ? ` and its ${environment} environment` : ""}.
            </p>
            <CopyButton text={found.commands[cloud] ?? ""} label="Copy commands" size="sm" />
          </div>
          <CodeBlock label={`Commands for ${name}`} className="max-h-64 overflow-auto">
            {found.commands[cloud]}
          </CodeBlock>
          <p className="text-caption text-ink-3">
            {name} reads this server&apos;s public keys, so <code>{found.issuer}</code> has to be
            open to the internet. Nothing else has to.
          </p>
          <p className="mt-1.5 text-caption text-ink-2">2. Enter what it printed at the end.</p>
        </div>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2">
        {way.boxes.map((box) => (
          <Entered
            key={`${way.id} ${box.name}`}
            box={box}
            value={entry[box.name] ?? ""}
            error={tried ? wrong[box.name] : undefined}
            stays={box.secret === true && before === way}
            onChange={(value) => {
              setEntry({ ...entry, [box.name]: value });
              save.reset();
            }}
          />
        ))}
      </div>
      <ErrorNote error={save.error} />
      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="submit"
          variant="primary"
          pending={save.isPending}
          disabled={Boolean(blocked)}
        >
          Save
        </Button>
        <p className="min-w-0 flex-1 basis-60 text-caption text-ink-3">
          {way.oidc
            ? "There is no key to keep: the server signs in anew for each scan."
            : "The key is kept encrypted. Nobody can read it here again."}
        </p>
      </div>
    </form>
  );
}

function Entered({
  box,
  value,
  error,
  stays,
  onChange,
}: {
  box: Box;
  value: string;
  error: string | undefined;
  stays: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <Field
      label={box.label}
      hint={stays ? "Leave it empty to keep the one from before." : box.hint}
      error={error}
      className={box.long ? "sm:col-span-2" : undefined}
    >
      {({ id, describedBy, invalid }) => {
        const shared = {
          id,
          value,
          spellCheck: false,
          autoComplete: box.secret ? "new-password" : "off",
          placeholder: box.example,
          "aria-describedby": describedBy,
          "aria-invalid": invalid,
          onChange: (e: { target: { value: string } }) => {
            onChange(e.target.value);
          },
        };
        return box.secret && box.long ? (
          <Textarea rows={4} {...shared} />
        ) : (
          <Input type={box.secret ? "password" : "text"} {...shared} />
        );
      }}
    </Field>
  );
}
