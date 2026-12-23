"use client";

import { useState } from "react";
import { Tabs, panelId, tabId } from "@/components/ui/Tabs";
import { useMe } from "@/lib/api/hooks/auth";
import { QueryState } from "@/components/ui/QueryState";
import { PageHead } from "@/components/ui/PageHead";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { AiPanel } from "./AiPanel";
import { InstanceAuditPanel } from "./InstanceAuditPanel";
import { MailPanel } from "./MailPanel";
import { OrgsPanel } from "./OrgsPanel";
import { PricingPanel } from "./PricingPanel";
import { UsersPanel } from "./UsersPanel";

type Section = "pricing" | "users" | "orgs" | "mail" | "ai" | "audit";

/** Instance administration, for superadmins only. The server checks every call too. */
export function AdminScreen() {
  const me = useMe();
  const [section, setSection] = useState<Section>("pricing");
  return (
    <main id="main" className="page max-w-[1180px]">
      <QueryState query={me} what="your account">
        {me.data && !me.data.is_superadmin ? (
          <div className="sheet max-w-xl p-6">
            <h1 className="page-title">Instance administration</h1>
            <p className="mt-2 text-ink-2">
              Only a superadmin can manage prices, users and organisations for this instance. Ask
              the person who installed Stackweight.
            </p>
          </div>
        ) : null}
        {me.data?.is_superadmin ? (
          <div className="flex flex-col gap-6">
            <PageHead
              eyebrow="instance"
              title="Instance administration"
              lede="Settings for this whole installation. Prices come from snapshots of each provider's public price list; every estimate records the snapshot it used."
              className="mb-0"
            />
            <Tabs
              idBase="admin"
              label="Instance administration"
              items={[
                { id: "pricing", label: "Pricing" },
                { id: "users", label: "Users" },
                { id: "orgs", label: "Organisations" },
                { id: "mail", label: "Mail" },
                { id: "ai", label: "AI" },
                { id: "audit", label: "Audit log" },
              ]}
              value={section}
              onChange={setSection}
              variant="underline"
            />
            <div
              role="tabpanel"
              id={panelId("admin", section)}
              aria-labelledby={tabId("admin", section)}
            >
              {section === "pricing" ? <PricingPanel /> : null}
              {section === "users" ? <UsersPanel /> : null}
              {section === "orgs" ? <OrgsPanel /> : null}
              {section === "mail" ? <MailPanel /> : null}
              {section === "ai" ? <AiPanel /> : null}
              {section === "audit" ? <InstanceAuditPanel /> : null}
            </div>
          </div>
        ) : null}
      </QueryState>
      <SheetFoot sheet="A1" title="Administration" extra={[{ k: "ref", v: "instance" }]} />
    </main>
  );
}
