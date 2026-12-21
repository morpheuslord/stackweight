/**
 * Monaco themes for the definitions script, built from the design tokens (styles/tokens.css).
 *
 * DESIGN.md puts scripts on the dark code surface in both themes, so both Monaco themes are
 * dark: they differ by the code surface colour and the accent that each app theme uses.
 * Problem underlines use the dark theme's band colours, which keep 3:1 on the code surface;
 * a unit test checks these against tokens.css.
 */

export type AppTheme = "light" | "dark";

export const MONACO_THEME: Record<AppTheme, string> = {
  light: "stackweight-light",
  dark: "stackweight-dark",
};

/** Dark theme --band-high and --band-mid, for underlines on the code surface. */
export const CODE_PROBLEM_COLOURS = { error: "#ff7b8c", warning: "#f2b648" } as const;

/** The tokens a theme reads. Values are hex colours. */
export const THEME_TOKENS = [
  "code-bg",
  "code-ink",
  "code-muted",
  "code-key",
  "code-string",
  "accent",
  "focus",
] as const;
export type ThemeTokens = Record<(typeof THEME_TOKENS)[number], string>;

export interface MonacoThemeData {
  base: "vs-dark";
  inherit: boolean;
  rules: { token: string; foreground?: string; fontStyle?: string }[];
  colors: Record<string, string>;
}

const bare = (hex: string) => hex.replace(/^#/, "");
const HEX6 = /^#[0-9a-f]{6}$/i;

/**
 * A Monaco theme from token values. Alpha suffixes are two hex digits, as Monaco expects.
 * A token that is not a six-digit hex colour is left out, so Monaco keeps its own dark value
 * for it instead of failing on a colour it cannot parse.
 */
export function buildMonacoTheme(t: ThemeTokens): MonacoThemeData {
  const theme = themeFrom(t);
  const valid = (v: string | undefined) => v !== undefined && HEX6.test(`#${bare(v).slice(0, 6)}`);
  return {
    ...theme,
    rules: theme.rules.filter((r) => r.foreground === undefined || valid(r.foreground)),
    colors: Object.fromEntries(Object.entries(theme.colors).filter(([, v]) => valid(v))),
  };
}

function themeFrom(t: ThemeTokens): MonacoThemeData {
  return {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "", foreground: bare(t["code-ink"]) },
      { token: "comment", foreground: bare(t["code-muted"]), fontStyle: "italic" },
      { token: "type", foreground: bare(t["code-key"]) },
      { token: "key", foreground: bare(t["code-key"]) },
      { token: "string", foreground: bare(t["code-string"]) },
      { token: "number", foreground: bare(t["code-string"]) },
      { token: "keyword", foreground: bare(t["code-key"]) },
      { token: "operators", foreground: bare(t["code-muted"]) },
      { token: "delimiter", foreground: bare(t["code-muted"]) },
    ],
    colors: {
      "editor.background": t["code-bg"],
      "editor.foreground": t["code-ink"],
      "editorLineNumber.foreground": t["code-muted"],
      "editorLineNumber.activeForeground": t["code-ink"],
      "editorCursor.foreground": t["code-ink"],
      "editor.lineHighlightBackground": `${t["code-ink"]}0f`,
      "editor.selectionBackground": `${t.accent}66`,
      "editor.inactiveSelectionBackground": `${t.accent}33`,
      "editorGutter.background": t["code-bg"],
      "editorError.foreground": CODE_PROBLEM_COLOURS.error,
      "editorWarning.foreground": CODE_PROBLEM_COLOURS.warning,
      "editorOverviewRuler.errorForeground": CODE_PROBLEM_COLOURS.error,
      "editorOverviewRuler.warningForeground": CODE_PROBLEM_COLOURS.warning,
      focusBorder: t.focus,
      "editorWidget.background": t["code-bg"],
      "editorHoverWidget.background": t["code-bg"],
      "editorHoverWidget.border": t["code-muted"],
      "editorSuggestWidget.background": t["code-bg"],
      "editorSuggestWidget.border": t["code-muted"],
    },
  };
}

/** Reads the tokens in effect from the page's CSS custom properties. */
export function readThemeTokens(root: Element = document.documentElement): ThemeTokens {
  const style = getComputedStyle(root);
  const out = {} as ThemeTokens;
  for (const name of THEME_TOKENS) out[name] = style.getPropertyValue(`--${name}`).trim();
  return out;
}
