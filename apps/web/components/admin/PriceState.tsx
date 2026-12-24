import type { ProviderLibrary } from "@/lib/api/prices-source";
import { cn } from "@/lib/cn";

type StateKey = "active" | "building" | "superseded" | "failed" | "none" | "off";

const STATE: Record<StateKey, { text: string; tone: string; mark: string }> = {
  active: { text: "Active", tone: "text-band-low", mark: "bg-band-low" },
  building: { text: "Pulling", tone: "text-band-mid", mark: "hatch-mid" },
  superseded: { text: "Kept", tone: "text-ink-3", mark: "bg-line-strong" },
  failed: { text: "Failed", tone: "text-band-high", mark: "hatch-high" },
  none: { text: "No prices", tone: "text-band-high", mark: "hatch-high" },
  off: { text: "Not configured", tone: "text-ink-3", mark: "bg-line-strong" },
};

/** A snapshot or provider state, as a mark and a word. */
export function State({ status }: { status: StateKey }) {
  const s = STATE[status];
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-caption font-semibold", s.tone)}>
      <span aria-hidden className={cn("inline-block size-2.5 rounded-[2px]", s.mark)} />
      {s.text}
    </span>
  );
}

/** The state a provider shows: a pull in progress wins over the latest result. */
export function providerState(p: ProviderLibrary): StateKey {
  if (p.running) return "building";
  if (!p.configured && !p.active) return "off";
  const newest = p.snapshots[0];
  if (newest?.status === "failed") return "failed";
  return p.active ? "active" : "none";
}
