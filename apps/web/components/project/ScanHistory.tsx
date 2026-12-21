import Link from "next/link";
import { Badge } from "@/components/ui/Badge";
import type { ScanSummary } from "@/lib/api/types";
import { ago, money, percent } from "@/lib/format";
import { now } from "@/lib/now";

const STATUS_TONE = {
  done: "low",
  failed: "high",
  queued: "neutral",
  parsing: "accent",
  evaluating: "accent",
} as const;

export function ScanHistory({ base, scans }: { base: string; scans: ScanSummary[] }) {
  return (
    <div className="overflow-x-auto rounded-panel border border-line bg-surface">
      <table className="w-full min-w-[900px] border-collapse text-left text-body">
        <caption className="sr-only">Scan history</caption>
        <thead>
          <tr className="border-b border-line text-caption text-ink-3">
            {[
              "Scan",
              "Source",
              "Kind",
              "Resources",
              "Monthly",
              "Coverage",
              "First bottleneck",
              "When",
              "By",
            ].map((h, i) => (
              <th
                key={h}
                scope="col"
                className={`px-4 py-2.5 font-medium ${i >= 3 && i <= 5 ? "text-right" : ""}`}
              >
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {scans.map((s) => (
            <tr key={s.id} className="border-b border-line last:border-b-0 hover:bg-surface-2">
              <th scope="row" className="px-4 py-2.5 font-medium">
                {s.status === "done" ? (
                  <Link
                    href={`${base}/scans/${s.id}`}
                    className="text-accent underline underline-offset-4"
                  >
                    {s.number}
                  </Link>
                ) : (
                  <span className="text-ink-2">{s.number}</span>
                )}
              </th>
              <td className="px-4 py-2.5 capitalize">{s.source}</td>
              <td className="px-4 py-2.5 capitalize">{s.stack_kind}</td>
              <td className="tnum px-4 py-2.5 text-right">{s.resource_count ?? "n/a"}</td>
              <td className="tnum px-4 py-2.5 text-right">
                {s.status === "done" ? (
                  money(s.monthly)
                ) : (
                  <Badge tone={STATUS_TONE[s.status]}>{s.status}</Badge>
                )}
              </td>
              <td className="tnum px-4 py-2.5 text-right">
                {s.coverage === null ? "n/a" : percent(s.coverage)}
              </td>
              <td className="px-4 py-2.5">
                {s.error ? (
                  <span className="text-caption text-band-high">{s.error}</span>
                ) : s.first_bottleneck ? (
                  <span>
                    <span className="font-medium text-band-high">{s.first_bottleneck.label}</span>{" "}
                    at {s.first_bottleneck.at}
                  </span>
                ) : (
                  <span className="text-ink-3">n/a</span>
                )}
              </td>
              <td className="px-4 py-2.5 whitespace-nowrap text-ink-2">
                {ago(s.created_at, now())}
              </td>
              <td className="px-4 py-2.5 whitespace-nowrap text-ink-2">{s.created_by}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
