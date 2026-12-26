import { Field, Select } from "@/components/ui/Field";
import type { FoundEnvironment } from "@/lib/api/types";
import { namesOf } from "@/lib/environments";

/** Which environment to read a zip for, once the zip is known to have several. */
export function EnvironmentSelect({
  found,
  value,
  disabled = false,
  onChange,
}: {
  found: FoundEnvironment[];
  value: string;
  disabled?: boolean;
  onChange: (name: string) => void;
}) {
  const picked = found.find((e) => e.name === value);
  return (
    <Field
      label="Environment"
      hint={
        picked
          ? `Reads ${namesOf(picked.files)} too.`
          : `${namesOf(found.flatMap((e) => e.files))} will not be used.`
      }
    >
      {({ id, describedBy }) => (
        <Select
          id={id}
          aria-describedby={describedBy}
          value={value}
          disabled={disabled}
          onChange={(e) => {
            onChange(e.target.value);
          }}
        >
          <option value="">None: the code as it is</option>
          {found.map((e) => (
            <option key={e.name}>{e.name}</option>
          ))}
        </Select>
      )}
    </Field>
  );
}
