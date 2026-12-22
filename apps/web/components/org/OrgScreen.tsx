"use client";

import { useRef } from "react";
import { Note } from "@/components/ui/Note";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { useOrg } from "@/lib/api/hooks/org";
import type { OrgDetail, Permission } from "@/lib/api/types";
import { useSettle } from "@/lib/motion";
import { AuditPanel } from "./AuditPanel";
import { GeneralPanel } from "./GeneralPanel";
import { InvitesPanel } from "./InvitesPanel";
import { MembersPanel } from "./MembersPanel";
import { TeamsPanel } from "./TeamsPanel";

export type OrgSection = "members" | "invitations" | "teams" | "audit" | "settings";

const SECTIONS: Record<
  OrgSection,
  { title: string; lede: string; needs: Permission; sheet: string }
> = {
  members: {
    title: "Members",
    lede: "Everyone in the organisation and their role. Owners and admins manage members; everyone can see who belongs.",
    needs: "org.read",
    sheet: "O2",
  },
  teams: {
    title: "Teams",
    lede: "Teams group people so a project can be shared with all of them in one grant: every member gets the role the team has.",
    needs: "org.read",
    sheet: "O3",
  },
  invitations: {
    title: "Invitations",
    lede: "Pending invitations. A link works once and expires after 7 days; resending gives a new link.",
    needs: "org.members.manage",
    sheet: "O4",
  },
  audit: {
    title: "Audit log",
    lede: "Who changed what in this organisation, newest first.",
    needs: "org.audit.read",
    sheet: "O5",
  },
  settings: {
    title: "Settings",
    lede: "The organisation's name, address and sign-in rules.",
    needs: "org.settings.update",
    sheet: "O6",
  },
};

/** The sections this caller may open, from the organisation's `my_permissions`. */
export function visibleSections(perms: readonly Permission[]): OrgSection[] {
  return (Object.keys(SECTIONS) as OrgSection[]).filter((s) => perms.includes(SECTIONS[s].needs));
}

function Body({ org, section }: { org: OrgDetail; section: OrgSection }) {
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
    case "invitations":
      return <InvitesPanel orgId={org.id} canInviteOwners={can("org.owners.manage")} />;
    case "teams":
      return <TeamsPanel orgId={org.id} canManage={can("org.teams.manage")} />;
    case "audit":
      return <AuditPanel orgId={org.id} />;
    case "settings":
      return <GeneralPanel org={org} />;
  }
}

/** One organisation page: members, teams, invitations, the audit log or settings. */
export function OrgScreen({ slug, section }: { slug: string; section: OrgSection }) {
  const org = useOrg(slug);
  const o = org.data;
  const meta = SECTIONS[section];
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [Boolean(o)]);
  return (
    <main id="main" ref={ref} className="page">
      <PageHead eyebrow={slug} title={meta.title} lede={meta.lede} />
      <QueryState query={org} what="the organisation">
        {o ? (
          o.my_permissions.includes(meta.needs) ? (
            <div data-settle>
              <Body org={o} section={section} />
            </div>
          ) : (
            <Note>
              Your role in {o.name} cannot open {meta.title.toLowerCase()}. Ask an owner or an
              admin.
            </Note>
          )
        ) : null}
      </QueryState>
      <SheetFoot sheet={meta.sheet} title={meta.title} extra={[{ k: "ref", v: slug }]}>
        <span className="eyebrow">stackweight</span>
      </SheetFoot>
    </main>
  );
}
