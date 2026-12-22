/**
 * Monaco themes for the definitions script, built from the design tokens (styles/tokens.css).
 *
 * The code surface follows the app theme: near-white with black ink on light, near-black
 * with white ink on dark. Selection is ink at low alpha; problem underlines take the theme's
 * band colours (error red, warning amber), which keep 3:1 on its code surface. A unit test
 * checks these against tokens.css.
 */

export type AppTheme = "light" | "dark";

export const MONACO_THEME: Record<AppTheme, string> = {
  light: "stackweight-light",
  dark: "stackweight-dark",
};

/** The tokens a theme reads. Values are hex colours. */
export const THEME_TOKENS = [
  "code-bg",
  "code-ink",
  "code-muted",
  "code-key",
  "code-string",
  "ink",
  "focus",
  "band-high",
  "band-mid",
] as const;
export type ThemeTokens = Record<(typeof THEME_TOKENS)[number], string>;

export interface MonacoThemeData {
  base: "vs" | "vs-dark";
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
export function buildMonacoTheme(t: ThemeTokens, app: AppTheme = "dark"): MonacoThemeData {
  const theme = themeFrom(t, app);
  const valid = (v: string | undefined) => v !== undefined && HEX6.test(`#${bare(v).slice(0, 6)}`);
  return {
    ...theme,
    rules: theme.rules.filter((r) => r.foreground === undefined || valid(r.foreground)),
    colors: Object.fromEntries(Object.entries(theme.colors).filter(([, v]) => valid(v))),
  };
}

function themeFrom(t: ThemeTokens, app: AppTheme): MonacoThemeData {
  const error = t["band-high"];
  const warning = t["band-mid"];
  return {
    base: app === "light" ? "vs" : "vs-dark",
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
      // Black and white: every other token class Monaco's YAML grammar uses is ink or grey.
      ...["tag", "attribute.name", "variable", "constant", "type.yaml", "keyword.yaml"].map(
        (token) => ({ token, foreground: bare(t["code-key"]) }),
      ),
      ...["attribute.value", "string.yaml", "number.yaml", "number.float.yaml", "regexp"].map(
        (token) => ({ token, foreground: bare(t["code-string"]) }),
      ),
    ],
    colors: {
      "editor.background": t["code-bg"],
      "editor.foreground": t["code-ink"],
      "editorLineNumber.foreground": t["code-muted"],
      "editorLineNumber.activeForeground": t["code-ink"],
      "editorCursor.foreground": t["code-ink"],
      "editor.lineHighlightBackground": `${t["code-ink"]}0f`,
      "editor.selectionBackground": `${t.ink}26`,
      "editor.inactiveSelectionBackground": `${t.ink}14`,
      "editorGutter.background": t["code-bg"],
      "editorError.foreground": error,
      "editorWarning.foreground": warning,
      "editorOverviewRuler.errorForeground": error,
      "editorOverviewRuler.warningForeground": warning,
      focusBorder: t.focus,
      "editorWidget.background": t["code-bg"],
      "editorHoverWidget.background": t["code-bg"],
      "editorHoverWidget.border": t["code-muted"],
      "editorIndentGuide.background1": `${t.ink}14`,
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
