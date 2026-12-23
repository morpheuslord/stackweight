"use client";

import { Select } from "@/components/ui/Field";
import { useCatalogOptions } from "@/lib/api/hooks/scans";
import type { AttrValue, JSONValue } from "@/lib/api/types";
import { attributeName, valueText } from "@/lib/summary/names";
import { SourceBadge } from "./SourceBadge";

interface AttributeRowProps {
  type: string;
  name: string;
  value: AttrValue;
  override: JSONValue | undefined;
  editableClass: boolean;
  onChange: (value: JSONValue) => void;
}

/** The value the picker compares against: the raw string. */
const show = (v: JSONValue): string =>
  v === null ? "not set" : typeof v === "object" ? JSON.stringify(v) : String(v);

/**
 * One attribute in words ("Multi az: Yes") with its source badge; the code's own name is its
 * hover text. Class attributes get a picker from the catalog.
 */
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
      <dt className="text-caption break-words text-ink-2" title={name}>
        {attributeName(name)}
      </dt>
      <dd className="min-w-0">
        {editableClass && options.data?.length ? (
          <Select
            aria-label={attributeName(name)}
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
            className={`block truncate text-caption ${current === null ? "text-ink-3 italic" : "text-ink"}`}
            title={show(current)}
          >
            {valueText(current)}
          </span>
        )}
      </dd>
      <dd>
        <SourceBadge source={source} reason={value.reason} />
      </dd>
    </div>
  );
}
