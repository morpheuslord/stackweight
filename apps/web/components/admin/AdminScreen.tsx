"use client";

import { useState } from "react";
import { Tabs, panelId, tabId } from "@/components/ui/Tabs";
import { useMe } from "@/lib/api/hooks/auth";
import { QueryState } from "@/components/ui/QueryState";
import { OrgsPanel } from "./OrgsPanel";
import { PricingPanel } from "./PricingPanel";
import { UsersPanel } from "./UsersPanel";

type Section = "pricing" | "users" | "orgs";

/** Instance administration, for superadmins only. The server checks every call too. */
export function AdminScreen() {
  const me = useMe();
  const [section, setSection] = useState<Section>("pricing");
  return (
    <main id="main" className="mx-auto w-full max-w-[1180px] px-6 py-8">
      <QueryState query={me} what="your account">
        {me.data && !me.data.is_superadmin ? (
          <div className="max-w-xl rounded-panel border border-line bg-surface p-6">
            <h1 className="type-heading text-h1">Instance administration</h1>
            <p className="mt-2 text-ink-2">
              Only a superadmin can manage prices, users and organisations for this instance. Ask
              the person who installed Stackweight.
            </p>
          </div>
        ) : null}
        {me.data?.is_superadmin ? (
          <div className="flex flex-col gap-6">
            <div className="flex flex-col gap-2">
              <h1 className="type-heading text-display leading-none">Instance administration</h1>
              <p className="max-w-[72ch] text-ink-2">
                Settings for this whole installation. Prices come from snapshots of each
                provider&apos;s public price list; every estimate records the snapshot it used.
              </p>
            </div>
            <Tabs
              idBase="admin"
              label="Instance administration"
              items={[
                { id: "pricing", label: "Pricing" },
                { id: "users", label: "Users" },
                { id: "orgs", label: "Organisations" },
              ]}
              value={section}
              onChange={setSection}
              className="border-b border-line pb-2"
            />
            <div
              role="tabpanel"
              id={panelId("admin", section)}
              aria-labelledby={tabId("admin", section)}
            >
              {section === "pricing" ? <PricingPanel /> : null}
              {section === "users" ? <UsersPanel /> : null}
              {section === "orgs" ? <OrgsPanel /> : null}
            </div>
          </div>
        ) : null}
      </QueryState>
    </main>
  );
}
