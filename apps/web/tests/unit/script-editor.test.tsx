import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ComponentProps } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScriptEditor } from "@/components/definitions/ScriptEditor";
import type { MonacoScriptProps } from "@/components/definitions/MonacoScript";
import { contrastRatio, parseTokenBlocks } from "@/lib/contrast";
import { inlineStylesAllowed, reloadOnceForEditor } from "@/lib/definitions/inlineStyles";
import type * as InlineStyles from "@/lib/definitions/inlineStyles";
import type { LineDiagnostic } from "@/lib/definitions/lineDiagnostic";
import { toMarkers } from "@/lib/definitions/markers";
import { buildMonacoTheme, THEME_TOKENS } from "@/lib/definitions/monacoTheme";
import schema from "@/lib/definitions/schema.json";

vi.mock("@/lib/definitions/inlineStyles", () => ({
  inlineStylesAllowed: vi.fn(() => true),
  reloadOnceForEditor: vi.fn(() => true),
}));

const warning: LineDiagnostic = {
  path: "relations[6].to",
  severity: "warning",
  message: "aws_elasticache_cluster.sessions is not in the scan",
  line: 3,
};
const unplaced: LineDiagnostic = {
  path: "actions.ghost",
  severity: "error",
  message: "no such action",
  line: null,
};

function FakeMonaco({ value, onChange, describedBy }: MonacoScriptProps) {
  return (
    <textarea
      aria-label="Monaco stand-in"
      aria-describedby={describedBy}
      value={value}
      onChange={(e) => {
        onChange(e.target.value);
      }}
    />
  );
}

function renderEditor(props: Partial<ComponentProps<typeof ScriptEditor>> = {}) {
  const onChange = vi.fn();
  const utils = render(
    <ScriptEditor
      value={"version: 1\ndrivers: {}\nrelations: []\n"}
      onChange={onChange}
      diagnostics={[warning, unplaced]}
      {...props}
    />,
  );
  return { ...utils, onChange };
}

describe("script editor fallback", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(inlineStylesAllowed).mockReturnValue(true);
    vi.mocked(reloadOnceForEditor).mockReturnValue(true);
  });

  it("uses the plain text editor without a note where web workers are missing", () => {
    const load = vi.fn(() => Promise.resolve(FakeMonaco));
    renderEditor({ loadMonaco: load });
    expect(screen.getByLabelText("Definition script, YAML")).toBeInstanceOf(HTMLTextAreaElement);
    expect(load).not.toHaveBeenCalled();
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByRole("list", { name: "Problems" })).toHaveTextContent(
      "Warning on line 3: aws_elasticache_cluster.sessions is not in the scan",
    );
  });

  it("loads Monaco where it can run, and tells how to leave the editor", async () => {
    vi.stubGlobal("Worker", vi.fn());
    const { onChange } = renderEditor({ loadMonaco: () => Promise.resolve(FakeMonaco) });
    const editor = await screen.findByLabelText("Monaco stand-in");
    expect(screen.queryByLabelText("Definition script, YAML")).toBeNull();
    expect(editor).toHaveAccessibleDescription(
      "Press Escape, then Tab, to move focus out of the editor.",
    );
    await userEvent.type(editor, "x");
    expect(onChange).toHaveBeenLastCalledWith("version: 1\ndrivers: {}\nrelations: []\nx");
  });

  it("keeps the plain text editor and says so when Monaco fails to load", async () => {
    vi.stubGlobal("Worker", vi.fn());
    renderEditor({ loadMonaco: () => Promise.reject(new Error("chunk failed")) });
    expect(await screen.findByRole("status")).toHaveTextContent("The code editor did not load");
    expect(screen.getByLabelText("Definition script, YAML")).toBeInTheDocument();
  });

  it("falls back when Monaco throws while rendering", async () => {
    vi.stubGlobal("Worker", vi.fn());
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    function Broken(): never {
      throw new Error("no canvas");
    }
    renderEditor({ loadMonaco: () => Promise.resolve(Broken) });
    expect(await screen.findByRole("status")).toHaveTextContent("The code editor did not load");
    expect(screen.getByLabelText("Definition script, YAML")).toBeInTheDocument();
    vi.mocked(console.error).mockRestore();
  });

  it("reloads once when the page policy blocks Monaco's styles", async () => {
    vi.stubGlobal("Worker", vi.fn());
    vi.mocked(inlineStylesAllowed).mockReturnValue(false);
    const load = vi.fn(() => Promise.resolve(FakeMonaco));
    renderEditor({ loadMonaco: load });
    await waitFor(() => {
      expect(reloadOnceForEditor).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByRole("status")).toBeNull();
    expect(load).not.toHaveBeenCalled();
  });

  it("shows the plain text editor with a reload button when the reload already happened", async () => {
    vi.stubGlobal("Worker", vi.fn());
    vi.mocked(inlineStylesAllowed).mockReturnValue(false);
    vi.mocked(reloadOnceForEditor).mockReturnValue(false);
    renderEditor({ loadMonaco: () => Promise.resolve(FakeMonaco) });
    expect(await screen.findByRole("status")).toHaveTextContent("needs a fresh load of this page");
    expect(screen.getByRole("button", { name: "Reload page" })).toBeInTheDocument();
    expect(screen.getByLabelText("Definition script, YAML")).toBeInTheDocument();
  });
});

describe("inline style probe and reload guard", () => {
  it("reads whether a <style> element gets a style sheet and removes the probe", async () => {
    const real = await vi.importActual<typeof InlineStyles>("@/lib/definitions/inlineStyles");
    expect(real.inlineStylesAllowed()).toBe(true);
    expect(document.head.querySelector("style")).toBeNull();
  });

  it("reloads a path once per tab", async () => {
    const real = await vi.importActual<typeof InlineStyles>("@/lib/definitions/inlineStyles");
    const store = new Map<string, string>();
    const reload = vi.fn();
    const win = {
      sessionStorage: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => store.set(k, v),
      },
      location: { pathname: "/atlas-team/p/prj_7f3a/definitions", reload },
    } as unknown as Window;
    expect(real.reloadOnceForEditor(win)).toBe(true);
    expect(real.reloadOnceForEditor(win)).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);
  });
});

describe("markers from server diagnostics", () => {
  it("underline the whole line at the diagnostic's path and skip unplaced ones", () => {
    const markers = toMarkers([warning, unplaced], (line) => (line === 3 ? 14 : 0));
    expect(markers).toEqual([
      {
        severity: "warning",
        message: "aws_elasticache_cluster.sessions is not in the scan (relations[6].to)",
        source: "stackweight",
        startLineNumber: 3,
        startColumn: 1,
        endLineNumber: 3,
        endColumn: 15,
      },
    ]);
  });

  it("still mark an empty line", () => {
    const [marker] = toMarkers([{ ...warning, severity: "error" }], () => 0);
    expect(marker?.severity).toBe("error");
    expect(marker?.endColumn).toBe(2);
  });
});

describe("Monaco themes", () => {
  const css = readFileSync(join(__dirname, "../../styles/tokens.css"), "utf8");
  const { light, dark } = parseTokenBlocks(css);
  const pick = (t: Record<string, string>) =>
    Object.fromEntries(THEME_TOKENS.map((n) => [n, t[n] ?? ""])) as Parameters<
      typeof buildMonacoTheme
    >[0];

  it("take the code surface colours of each app theme", () => {
    for (const [app, tokens] of [
      ["light", light],
      ["dark", dark],
    ] as const) {
      const theme = buildMonacoTheme(pick(tokens), app);
      expect(theme.base).toBe(app === "light" ? "vs" : "vs-dark");
      expect(theme.colors["editor.background"]).toBe(tokens["code-bg"]);
      expect(theme.colors["editor.foreground"]).toBe(tokens["code-ink"]);
      expect(theme.colors.focusBorder).toBe(tokens.focus);
      expect(theme.rules).toContainEqual({
        token: "comment",
        foreground: tokens["code-muted"]?.slice(1),
        fontStyle: "italic",
      });
    }
  });

  it("leave out tokens that are not hex colours", () => {
    const theme = buildMonacoTheme({ ...pick(light), "code-bg": "", ink: "var(--x)" });
    expect(theme.colors["editor.background"]).toBeUndefined();
    expect(theme.colors["editor.selectionBackground"]).toBeUndefined();
    expect(theme.colors["editor.foreground"]).toBe(light["code-ink"]);
  });

  it("underline problems in each theme's band colours, at 3:1 on its code surface", () => {
    for (const [app, tokens] of [
      ["light", light],
      ["dark", dark],
    ] as const) {
      const theme = buildMonacoTheme(pick(tokens), app);
      expect(theme.colors["editorError.foreground"]).toBe(tokens["band-high"]);
      expect(theme.colors["editorWarning.foreground"]).toBe(tokens["band-mid"]);
      for (const colour of [tokens["band-high"], tokens["band-mid"]]) {
        expect(contrastRatio(colour ?? "", tokens["code-bg"] ?? "")).toBeGreaterThanOrEqual(3);
      }
    }
  });
});

describe("definitions schema", () => {
  it("is the generated DefinitionDoc schema with its sections", () => {
    expect(schema.$id).toMatch(/definitions\.schema\.json$/);
    expect(Object.keys(schema.properties).sort()).toEqual([
      "actions",
      "clients",
      "drivers",
      "goals",
      "load_profile",
      "relations",
      "runtime",
      "services",
      "time_profile",
      "usage",
      "version",
      "viewers",
    ]);
  });
});
