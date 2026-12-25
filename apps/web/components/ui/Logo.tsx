/**
 * The mark: an ink tile with three bars that shorten as they go down, like a stack read
 * from the top. It reverses with the theme (black tile on light, white tile on dark).
 */
export function LogoMark({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 22 22" aria-hidden focusable="false">
      <rect x="0.5" y="0.5" width="21" height="21" rx="6" fill="var(--ink)" />
      <rect x="5" y="5.5" width="12" height="2.4" rx="0.6" fill="var(--paper)" />
      <rect x="5" y="9.8" width="9" height="2.4" rx="0.6" fill="var(--paper)" opacity=".8" />
      <rect x="5" y="14.1" width="6" height="2.4" rx="0.6" fill="var(--paper)" opacity=".6" />
    </svg>
  );
}

export function Logo() {
  return (
    <span className="inline-flex items-center gap-[9px] text-ink">
      <LogoMark />
      <span className="max-sm:sr-only text-[15px] font-semibold tracking-[-0.01em] [font-stretch:88%]">
        Stackweight
      </span>
    </span>
  );
}
