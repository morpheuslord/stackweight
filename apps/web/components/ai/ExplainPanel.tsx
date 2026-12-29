"use client";

import { ChevronRight, MessageSquareText, Sparkles } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Note } from "@/components/ui/Note";
import type {
  ExplainPreview,
  ExplainRequest,
  ExplainTopic,
  Explanation,
} from "@/lib/api/ai-source";
import { useAiStatus, useExplain, useExplainPreview } from "@/lib/api/hooks/ai";
import type { ScenarioInput } from "@/lib/api/types";
import { LENS_LABEL, type LensId } from "@/lib/lenses/types";
import { AnswerText } from "./AnswerText";

const SEEN_KEY = "sw.ai.previewed";
const MAX_QUESTION = 500;

/** Whether this browser has already shown what gets sent to this provider and model. */
function seen(target: string): boolean {
  try {
    return window.localStorage.getItem(SEEN_KEY) === target;
  } catch {
    return false;
  }
}

function remember(target: string): void {
  try {
    window.localStorage.setItem(SEEN_KEY, target);
  } catch {
    // Private mode: the preview simply shows again next time.
  }
}

/** The exact text sent to the provider, in a disclosure. */
export function SentPreview({
  preview,
  open,
  onToggle,
}: {
  preview: ExplainPreview;
  open?: boolean;
  onToggle?: (open: boolean) => void;
}) {
  return (
    <details
      className="group rounded-control border border-line bg-surface-2"
      open={open}
      onToggle={(e) => onToggle?.((e.target as HTMLDetailsElement).open)}
    >
      <summary className="flex cursor-pointer list-none flex-wrap items-center gap-x-1.5 gap-y-0.5 px-3 py-2 text-caption font-medium text-ink-2 select-none [&::-webkit-details-marker]:hidden">
        <ChevronRight aria-hidden size={13} className="transition-transform group-open:rotate-90" />
        <span className="whitespace-nowrap">What gets sent</span>
        <span className="ml-auto font-mono text-[11px] font-normal whitespace-nowrap text-ink-3">
          {preview.chars.toLocaleString()} chars to {preview.egress_host ?? preview.provider}
        </span>
      </summary>
      <div className="border-t border-line px-3 py-2.5">
        <p className="mb-2 text-caption text-ink-3">
          Only results Stackweight computed. No uploaded files, other attribute values, secrets or
          emails.{preview.truncated ? " Long lists are cut to the busiest and costliest rows." : ""}
        </p>
        <p className="readout-k mb-1">Instructions</p>
        <pre
          tabIndex={0}
          aria-label="Instructions sent"
          className="code mb-2 max-h-40 overflow-auto font-mono text-[11px] leading-relaxed whitespace-pre-wrap"
        >
          {preview.system}
        </pre>
        <p className="readout-k mb-1">Scan results and request</p>
        <pre
          tabIndex={0}
          aria-label="Scan results and request sent"
          className="code max-h-72 overflow-auto font-mono text-[11px] leading-relaxed whitespace-pre-wrap"
        >
          {preview.prompt}
        </pre>
      </div>
    </details>
  );
}

interface ExplainPanelProps {
  scanId: string;
  /** The scenario as the workspace holds it, unsaved changes included. */
  input: ScenarioInput;
  /** The view on show; its Explain button follows it. */
  /** The running cloud is never sent to an AI provider, so its lens has no explanation. */
  lens: Exclude<LensId, "security">;
  /** The selected resource, for "Explain this resource". */
  address: string | null;
  /** The organisation's slug, to link its settings when explanations are off there. */
  org: string;
}

interface Asked {
  request: ExplainRequest;
  label: string;
}

/**
 * Explain with AI, under the Inspector: an Explain button for the view on show and for the
 * selected resource, a question box, the answer, and the exact text sent. The first request
 * from this browser shows that text and waits for Send.
 */
export function ExplainPanel({ scanId, input, lens, address, org }: ExplainPanelProps) {
  const status = useAiStatus(scanId);
  const preview = useExplainPreview(scanId);
  const explain = useExplain(scanId);
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState<Asked | null>(null);
  const [answer, setAnswer] = useState<{
    asked: Asked;
    result: Explanation;
    input: ScenarioInput;
  } | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const answerRef = useRef<HTMLDivElement>(null);
  const s = status.data;
  const target = s ? `${s.provider ?? ""}:${s.model ?? ""}` : "";

  useEffect(() => {
    if (answer) answerRef.current?.focus();
  }, [answer]);

  if (status.isPending) return null;
  if (!s) return null;

  const send = (asked: Asked) => {
    remember(target);
    setPending(null);
    explain.mutate(asked.request, {
      onSuccess: (result) => {
        setAnswer({ asked, result, input });
      },
    });
  };
  const ask = (asked: Asked) => {
    explain.reset();
    setPreviewOpen(false);
    preview.mutate(asked.request, {
      onSuccess: () => {
        if (seen(target)) send(asked);
        else {
          setPending(asked);
          setPreviewOpen(true);
        }
      },
    });
  };
  const topic: ExplainTopic = lens;
  const busy = preview.isPending || explain.isPending;

  return (
    <section
      aria-labelledby="ai-explain-heading"
      className="border-t border-line px-[18px] pt-4 pb-6"
    >
      <div className="flex items-center gap-2">
        <Sparkles aria-hidden size={14} className="text-ink-3" />
        <h3 id="ai-explain-heading" className="text-caption font-medium text-ink">
          Explain with AI
        </h3>
        {s.available && s.model ? (
          <span className="ml-auto truncate font-mono text-[11px] text-ink-3">
            {s.provider_label} · {s.model}
          </span>
        ) : null}
      </div>
      {!s.available ? (
        <Note className="mt-3">
          {s.message ??
            "AI explanations are off. An administrator can turn them on in Admin settings."}
          {s.reason === "org_off" && s.can_enable_org ? (
            <>
              {" "}
              <Link href={`/${org}/settings`} className="link">
                Open the organisation&rsquo;s settings
              </Link>
            </>
          ) : null}
        </Note>
      ) : (
        <div className="mt-3 flex flex-col gap-3">
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              disabled={busy}
              onClick={() => {
                ask({ request: { topic, input }, label: `the ${LENS_LABEL[lens]} view` });
              }}
            >
              Explain the {LENS_LABEL[lens].toLowerCase()} view
            </Button>
            {address ? (
              <Button
                size="sm"
                disabled={busy}
                onClick={() => {
                  ask({ request: { topic: "resource", input, address }, label: address });
                }}
              >
                Explain this resource
              </Button>
            ) : null}
          </div>
          <form
            className="flex flex-col gap-1.5"
            onSubmit={(e) => {
              e.preventDefault();
              const q = question.trim();
              if (!q) return;
              ask({
                request: { topic: "question", input, address, question: q },
                label: "your question",
              });
            }}
          >
            <label htmlFor="ai-ask" className="text-caption text-ink-3">
              Ask about this scan
            </label>
            <div className="flex gap-2">
              <textarea
                id="ai-ask"
                rows={2}
                maxLength={MAX_QUESTION}
                value={question}
                placeholder="Why is the database the bottleneck?"
                className="textarea min-h-0 flex-1 text-control"
                onChange={(e) => {
                  setQuestion(e.target.value);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                    e.preventDefault();
                    e.currentTarget.form?.requestSubmit();
                  }
                }}
              />
              <Button
                type="submit"
                size="sm"
                disabled={busy || !question.trim()}
                className="self-end"
              >
                <MessageSquareText aria-hidden size={13} />
                Ask
              </Button>
            </div>
          </form>
          {busy ? (
            <p role="status" className="text-caption text-ink-3">
              {preview.isPending
                ? "Gathering the results to send"
                : `Asking ${s.provider_label ?? "the provider"}`}
            </p>
          ) : null}
          {pending && preview.data ? (
            <div className="flex flex-col gap-2 rounded-control border border-line-strong p-3">
              <p className="text-caption text-ink-2">
                Before the first request, this is exactly what goes to {s.provider_label}
                {s.egress_host ? ` (${s.egress_host})` : ""} to explain {pending.label}.
              </p>
              <SentPreview preview={preview.data} open={previewOpen} onToggle={setPreviewOpen} />
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="primary"
                  onClick={() => {
                    send(pending);
                  }}
                >
                  Send
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setPending(null);
                  }}
                >
                  Cancel
                </Button>
              </div>
            </div>
          ) : null}
          <ErrorNote error={preview.error ?? explain.error} />
          {answer && !explain.isPending ? (
            <div
              ref={answerRef}
              tabIndex={-1}
              aria-live="polite"
              aria-label={`Explanation of ${answer.asked.label}`}
              className="flex flex-col gap-2.5 rounded-control border border-line bg-surface p-3 outline-none focus-visible:shadow-[var(--ring)]"
            >
              <p className="readout-k">Explanation of {answer.asked.label}</p>
              <AnswerText text={answer.result.text} />
              {answer.input !== input ? (
                <Note tone="warn">
                  The scenario changed after this answer. Ask again to explain the new figures.
                </Note>
              ) : null}
              <p className="text-[11.5px] text-ink-3">
                Written by {answer.result.model} through {answer.result.provider_label} from the
                figures Stackweight computed. It can be wrong and never changes the estimate.
              </p>
              {preview.data ? <SentPreview preview={preview.data} /> : null}
            </div>
          ) : null}
        </div>
      )}
    </section>
  );
}
