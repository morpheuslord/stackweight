"use client";

import { useMemo, useState, useSyncExternalStore } from "react";
import type { PriceSearch } from "@/lib/api/prices-source";
import { Tabs, panelId, tabId } from "@/components/ui/Tabs";
import { isPriced } from "@/lib/providers";
import { useMe } from "@/lib/api/hooks/auth";
import { QueryState } from "@/components/ui/QueryState";
import { PageHead } from "@/components/ui/PageHead";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { AiPanel } from "./AiPanel";
import { InstanceAuditPanel } from "./InstanceAuditPanel";
import { MailPanel } from "./MailPanel";
import { OrgsPanel } from "./OrgsPanel";
import { PricesPanel } from "./PricesPanel";
import { ScannerPanel } from "./ScannerPanel";
import { UsersPanel } from "./UsersPanel";

type Section = "prices" | "users" | "orgs" | "scanner" | "mail" | "ai" | "audit";
const SECTIONS: Section[] = ["prices", "users", "orgs", "scanner", "mail", "ai", "audit"];

/**
 * Read `?tab=prices&provider=aws&sku=...&snapshot=...`, which a line item's "Price used" link
 * opens, into the section and the price search to start with.
 */
export function readAdminQuery(search: string): {
  section: Section | null;
  priceSearch: PriceSearch | null;
} {
  const q = new URLSearchParams(search);
  const tab = q.get("tab");
  const section = SECTIONS.includes(tab as Section) ? (tab as Section) : null;
  const provider = q.get("provider") ?? "";
  const sku = q.get("sku")?.slice(0, 255) ?? "";
  const snapshot = q.get("snapshot") ?? "";
  const priceSearch =
    isPriced(provider) && sku
      ? {
          provider,
          sku,
          ...(/^[0-9a-f-]{36}$/i.test(snapshot) ? { snapshot_id: snapshot } : {}),
        }
      : null;
  return { section: section ?? (priceSearch ? "prices" : null), priceSearch };
}

const noSubscription = () => () => undefined;

/** Instance administration, for superadmins only. The server checks every call too. */
export function AdminScreen() {
  const me = useMe();
  const search = useSyncExternalStore(
    noSubscription,
    () => window.location.search,
    () => "",
  );
  const query = useMemo(() => readAdminQuery(search), [search]);
  const [chosen, setSection] = useState<Section | null>(null);
  const section = chosen ?? query.section ?? "prices";
  const priceSearch = query.priceSearch;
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
              lede="Settings for this whole installation. Prices come from snapshots of each provider's official price list or published pricing pages, pulled live by this installation on a schedule; every estimate records the snapshot it used."
              className="mb-0"
            />
            <Tabs
              idBase="admin"
              label="Instance administration"
              items={[
                { id: "prices", label: "Prices" },
                { id: "users", label: "Users" },
                { id: "orgs", label: "Organisations" },
                { id: "scanner", label: "Scanner" },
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
              {section === "prices" ? (
                <PricesPanel
                  key={priceSearch ? JSON.stringify(priceSearch) : "none"}
                  initial={priceSearch}
                />
              ) : null}
              {section === "users" ? <UsersPanel /> : null}
              {section === "orgs" ? <OrgsPanel /> : null}
              {section === "scanner" ? <ScannerPanel /> : null}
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
