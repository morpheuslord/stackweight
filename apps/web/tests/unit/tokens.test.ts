import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { contrastRatio, parseTokenBlocks } from "@/lib/contrast";

const css = readFileSync(join(__dirname, "../../styles/tokens.css"), "utf8");
const themes = parseTokenBlocks(css);

const TEXT_PAIRS: [string, string][] = [
  ["ink", "surface"],
  ["ink", "paper"],
  ["ink", "surface-2"],
  ["ink", "surface-3"],
  ["ink", "canvas"],
  ["ink-2", "surface"],
  ["ink-2", "surface-2"],
  ["ink-2", "surface-3"],
  ["ink-3", "surface"],
  ["ink-3", "surface-2"],
  ["ink-3", "paper"],
  ["ink-3", "surface-3"],
  ["ink-3", "canvas"],
  // Primary buttons, the selected segment and solid badges: ink on paper, reversed.
  ["on-primary", "primary"],
  ["on-primary", "primary-hover"],
  ["paper", "ink"],
  ["band-low", "surface"],
  ["band-mid", "surface"],
  ["band-high", "surface"],
  ["band-low", "surface-2"],
  ["band-mid", "surface-2"],
  ["band-high", "surface-2"],
  ["band-low", "band-low-weak"],
  ["band-mid", "band-mid-weak"],
  ["band-high", "band-high-weak"],
  ["band-high", "canvas"],
  ["ink", "band-low-weak"],
  ["ink", "band-mid-weak"],
  ["ink", "band-high-weak"],
  ["ink-2", "band-high-weak"],
  ["up", "surface"],
  ["down", "surface"],
  ["warn", "surface"],
  ["warn", "warn-weak"],
  ["error", "surface"],
  ["error", "error-weak"],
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
  ["line-strong", "paper"],
  ["line-strong", "canvas"],
  ["focus", "surface"],
  ["focus", "paper"],
  ["focus", "canvas"],
  ["primary", "surface"],
  ["primary", "paper"],
  ["band-low", "canvas"],
  ["band-mid", "canvas"],
  ["band-low", "surface-3"],
  ["band-mid", "surface-3"],
  ["band-high", "surface-3"],
  ["series-1", "surface"],
  ["series-2", "surface"],
  ["series-3", "surface"],
  ["series-4", "surface"],
  ["series-5", "surface"],
  ["series-6", "surface"],
  ["series-2", "surface-2"],
  ["series-3", "surface-2"],
  ["series-4", "surface-2"],
  ["series-6", "surface-2"],
];

/** No accent colour: interactive tokens are pure greys in both themes. */
const GREY_TOKENS = ["primary", "focus", "ink", "ink-2", "ink-3", "line-strong", "on-primary"];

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

describe("black and white", () => {
  for (const theme of ["light", "dark"] as const) {
    it.each(GREY_TOKENS)(`${theme}: %s is a neutral grey`, (name) => {
      const hex = themes[theme][name] ?? "";
      expect(hex).toMatch(/^#[0-9a-f]{6}$/i);
      const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
      expect(
        Math.max(r ?? 0, g ?? 0, b ?? 0) - Math.min(r ?? 0, g ?? 0, b ?? 0),
      ).toBeLessThanOrEqual(4);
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
