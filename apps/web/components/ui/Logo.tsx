import { useId } from "react";

/**
 * The mark: a load arrow on three slabs stacked like a structural section. The top slab and
 * the arrow take the accent colour; the base is hatched because it carries the weight.
 * Matches docs/assets/logo.svg in the repository.
 */
export function LogoMark({ size = 22 }: { size?: number }) {
  const hatch = `sw-hatch-${useId().replace(/:/g, "")}`;
  return (
    <svg width={size} height={size} viewBox="0 0 96 96" aria-hidden focusable="false">
      <defs>
        <pattern
          id={hatch}
          width="7"
          height="7"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width="3" height="7" fill="currentColor" />
        </pattern>
      </defs>
      <path d="M48 2 L57 14 H51.5 V20 H44.5 V14 H39 Z" fill="var(--accent)" />
      <rect x="24" y="24" width="48" height="14" rx="4" fill="var(--accent)" />
      <rect x="16" y="43" width="64" height="16" rx="4" fill="currentColor" opacity="0.78" />
      <rect x="8" y="64" width="80" height="24" rx="4" fill={`url(#${hatch})`} />
      <rect
        x="9.25"
        y="65.25"
        width="77.5"
        height="21.5"
        rx="3.25"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.5"
      />
    </svg>
  );
}

export function Logo() {
  return (
    <span className="inline-flex items-center gap-2 text-ink">
      <LogoMark />
      <span className="type-heading text-lead tracking-[-0.02em]">
        Stack<span className="text-accent">weight</span>
      </span>
    </span>
  );
}
