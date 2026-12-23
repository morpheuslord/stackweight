"use client";

import { ListRestart, Send, Sparkles } from "lucide-react";
import { useId, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import { Switch } from "@/components/ui/Switch";
import {
  AI_PROVIDERS,
  type AiModelProvider,
  type AiProvider,
  type AiSettings,
  type AiSettingsChange,
} from "@/lib/api/ai-source";
import { useAiModels, useAiSettings, useAiTest, useSaveAiSettings } from "@/lib/api/hooks/ai";

const SOURCE: Record<AiSettings["source"], string> = {
  saved: "saved here",
  environment: "from the AI_* variables until saved here",
  default: "not set up",
};

const URL_OK = /^https?:\/\/[^\s/@?#]+(?::\d+)?\/?$/;

interface Draft {
  enabled: boolean;
  provider: AiProvider;
  model: string;
  baseUrl: string;
  apiKey: string;
  clearKey: boolean;
}

function draftOf(s: AiSettings): Draft {
  return {
    enabled: s.enabled,
    provider: s.provider,
    model: s.model ?? "",
    baseUrl: s.base_url ?? "",
    apiKey: "",
    clearKey: false,
  };
}

/** Only what differs from the saved settings, so the audit log names real changes. */
function changesOf(saved: AiSettings, d: Draft): AiSettingsChange | null {
  const out: AiSettingsChange = {};
  if (d.enabled !== saved.enabled) out.enabled = d.enabled;
  if (d.provider !== saved.provider) out.provider = d.provider;
  if (d.model.trim() !== (saved.model ?? "")) out.model = d.model.trim();
  if (d.provider === "ollama" && d.baseUrl.trim() !== (saved.base_url ?? ""))
    out.base_url = d.baseUrl.trim();
  if (d.apiKey.trim()) out.api_key = d.apiKey.trim();
  if (d.clearKey) out.clear_api_key = true;
  return Object.keys(out).length ? out : null;
}

/** The form: provider, key or Ollama address, model from the provider's list, on/off. */
function SettingsForm({ saved }: { saved: AiSettings }) {
  const save = useSaveAiSettings();
  const models = useAiModels();
  const listId = useId();
  const [d, setD] = useState<Draft>(() => draftOf(saved));
  const [error, setError] = useState<string | undefined>();
  const [done, setDone] = useState(false);
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => {
    setD((x) => ({ ...x, [key]: value }));
    setDone(false);
    setError(undefined);
  };
  const hosted = d.provider !== "none" && d.provider !== "ollama";
  const sameProvider = d.provider === saved.provider;
  const keyKept = sameProvider && saved.api_key_set && !d.clearKey;
  const changes = changesOf(saved, d);
  const provider = AI_PROVIDERS.find((p) => p.id === d.provider);
  return (
    <form
      noValidate
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (d.provider === "ollama" && d.baseUrl.trim() && !URL_OK.test(d.baseUrl.trim())) {
          setError("Enter an http:// or https:// address, for example http://ollama:11434.");
          return;
        }
        if (!changes) return;
        save.mutate(changes, {
          onSuccess: (next) => {
            setD(draftOf(next));
            setDone(true);
          },
        });
      }}
    >
      <Switch
        label="AI explanations on for this instance"
        checked={d.enabled}
        disabled={d.provider === "none"}
        onChange={(v) => {
          set("enabled", v);
        }}
      />
      <Field label="Provider" hint={provider?.hint}>
        {({ id, describedBy }) => (
          <Select
            id={id}
            aria-describedby={describedBy}
            value={d.provider}
            onChange={(e) => {
              const next = e.target.value as AiProvider;
              setD((x) => ({
                ...x,
                provider: next,
                model: next === saved.provider ? (saved.model ?? "") : "",
                baseUrl: next === "ollama" ? (saved.base_url ?? "http://ollama:11434") : "",
                apiKey: "",
                clearKey: false,
                enabled: next === "none" ? false : x.enabled,
              }));
              models.reset();
              setDone(false);
            }}
          >
            {AI_PROVIDERS.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      {d.provider === "ollama" ? (
        <Field
          label="Ollama base URL"
          error={error}
          hint="The API server calls this address. In Docker Compose, http://ollama:11434; for another machine, its LAN address."
        >
          {({ id, describedBy, invalid }) => (
            <Input
              id={id}
              inputMode="url"
              spellCheck={false}
              autoComplete="off"
              value={d.baseUrl}
              placeholder="http://ollama:11434"
              aria-describedby={describedBy}
              aria-invalid={invalid}
              className="font-mono text-[12.5px]"
              onChange={(e) => {
                set("baseUrl", e.target.value);
              }}
            />
          )}
        </Field>
      ) : null}
      {hosted ? (
        <Field
          label="API key"
          hint={
            keyKept
              ? `A key ending in ${saved.api_key_last4 ?? "····"} is saved. Type a new one to replace it.`
              : "Stored encrypted on the server. Only its last four characters are ever shown."
          }
        >
          {({ id, describedBy }) => (
            <div className="flex gap-2">
              <Input
                id={id}
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={d.apiKey}
                placeholder={keyKept ? `····${saved.api_key_last4 ?? ""}` : "paste the key"}
                aria-describedby={describedBy}
                className="min-w-0 flex-1 font-mono text-[12.5px]"
                onChange={(e) => {
                  set("apiKey", e.target.value);
                }}
              />
              {keyKept ? (
                <Button
                  variant="ghost"
                  onClick={() => {
                    set("clearKey", true);
                  }}
                >
                  Remove key
                </Button>
              ) : null}
            </div>
          )}
        </Field>
      ) : null}
      {d.provider !== "none" ? (
        <Field
          label="Model"
          hint={
            models.data
              ? `${String(models.data.length)} models from ${provider?.label ?? "the provider"}. Pick one or type its id.`
              : "Load the provider's list, or type the model id."
          }
        >
          {({ id, describedBy }) => (
            <div className="flex gap-2">
              <Input
                id={id}
                list={listId}
                spellCheck={false}
                autoComplete="off"
                value={d.model}
                placeholder={d.provider === "ollama" ? "llama3.1:8b" : "model id"}
                aria-describedby={describedBy}
                className="min-w-0 flex-1 font-mono text-[12.5px]"
                onChange={(e) => {
                  set("model", e.target.value);
                }}
              />
              <datalist id={listId}>
                {(models.data ?? []).map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
              <Button
                pending={models.isPending}
                onClick={() => {
                  models.mutate({
                    provider: d.provider as AiModelProvider,
                    ...(d.apiKey.trim() ? { apiKey: d.apiKey.trim() } : {}),
                    ...(d.provider === "ollama" && d.baseUrl.trim()
                      ? { baseUrl: d.baseUrl.trim() }
                      : {}),
                  });
                }}
              >
                <ListRestart aria-hidden size={13} />
                Load models
              </Button>
            </div>
          )}
        </Field>
      ) : null}
      <ErrorNote error={models.error} />
      <ErrorNote error={save.error} />
      <div className="flex items-center gap-3">
        <Button type="submit" variant="primary" disabled={!changes} pending={save.isPending}>
          Save AI settings
        </Button>
        {done ? (
          <span role="status" className="text-caption text-ink-2">
            Saved
          </span>
        ) : null}
      </div>
    </form>
  );
}

/**
 * Optional AI explanations: the provider, model and key, a test prompt, and what the provider
 * receives. Organisations turn explanations on in their own settings as well.
 */
export function AiPanel() {
  const settings = useAiSettings();
  const test = useAiTest();
  const s = settings.data;
  return (
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
      <Panel
        title="AI explanations"
        description="Lets members ask a model to explain computed load, cost and bottlenecks in plain words. It never changes an estimate. Each organisation turns it on too."
        actions={
          s ? (
            s.enabled && !s.missing ? (
              <Badge tone="low" dot>
                on
              </Badge>
            ) : (
              <Badge dashed>off</Badge>
            )
          ) : null
        }
      >
        <QueryState query={settings} what="the AI settings">
          {s ? (
            <div className="flex flex-col gap-4">
              <p className="text-caption text-ink-3">
                Settings {SOURCE[s.source]}
                {s.egress_host ? (
                  <>
                    {" "}
                    · the API server calls{" "}
                    <span className="font-mono text-[12px] text-ink-2">{s.egress_host}</span>
                  </>
                ) : null}
              </p>
              {s.missing && s.provider !== "none" ? <Note tone="warn">{s.missing}</Note> : null}
              <SettingsForm saved={s} />
            </div>
          ) : null}
        </QueryState>
      </Panel>
      <div className="flex flex-col gap-5">
        <Panel
          title="Send a test prompt"
          description="Sends one short fixed sentence with the saved settings. No scan data goes with it."
        >
          <div className="flex flex-col gap-3">
            <div>
              <Button
                variant="primary"
                pending={test.isPending}
                disabled={!s || s.provider === "none"}
                onClick={() => {
                  test.mutate();
                }}
              >
                <Send aria-hidden size={13} />
                Send test prompt
              </Button>
            </div>
            {test.data ? (
              test.data.ok ? (
                <div role="status" className="note ok">
                  <Sparkles aria-hidden size={15} />
                  <span>
                    {test.data.model ?? "The model"} answered
                    {test.data.duration_ms !== null
                      ? ` in ${(test.data.duration_ms / 1000).toFixed(1)} s`
                      : ""}
                    : &ldquo;{test.data.reply}&rdquo;
                  </span>
                </div>
              ) : (
                <Note tone="err" role="alert">
                  No answer. {test.data.error ?? "The provider gave no reason."}
                </Note>
              )
            ) : null}
            <ErrorNote error={test.error} />
          </div>
        </Panel>
        <Panel title="What the provider receives">
          <ul className="flex list-disc flex-col gap-1.5 pl-4 text-control text-ink-2">
            <li>
              Computed results only: resource addresses, types, regions and size classes, the links
              between them, costs, utilisation, bottlenecks and why parts are unpriced.
            </li>
            <li>
              Never uploaded files, other attribute values, variables, secrets or anyone&rsquo;s
              email.
            </li>
            <li>People see the exact text before their first request.</li>
            <li>
              Logs keep the provider, model, token counts and duration, never the text or the key.
            </li>
          </ul>
        </Panel>
      </div>
    </div>
  );
}
