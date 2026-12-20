import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { contrastRatio, parseTokenBlocks } from "@/lib/contrast";

const css = readFileSync(join(__dirname, "../../styles/tokens.css"), "utf8");
const themes = parseTokenBlocks(css);

const TEXT_PAIRS: [string, string][] = [
  ["ink", "surface"],
  ["ink", "paper"],
  ["ink-2", "surface"],
  ["ink-2", "surface-2"],
  ["ink-3", "surface"],
  ["ink-3", "surface-2"],
  ["ink-3", "paper"],
  ["ink-3", "surface-3"],
  ["accent", "surface"],
  ["accent", "accent-weak"],
  ["on-accent", "accent"],
  ["band-low", "surface"],
  ["band-mid", "surface"],
  ["band-high", "surface"],
  ["band-low", "band-low-weak"],
  ["band-mid", "band-mid-weak"],
  ["band-high", "band-high-weak"],
  ["band-high", "canvas"],
  ["ink", "surface-2"],
  ["band-low", "surface-2"],
  ["band-mid", "surface-2"],
  ["ink-2", "band-high-weak"],
  ["src-code", "surface-2"],
  ["src-variable", "surface-2"],
  ["src-default", "surface-2"],
  ["src-assumed", "surface-2"],
  ["src-hidden", "surface-2"],
  ["src-usage", "surface-2"],
  ["src-override", "surface-2"],
  ["src-unknown", "surface-2"],
  ["code-ink", "code-bg"],
  ["code-muted", "code-bg"],
  ["code-key", "code-bg"],
  ["code-string", "code-bg"],
];

const UI_PAIRS: [string, string][] = [
  ["line-strong", "surface"],
  ["line-strong", "surface-2"],
  ["focus", "surface"],
  ["focus", "paper"],
  ["focus", "canvas"],
  ["band-low", "canvas"],
  ["band-mid", "canvas"],
  ["series-1", "surface"],
  ["series-2", "surface"],
  ["series-3", "surface"],
  ["series-4", "surface"],
  ["series-5", "surface"],
  ["series-6", "surface"],
  // Benchmark method marks also sit on hovered and expanded rows.
  ["series-2", "surface-2"],
  ["series-3", "surface-2"],
  ["series-4", "surface-2"],
  ["series-6", "surface-2"],
];

describe("token contrast (WCAG 2.2 AA)", () => {
  it("parses a light and a dark theme", () => {
    expect(Object.keys(themes.light).length).toBeGreaterThan(30);
    expect(themes.dark.ink).toBeDefined();
  });

  for (const theme of ["light", "dark"] as const) {
    it.each(TEXT_PAIRS)(`${theme}: text %s on %s is at least 4.5:1`, (fg, bg) => {
      const t = themes[theme];
      expect(contrastRatio(t[fg] ?? "", t[bg] ?? "")).toBeGreaterThanOrEqual(4.5);
    });
    it.each(UI_PAIRS)(`${theme}: %s on %s is at least 3:1`, (fg, bg) => {
      const t = themes[theme];
      expect(contrastRatio(t[fg] ?? "", t[bg] ?? "")).toBeGreaterThanOrEqual(3);
    });
  }
});

describe("contrastRatio", () => {
  it("is 21 for black on white and symmetric", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(contrastRatio("#ffffff", "#000000")).toBeCloseTo(21, 5);
  });
  it("rejects values it cannot parse", () => {
    expect(() => contrastRatio("red", "#fff")).toThrow();
  });
});
