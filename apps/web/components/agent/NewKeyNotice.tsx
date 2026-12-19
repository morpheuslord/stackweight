import { CopyButton } from "@/components/ui/CopyButton";
import type { CreatedAgentKey } from "@/lib/api/types";
import { shortDate } from "@/lib/format";

/** Shows a new agent key once. The server keeps only its hash, so this is the only chance to copy it. */
export function NewKeyNotice({ created }: { created: CreatedAgentKey }) {
  return (
    <div role="status" className="rounded-panel border-2 border-band-low bg-band-low-weak p-4">
      <p className="font-semibold text-ink">Key &ldquo;{created.name}&rdquo; created</p>
      <p className="mt-1 text-caption text-ink-2">
        Copy it now. Stackweight shows it once and keeps only a hash.
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <code
          data-testid="new-agent-key"
          className="min-w-0 flex-1 truncate rounded-control border border-line bg-surface px-3 py-2 text-caption text-ink"
        >
          {created.key}
        </code>
        <CopyButton text={created.key} label="Copy key" size="sm" />
      </div>
      <p className="mt-2 text-caption text-ink-2">
        Expires {shortDate(created.expires_at)}. On the machine, run{" "}
        <code>stackweight agent login --store-key</code> and paste it, or set{" "}
        <code>STACKWEIGHT_AGENT_KEY</code>.
      </p>
    </div>
  );
}
