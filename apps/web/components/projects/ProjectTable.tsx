import Link from "next/link";
import { Badge } from "@/components/ui/Badge";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { RangeRule } from "@/components/ui/RangeRule";
import { Ring } from "@/components/ui/Ring";
import type { Project } from "@/lib/api/types";
import { bandOf } from "@/lib/lenses/bands";
import { ago, percent, costTotal } from "@/lib/format";
import { now } from "@/lib/now";

/** The band of the top bottleneck; unbounded or unknown utilisation reads as high. */
export function bottleneckBand(util: number | null | undefined) {
  return util === null || util === undefined ? "high" : bandOf(util);
}

const BAND_TEXT = { low: "text-band-low", mid: "text-band-mid", high: "text-band-high" } as const;

/** Projects with their latest estimate, coverage and top bottleneck. */
export function ProjectTable({ org, projects }: { org: string; projects: Project[] }) {
  return (
    <div className="overflow-x-auto rounded-panel border border-line bg-surface">
      <table className="w-full min-w-[820px] border-collapse text-left">
        <caption className="sr-only">Projects in {org}</caption>
        <thead>
          <tr className="border-b border-line text-caption text-ink-3">
            <th scope="col" className="px-5 py-3 font-medium">
              Project
            </th>
            <th scope="col" className="w-[190px] px-4 py-3 font-medium">
              Monthly estimate
            </th>
            <th scope="col" className="px-4 py-3 font-medium">
              Coverage
            </th>
            <th scope="col" className="px-4 py-3 font-medium">
              Top bottleneck
            </th>
            <th scope="col" className="px-5 py-3 font-medium">
              Last scan
            </th>
          </tr>
        </thead>
        <tbody>
          {projects.map((p) => (
            <tr
              key={p.id}
              className="group border-b border-line last:border-b-0 hover:bg-surface-2"
            >
              <td className="px-5 py-4 align-top">
                <div className="flex items-center gap-2">
                  <Link
                    href={`/${org}/p/${p.slug}`}
                    className="type-heading text-lead text-ink hover:text-accent hover:underline"
                  >
                    {p.name}
                  </Link>
                  <Badge tone={p.my_role === "viewer" ? "neutral" : "accent"}>{p.my_role}</Badge>
                </div>
                <p className="mt-1 text-caption text-ink-3">{p.summary}</p>
              </td>
              <td className="px-4 py-4 align-top">
                {p.baseline ? (
                  <>
                    <span className="type-figure text-h2">
                      {costTotal(p.baseline.monthly, p.baseline.unpriced).text}
                    </span>
                    {costTotal(p.baseline.monthly, p.baseline.unpriced).note ? (
                      <span className="block text-micro font-medium text-band-mid">
                        {costTotal(p.baseline.monthly, p.baseline.unpriced).note}
                      </span>
                    ) : null}
                    <RangeRule
                      low={p.baseline.range.low}
                      expected={p.baseline.monthly}
                      high={p.baseline.range.high}
                      className="block w-[150px]"
                    />
                    {p.baseline.evaluated_at ? (
                      <span className="mt-1 block text-caption text-ink-3">
                        Evaluated {ago(p.baseline.evaluated_at, now())}
                      </span>
                    ) : null}
                  </>
                ) : (
                  <span className="text-caption text-ink-3">No estimate yet</span>
                )}
              </td>
              <td className="px-4 py-4 align-top">
                {p.baseline ? (
                  <div className="flex items-center gap-2">
                    <Ring
                      value={p.baseline.coverage}
                      size={34}
                      label={`Coverage ${percent(p.baseline.coverage)}`}
                    />
                    <span className="text-caption text-ink-2">
                      {p.baseline.unpriced} unpriced
                      <br />
                      {p.baseline.assumed} assumed
                    </span>
                  </div>
                ) : null}
              </td>
              <td className="px-4 py-4 align-top">
                {p.baseline?.first_bottleneck ? (
                  <div className="flex items-start gap-2">
                    <BandSwatch
                      band={bottleneckBand(p.baseline.first_bottleneck.util)}
                      className="mt-1"
                    />
                    <div>
                      <span
                        className={`font-medium ${BAND_TEXT[bottleneckBand(p.baseline.first_bottleneck.util)]}`}
                      >
                        {p.baseline.first_bottleneck.label}
                      </span>
                      <p className="text-caption text-ink-2">
                        {p.baseline.first_bottleneck.detail}
                      </p>
                    </div>
                  </div>
                ) : p.baseline ? (
                  <span className="text-caption text-ink-3">None under the current load</span>
                ) : null}
              </td>
              <td className="px-5 py-4 align-top text-caption text-ink-2">
                {p.latest_scan ? (
                  <>
                    Scan {p.latest_scan.number}, {ago(p.latest_scan.created_at, now())}
                    <br />
                    <span className="text-ink-3">by {p.latest_scan.created_by}</span>
                  </>
                ) : (
                  <Link
                    href={`/${org}/p/${p.slug}`}
                    className="font-medium text-accent underline underline-offset-4"
                  >
                    Upload the first scan
                  </Link>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
