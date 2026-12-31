import { CopyButton } from "@/components/ui/CopyButton";
import type { CreatedAgentKey } from "@/lib/api/types";
import { shortDate } from "@/lib/format";
import { useOrigin } from "@/lib/useOrigin";

/** Shows a new agent key once. The server keeps only its hash, so this is the only chance to copy it. */
export function NewKeyNotice({
  created,
}: {
  created: Pick<CreatedAgentKey, "name" | "key" | "expires_at" | "scopes">;
}) {
  const origin = useOrigin();
  const scanner = created.scopes.every((s) => s === "security.scan");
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
        Expires {shortDate(created.expires_at)}.{" "}
        {scanner ? (
          <>
            Put it in <code>SCANNER_KEYS</code> next to the compose file, then start the scanner.
          </>
        ) : (
          <>
            In a build, put it in <code>STACKWEIGHT_AGENT_KEY</code> and this site&apos;s address in{" "}
            <code>STACKWEIGHT_AGENT_URL</code>. On a machine, run{" "}
            <code>stackweight login {origin} --key</code> and paste it.
          </>
        )}
      </p>
    </div>
  );
}
