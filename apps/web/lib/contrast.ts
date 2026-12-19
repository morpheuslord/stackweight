/** WCAG relative luminance and contrast helpers, used by tests and chart theming. */

function channel(c: number): number {
  const s = c / 255;
  return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
}

/** Parses #rgb or #rrggbb into [r, g, b]. Throws on anything else. */
export function parseHex(hex: string): [number, number, number] {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(hex.trim());
  if (!m?.[1]) throw new Error(`Not a hex colour: ${hex}`);
  const h = m[1].length === 3 ? m[1].replace(/./g, "$&$&") : m[1];
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)) as [number, number, number];
}

export function luminance(hex: string): number {
  const [r, g, b] = parseHex(hex);
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

/** WCAG contrast ratio between two hex colours, from 1 to 21. */
export function contrastRatio(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  const [hi, lo] = la > lb ? [la, lb] : [lb, la];
  return (hi + 0.05) / (lo + 0.05);
}

/**
 * Reads the hex custom properties of tokens.css: the first :root block is the light
 * theme and the :root[data-theme="dark"] block is the dark theme.
 */
export function parseTokenBlocks(css: string): {
  light: Record<string, string>;
  dark: Record<string, string>;
} {
  const read = (block: string): Record<string, string> => {
    const out: Record<string, string> = {};
    for (const m of block.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-f]{3,6})\s*;/gi)) {
      if (m[1] && m[2]) out[m[1]] = m[2];
    }
    return out;
  };
  const lightMatch = /:root\s*\{([\s\S]*?)\n\}/.exec(css);
  const darkMatch = /:root\[data-theme="dark"\]\s*\{([\s\S]*?)\n\}/.exec(css);
  const light = read(lightMatch?.[1] ?? "");
  // Dark inherits every token it does not redefine.
  return { light, dark: { ...light, ...read(darkMatch?.[1] ?? "") } };
}
