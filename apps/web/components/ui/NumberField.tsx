"use client";

import { useState, type InputHTMLAttributes } from "react";
import { cn } from "@/lib/cn";

interface NumberFieldProps extends Omit<
  InputHTMLAttributes<HTMLInputElement>,
  "value" | "onChange" | "min" | "max"
> {
  value: number;
  min?: number;
  max?: number;
  onCommit: (value: number) => void;
}

/**
 * A number input that lets people clear and retype it. The text is local; a value is
 * committed only when it parses and sits within min and max.
 */
export function NumberField({
  value,
  min = 0,
  max = Number.POSITIVE_INFINITY,
  onCommit,
  className,
  ...rest
}: NumberFieldProps) {
  const [text, setText] = useState(String(value));
  const [seen, setSeen] = useState(value);
  if (value !== seen) {
    // The value changed from outside (slider, reset): show it.
    setSeen(value);
    setText(String(value));
  }
  const n = Number(text);
  const invalid = text.trim() === "" || !Number.isFinite(n) || n < min || n > max;
  return (
    <input
      {...rest}
      type="text"
      inputMode="decimal"
      value={text}
      aria-invalid={invalid || undefined}
      onChange={(e) => {
        const t = e.target.value;
        setText(t);
        const v = Number(t);
        if (t.trim() !== "" && Number.isFinite(v) && v >= min && v <= max) {
          setSeen(v);
          onCommit(v);
        }
      }}
      onBlur={() => {
        if (invalid) setText(String(value));
      }}
      className={cn(
        "type-figure h-9 w-full rounded-control border border-line-strong bg-surface px-2.5 text-h3 text-ink aria-[invalid=true]:border-band-high",
        className,
      )}
    />
  );
}
