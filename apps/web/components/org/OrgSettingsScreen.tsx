"use client";

import { useState } from "react";
import { QueryState } from "@/components/ui/QueryState";
import { Tabs, panelId, tabId } from "@/components/ui/Tabs";
import { useOrg } from "@/lib/api/hooks/org";
import type { OrgDetail, Permission } from "@/lib/api/types";
import { AuditPanel } from "./AuditPanel";
import { GeneralPanel } from "./GeneralPanel";
import { InvitesPanel } from "./InvitesPanel";
import { MembersPanel } from "./MembersPanel";
import { TeamsPanel } from "./TeamsPanel";

type Section = "members" | "invites" | "teams" | "audit" | "general";

const SECTIONS: { id: Section; label: string; needs: Permission }[] = [
  { id: "members", label: "Members", needs: "org.read" },
  { id: "invites", label: "Invitations", needs: "org.members.manage" },
  { id: "teams", label: "Teams", needs: "org.read" },
  { id: "audit", label: "Audit log", needs: "org.audit.read" },
  { id: "general", label: "General", needs: "org.settings.update" },
];

/** The sections this caller may open, from the organisation's `my_permissions`. */
export function visibleSections(perms: readonly Permission[]): Section[] {
  return SECTIONS.filter((s) => perms.includes(s.needs)).map((s) => s.id);
}

function Body({ org, section }: { org: OrgDetail; section: Section }) {
  const can = (p: Permission) => org.my_permissions.includes(p);
  switch (section) {
    case "members":
      return (
        <MembersPanel
          orgId={org.id}
          canManage={can("org.members.manage")}
          canManageOwners={can("org.owners.manage")}
        />
      );
    case "invites":
      return <InvitesPanel orgId={org.id} canInviteOwners={can("org.owners.manage")} />;
    case "teams":
      return <TeamsPanel orgId={org.id} canManage={can("org.teams.manage")} />;
    case "audit":
      return <AuditPanel orgId={org.id} />;
    case "general":
      return <GeneralPanel org={org} />;
  }
}

/** Members, invitations, teams, the audit log and organisation settings. */
export function OrgSettingsScreen({ slug }: { slug: string }) {
  const org = useOrg(slug);
  const [chosen, setChosen] = useState<Section>("members");
  const o = org.data;
  const sections = o ? visibleSections(o.my_permissions) : [];
  const section = sections.includes(chosen) ? chosen : (sections[0] ?? "members");
  return (
    <main id="main" className="mx-auto w-full max-w-[1180px] px-6 py-8">
      <QueryState query={org} what="the organisation">
        {o ? (
          <div className="flex flex-col gap-6">
            <div className="flex flex-col gap-2">
              <h1 className="type-heading text-display leading-none">{o.name}</h1>
              <p className="text-ink-2">
                Organisation settings. Owners and admins manage members, invitations and teams;
                everyone can see who belongs.
              </p>
            </div>
            <Tabs
              idBase="org-settings"
              label="Organisation settings"
              items={SECTIONS.filter((s) => sections.includes(s.id))}
              value={section}
              onChange={setChosen}
              className="border-b border-line pb-2"
            />
            <div
              role="tabpanel"
              id={panelId("org-settings", section)}
              aria-labelledby={tabId("org-settings", section)}
            >
              <Body org={o} section={section} />
            </div>
          </div>
        ) : null}
      </QueryState>
    </main>
  );
}
