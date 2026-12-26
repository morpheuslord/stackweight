"use client";

import { RefreshCw } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { ScrollBox } from "@/components/ui/ScrollBox";
import { useRefreshPricing } from "@/lib/api/hooks/admin";
import type { PriceProvider, ProviderLibrary } from "@/lib/api/prices-source";
import { ago } from "@/lib/format";
import { now } from "@/lib/now";
import { State, providerState } from "./PriceState";

/** One platform whose prices are read from its published pages. */
function PlatformRow({ p, onPull }: { p: ProviderLibrary; onPull: (p: PriceProvider) => void }) {
  const refresh = useRefreshPricing();
  const client = useQueryClient();
  const active = p.active;
  const failed = p.snapshots[0]?.status === "failed" ? p.snapshots[0] : null;
  const pulled = active ? (active.activated_at ?? active.started_at) : null;
  return (
    <tr className="border-t border-line align-top">
      <th scope="row" className="px-3 py-2.5 pl-4 text-left font-medium text-ink">
        {p.label}
      </th>
      <td className="px-3 py-2.5">
        <State status={providerState(p)} />
        {failed?.failure ? <span className="mt-0.5 block text-ink-3">{failed.failure}</span> : null}
      </td>
      <td className="tnum px-3 py-2.5 text-ink">{active ? active.row_count : "-"}</td>
      <td className="px-3 py-2.5 text-ink-2">
        {pulled ? <time dateTime={pulled}>{ago(pulled, now())}</time> : "-"}
      </td>
      <td className="max-w-[420px] px-3 py-2.5 text-ink-2">
        {active?.problems.length ? (
          <details>
            <summary className="cursor-pointer font-medium text-band-mid">
              {active.problems.length} not found on the page
            </summary>
            <ul className="mt-1 flex flex-col gap-1">
              {active.problems.map((problem) => (
                <li key={problem} className="break-words text-ink-3">
                  {problem}
                </li>
              ))}
            </ul>
            {active.kept_rows ? (
              <p className="mt-1 text-ink-3">
                Estimates use the last price read for {active.kept_rows} of them.
              </p>
            ) : null}
          </details>
        ) : active ? (
          "Every price was found"
        ) : (
          "Prices show as unknown until a pull finishes"
        )}
      </td>
      <td className="px-3 py-2 pr-4 text-right">
        <Button
          size="sm"
          pending={refresh.isPending}
          disabled={Boolean(p.running)}
          aria-label={`Pull now: ${p.label} prices`}
          onClick={() => {
            refresh.mutate(
              { providers: [p.provider], force: false },
              {
                onSuccess: () => {
                  void client.invalidateQueries({ queryKey: ["prices"] });
                  onPull(p.provider);
                },
              },
            );
          }}
        >
          <RefreshCw aria-hidden size={13} />
          Pull now
        </Button>
        {refresh.isSuccess ? (
          <span role="status" className="mt-1 block text-band-low">
            Queued.
          </span>
        ) : null}
        <ErrorNote error={refresh.error} />
      </td>
    </tr>
  );
}

/**
 * Edge, hosting and data platforms: they publish no price list to download, so the pricing
 * worker reads each platform's own pricing page on the same schedule as the clouds.
 */
export function PlatformPulls({
  providers,
  onPull,
}: {
  providers: ProviderLibrary[];
  onPull: (p: PriceProvider) => void;
}) {
  return (
    <section aria-labelledby="platform-pulls" className="mt-2 flex flex-col gap-3">
      <div>
        <h3 id="platform-pulls" className="type-heading text-body font-semibold text-ink">
          Edge, hosting and data platforms
        </h3>
        <p className="max-w-[75ch] text-caption text-ink-3">
          These platforms publish pricing pages and no price list. Each pull reads the pages again
          and finds every price by its place on the page. A price that has moved keeps its last
          known value and is listed here.
        </p>
      </div>
      <ScrollBox
        label="Prices of edge, hosting and data platforms"
        className="rounded-panel border border-line bg-surface"
      >
        <table className="w-full min-w-[820px] text-left text-caption">
          <caption className="sr-only">Prices of edge, hosting and data platforms</caption>
          <thead>
            <tr className="border-b border-line text-micro text-ink-3">
              {["Platform", "State", "Prices", "Read", "Pages", ""].map((h) => (
                <th key={h || "pull"} scope="col" className="px-3 py-2.5 font-medium first:pl-4">
                  {h || <span className="sr-only">Pull</span>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {providers.map((p) => (
              <PlatformRow key={p.provider} p={p} onPull={onPull} />
            ))}
          </tbody>
        </table>
      </ScrollBox>
    </section>
  );
}
