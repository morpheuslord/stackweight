"use client";

import { QueryState } from "@/components/ui/QueryState";
import { ScrollBox } from "@/components/ui/ScrollBox";
import { useInstanceOrgs } from "@/lib/api/hooks/admin";
import { shortDate } from "@/lib/format";

/** Every organisation on this instance, with how many members and projects it has. */
export function OrgsPanel() {
  const orgs = useInstanceOrgs();
  return (
    <div className="flex flex-col gap-3">
      {orgs.data ? (
        <p className="text-caption text-ink-3">
          {orgs.data.length} organisations, {orgs.data.reduce((sum, o) => sum + o.project_count, 0)}{" "}
          projects
        </p>
      ) : null}
      <QueryState
        query={orgs}
        what="organisations"
        empty={orgs.data && orgs.data.length === 0 ? "No organisations yet." : null}
      >
        <ScrollBox label="Organisations" className="rounded-panel border border-line bg-surface">
          <table className="w-full min-w-[640px] text-left">
            <caption className="sr-only">Organisations on this instance</caption>
            <thead>
              <tr className="border-b border-line text-micro text-ink-3">
                <th scope="col" className="px-4 py-2.5 font-medium">
                  Organisation
                </th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">
                  Members
                </th>
                <th scope="col" className="px-3 py-2.5 text-right font-medium">
                  Projects
                </th>
                <th scope="col" className="px-4 py-2.5 font-medium">
                  Created
                </th>
              </tr>
            </thead>
            <tbody>
              {(orgs.data ?? []).map((o) => (
                <tr key={o.id} className="border-t border-line first:border-t-0">
                  <td className="px-4 py-3">
                    <span className="block font-medium text-ink">{o.name}</span>
                    <span className="block text-caption text-ink-3">{o.slug}</span>
                  </td>
                  <td className="px-3 py-3 type-figure text-right text-body text-ink-2">
                    {o.member_count}
                  </td>
                  <td className="px-3 py-3 type-figure text-right text-body text-ink-2">
                    {o.project_count}
                  </td>
                  <td className="px-4 py-3 text-caption text-ink-3">{shortDate(o.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollBox>
      </QueryState>
    </div>
  );
}
