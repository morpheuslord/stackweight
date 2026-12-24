"use client";

import { Panel } from "@/components/ui/Panel";
import { PRICE_FIELDS, type PriceField, type ServiceDef } from "@/lib/definitions/request";

const PRICE_LABEL: Record<PriceField, string> = {
  per_month: "$ a month",
  per_call: "$ per call",
  per_gb_out: "$ per GB out",
};

interface ServiceFormProps {
  services: ServiceDef[];
  onPrice: (name: string, field: PriceField, value: string) => void;
}

/** Services outside the stack and what they cost. One without a price stays unknown. */
export function ServiceForm({ services, onPrice }: ServiceFormProps) {
  if (!services.length) return null;
  return (
    <Panel ruled title="Outside services">
      <ul className="flex flex-col gap-2">
        {services.map((s) => (
          <li key={s.name} className="rounded-control border border-line px-3 py-2.5">
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-caption font-medium text-ink">{s.label}</span>
              {s.priced ? null : <span className="text-micro text-warn">price unknown</span>}
            </div>
            <span className="block font-mono text-micro break-all text-ink-3">{s.what}</span>
            <div className="mt-2 grid grid-cols-3 gap-2">
              {PRICE_FIELDS.map((f) => (
                <label key={f} className="text-micro text-ink-3">
                  {PRICE_LABEL[f]}
                  <input
                    aria-label={`${s.label}: ${PRICE_LABEL[f]}`}
                    inputMode="decimal"
                    value={s.price[f]}
                    onChange={(e) => {
                      onPrice(s.name, f, e.target.value);
                    }}
                    className="mt-1 h-8 w-full min-w-0 rounded-control border border-line-strong bg-surface px-2 font-mono text-[12px] text-ink"
                  />
                </label>
              ))}
            </div>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
