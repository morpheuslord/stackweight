/**
 * The mark: three slabs stacked like a structural section, the bottom one hatched because
 * it carries the weight.
 */
export function LogoMark({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden focusable="false">
      <defs>
        <pattern
          id="sw-hatch"
          width="3"
          height="3"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width="1.3" height="3" fill="currentColor" />
        </pattern>
      </defs>
      <rect x="6" y="3" width="12" height="4" rx="1" fill="currentColor" />
      <rect x="4" y="9" width="16" height="5" rx="1" fill="currentColor" opacity="0.72" />
      <rect
        x="2"
        y="16"
        width="20"
        height="6"
        rx="1"
        fill="url(#sw-hatch)"
        stroke="currentColor"
        strokeWidth="1.2"
      />
    </svg>
  );
}

export function Logo() {
  return (
    <span className="inline-flex items-center gap-2 text-ink">
      <LogoMark />
      <span className="type-heading text-lead tracking-[-0.02em]">Stackweight</span>
    </span>
  );
}
