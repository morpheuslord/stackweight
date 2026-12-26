"use client";

import { ChevronRight } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Badge } from "@/components/ui/Badge";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { RangeRule } from "@/components/ui/RangeRule";
import { Ring } from "@/components/ui/Ring";
import type { Project } from "@/lib/api/types";
import { bandOf } from "@/lib/lenses/bands";
import { ago, costTotal, percent } from "@/lib/format";
import { now } from "@/lib/now";

/** The band of the top bottleneck; unbounded or unknown utilisation reads as high. */
export function bottleneckBand(util: number | null | undefined) {
  return util === null || util === undefined ? "high" : bandOf(util);
}

/** Projects with their latest estimate, range, coverage and first bottleneck. */
export function ProjectTable({ org, projects }: { org: string; projects: Project[] }) {
  const router = useRouter();
  return (
    <div className="relative overflow-x-auto">
      <table className="sw-table min-w-[1100px]">
        <caption className="sr-only">Projects in {org}</caption>
        <thead>
          <tr>
            <th scope="col">Project</th>
            <th scope="col">Latest scan</th>
            <th scope="col" className="num">
              Monthly
            </th>
            <th scope="col">Range, low to high</th>
            <th scope="col">Coverage</th>
            <th scope="col">First bottleneck at baseline</th>
            <th scope="col">
              <span className="sr-only">Open</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {projects.map((p) => {
            const href = `/${org}/p/${p.slug}`;
            const b = p.baseline;
            const total = b ? costTotal(b.monthly, b.unpriced) : null;
            const fb = b?.first_bottleneck;
            const band = fb ? bottleneckBand(fb.util) : null;
            return (
              <tr
                key={p.id}
                className="cursor-pointer"
                onClick={(e) => {
                  if ((e.target as HTMLElement).closest("a,button")) return;
                  router.push(href);
                }}
              >
                <td className="!h-[72px]">
                  <div className="flex items-center gap-2">
                    <Link
                      href={href}
                      className="text-[15px] font-semibold text-ink no-underline [font-stretch:92%] hover:underline"
                    >
                      {p.name}
                    </Link>
                    <span className="crumb-pill">{p.my_role}</span>
                  </div>
                  <p className="mono mt-0.5 whitespace-nowrap text-ink-3">{p.summary}</p>
                </td>
                {p.latest_scan || b ? (
                  <>
                    <td>
                      {p.latest_scan ? (
                        <>
                          <p className="font-medium">
                            Scan <span className="fig">#{p.latest_scan.number}</span>
                          </p>
                          <p className="text-caption whitespace-nowrap text-ink-3">
                            {p.latest_scan.source} {p.latest_scan.created_by} ·{" "}
                            {ago(p.latest_scan.created_at, now())}
                          </p>
                        </>
                      ) : b?.evaluated_at ? (
                        <p className="text-caption text-ink-3">
                          Evaluated {ago(b.evaluated_at, now())}
                        </p>
                      ) : null}
                    </td>
                    <td className="num">
                      {total ? (
                        <>
                          <span className="fig text-[20px] font-semibold">{total.text}</span>
                          {total.text !== "Unknown" ? (
                            <span className="text-caption text-ink-3"> /mo</span>
                          ) : null}
                          {total.note ? (
                            <span className="block text-micro font-medium whitespace-nowrap text-warn">
                              {total.note}
                            </span>
                          ) : null}
                        </>
                      ) : (
                        <span className="text-caption text-ink-3">No estimate yet</span>
                      )}
                    </td>
                    <td className="w-[190px]">
                      {b ? (
                        <RangeRule
                          low={b.range.low}
                          expected={b.monthly}
                          high={b.range.high}
                          className="w-[160px]"
                        />
                      ) : null}
                    </td>
                    <td>
                      {b ? (
                        <div className="flex items-center gap-2.5">
                          <Ring
                            value={b.coverage}
                            size={26}
                            showValue={false}
                            label={`Coverage ${percent(b.coverage)}`}
                          />
                          <div>
                            <p className="fig font-semibold">{percent(b.coverage)}</p>
                            <p className="text-caption whitespace-nowrap text-ink-3">
                              {b.unpriced} unpriced
                            </p>
                          </div>
                        </div>
                      ) : null}
                    </td>
                    <td>
                      {fb && band ? (
                        <div className="flex items-start gap-2.5">
                          <BandSwatch band={band} className="mt-1 size-3.5" />
                          <div>
                            <p>
                              <span className="font-medium">{fb.label}</span>{" "}
                              {fb.util !== null && fb.util !== undefined ? (
                                <span className={`fig font-semibold t-${band}`}>
                                  {percent(fb.util)}
                                </span>
                              ) : null}
                            </p>
                            <p className="text-caption whitespace-nowrap text-ink-3">{fb.detail}</p>
                          </div>
                        </div>
                      ) : b ? (
                        <span className="text-caption text-ink-3">None under the current load</span>
                      ) : null}
                    </td>
                  </>
                ) : (
                  <td colSpan={5}>
                    <div className="flex items-center gap-3.5">
                      <Badge dashed>No scans yet</Badge>
                      <span className="text-caption text-ink-3">
                        Upload an inventory zip or run the agent to see cost and load.
                      </span>
                      <Link href={`${href}#upload`} className="link text-caption font-medium">
                        Upload the first scan
                      </Link>
                    </div>
                  </td>
                )}
                <td className="w-10 text-ink-3">
                  <ChevronRight aria-hidden size={15} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
