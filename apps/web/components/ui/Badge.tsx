import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/**
 * neutral: hairline grey. solid: ink. soft: a grey fill. Colour only for meaning:
 * low (ok, under 60%), mid (warning, partial), high (error, over 90%). dashed for unknowns.
 */
export type Tone = "neutral" | "solid" | "soft" | "accent" | "low" | "mid" | "high";

const TONE: Record<Tone, string> = {
  neutral: "",
  solid: "solid",
  soft: "soft",
  // Kept for older call sites: an emphasised neutral badge, never a colour.
  accent: "soft",
  low: "ok",
  mid: "warn",
  high: "err",
};

export function Badge({
  tone = "neutral",
  dashed = false,
  dot = false,
  children,
  className,
}: {
  tone?: Tone;
  dashed?: boolean;
  dot?: boolean;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span className={cn("badge", TONE[tone], dashed && "dashed", className)}>
      {dot ? <span aria-hidden className="dot" /> : null}
      {children}
    </span>
  );
}
