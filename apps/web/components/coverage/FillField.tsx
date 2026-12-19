import { Field, Input } from "@/components/ui/Field";
import type { UnknownItem } from "@/lib/api/types";

interface FillFieldProps {
  item: UnknownItem;
  value: string;
  onChange: (value: string) => void;
}

/** Parse a fill value typed by the user into the value the scenario stores. */
export function parseFill(
  kind: "number" | "text" | "count",
  raw: string,
): number | string | undefined {
  const text = raw.trim();
  if (text === "") return undefined;
  if (kind === "text") return text;
  const n = Number(text);
  if (!Number.isFinite(n)) return undefined;
  if (kind === "count") return Number.isInteger(n) && n >= 0 ? n : undefined;
  return n;
}

/** One input for a fillable unknown, with its unit and validation message. */
export function FillField({ item, value, onChange }: FillFieldProps) {
  if (!item.fill) return null;
  const { kind, label, unit } = item.fill;
  const invalid = value.trim() !== "" && parseFill(kind, value) === undefined;
  const error = invalid
    ? kind === "count"
      ? "Enter a whole number, 0 or more."
      : "Enter a number."
    : undefined;
  return (
    <Field label={unit ? `${label} (${unit})` : label} error={error}>
      {({ id, describedBy, invalid: bad }) => (
        <Input
          id={id}
          aria-describedby={describedBy}
          aria-invalid={bad}
          inputMode={kind === "text" ? "text" : "decimal"}
          value={value}
          onChange={(e) => {
            onChange(e.target.value);
          }}
          className="max-w-[16rem]"
        />
      )}
    </Field>
  );
}
