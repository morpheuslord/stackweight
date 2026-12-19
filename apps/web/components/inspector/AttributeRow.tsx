"use client";

import { Select } from "@/components/ui/Field";
import { useCatalogOptions } from "@/lib/api/hooks/scans";
import type { AttrValue, JSONValue } from "@/lib/api/types";
import { SourceBadge } from "./SourceBadge";

interface AttributeRowProps {
  type: string;
  name: string;
  value: AttrValue;
  override: JSONValue | undefined;
  editableClass: boolean;
  onChange: (value: JSONValue) => void;
}

const show = (v: JSONValue): string =>
  v === null ? "not set" : typeof v === "object" ? JSON.stringify(v) : String(v);

/** One attribute with its source badge. Class attributes get a picker from the catalog. */
export function AttributeRow({
  type,
  name,
  value,
  override,
  editableClass,
  onChange,
}: AttributeRowProps) {
  const options = useCatalogOptions(type, name, editableClass);
  const current = override ?? value.value;
  const source = override !== undefined ? "override" : value.source;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)_auto] items-center gap-2 py-1.5">
      <dt className="truncate font-mono text-caption text-ink-2">{name}</dt>
      <dd className="min-w-0">
        {editableClass && options.data?.length ? (
          <Select
            aria-label={name}
            value={show(current)}
            onChange={(e) => {
              onChange(e.target.value);
            }}
            className="h-7 font-mono text-caption"
          >
            {options.data.map((o) => (
              <option key={o} value={o}>
                {o}
              </option>
            ))}
          </Select>
        ) : (
          <span
            className={`block truncate font-mono text-caption ${value.value === null ? "text-ink-3 italic" : "text-ink"}`}
          >
            {show(current)}
          </span>
        )}
      </dd>
      <dd>
        <SourceBadge source={source} reason={value.reason} />
      </dd>
    </div>
  );
}
