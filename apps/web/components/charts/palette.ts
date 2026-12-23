import type { ChartPalette } from "@/lib/charts/adapters";

const read = (style: CSSStyleDeclaration, name: string): string =>
  style.getPropertyValue(name).trim() || "#888888";

/** ECharts cannot read CSS variables, so the palette is resolved from the tokens in effect. */
export function readPalette(): ChartPalette {
  const s = getComputedStyle(document.documentElement);
  return {
    ink: read(s, "--ink"),
    ink2: read(s, "--ink-2"),
    ink3: read(s, "--ink-3"),
    line: read(s, "--line"),
    surface: read(s, "--surface"),
    bands: { low: read(s, "--band-low"), mid: read(s, "--band-mid"), high: read(s, "--band-high") },
    hatch: read(s, "--hatch"),
    series: [1, 2, 3, 4, 5, 6].map((i) => read(s, `--series-${String(i)}`)),
    font: read(s, "--font-sans"),
  };
}
