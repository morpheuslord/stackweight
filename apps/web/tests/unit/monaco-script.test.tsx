import { render, screen } from "@testing-library/react";
import { useEffect } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LineDiagnostic } from "@/lib/definitions/lineDiagnostic";

// Monaco itself cannot run in jsdom (no workers, no layout), so the React wrapper is replaced
// by a stand-in that calls beforeMount and onMount with fake Monaco and editor objects.
const fake = vi.hoisted(() => {
  const commands: { keybinding: number; handler: () => void; context?: string }[] = [];
  const keyListeners: ((e: { keyCode: number }) => void)[] = [];
  const blurListeners: (() => void)[] = [];
  const textarea = document.createElement("textarea");
  const node = document.createElement("div");
  node.append(textarea);
  const model = {
    getLineCount: () => 4,
    getLineLength: (line: number) => [10, 11, 37, 0][line - 1] ?? 0,
  };
  const editor = {
    getModel: () => model,
    getDomNode: () => node,
    updateOptions: vi.fn(),
    addCommand: vi.fn((keybinding: number, handler: () => void, context?: string) => {
      commands.push({ keybinding, handler, context });
      return "cmd";
    }),
    onKeyDown: vi.fn((fn: (e: { keyCode: number }) => void) => {
      keyListeners.push(fn);
    }),
    onDidBlurEditorText: vi.fn((fn: () => void) => {
      blurListeners.push(fn);
    }),
  };
  const monaco = {
    KeyCode: { Escape: 9, Tab: 2, Shift: 4, KeyA: 31 },
    MarkerSeverity: { Error: 8, Warning: 4 },
    editor: { defineTheme: vi.fn(), setTheme: vi.fn(), setModelMarkers: vi.fn() },
  };
  const lastProps: { current: Record<string, unknown> } = { current: {} };
  return { commands, keyListeners, blurListeners, textarea, editor, monaco, model, lastProps };
});

vi.mock("@/lib/definitions/monacoSetup", () => ({
  SCRIPT_MODEL_PATH: "file:///stackweight/definitions.yaml",
}));

vi.mock("@monaco-editor/react", () => ({
  default: function Editor(props: {
    value: string;
    onChange: (v: string | undefined) => void;
    beforeMount: (m: unknown) => void;
    onMount: (e: unknown, m: unknown) => void;
  }) {
    fake.lastProps.current = props;
    useEffect(() => {
      props.beforeMount(fake.monaco);
      props.onMount(fake.editor, fake.monaco);
      // Mount once, as Monaco does.
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);
    return (
      <div data-testid="monaco">
        <button
          type="button"
          onClick={() => {
            props.onChange(undefined);
          }}
        >
          clear
        </button>
      </div>
    );
  },
}));

const { MonacoScript, MARKER_OWNER } = await import("@/components/definitions/MonacoScript");

const diagnostics: LineDiagnostic[] = [
  { path: "relations[6].to", severity: "warning", message: "not in the scan", line: 3 },
  { path: "actions.x", severity: "error", message: "past the end", line: 9 },
  { path: "actions.y", severity: "error", message: "not placed", line: null },
];

function renderScript(onChange = vi.fn()) {
  render(
    <>
      <p id="hint">Press Escape, then Tab</p>
      <MonacoScript
        value="version: 1"
        onChange={onChange}
        diagnostics={diagnostics}
        describedBy="hint"
      />
    </>,
  );
  return onChange;
}

describe("Monaco script editor", () => {
  beforeEach(() => {
    fake.commands.length = 0;
    fake.keyListeners.length = 0;
    fake.blurListeners.length = 0;
    vi.clearAllMocks();
  });

  it("opens the YAML model with an accessible name and the app's code font", () => {
    renderScript();
    const props = fake.lastProps.current;
    expect(props.language).toBe("yaml");
    expect(props.path).toBe("file:///stackweight/definitions.yaml");
    expect(props.theme).toBe("stackweight-light");
    expect(props.options).toMatchObject({
      ariaLabel: "Definition script, YAML",
      accessibilitySupport: "auto",
      tabSize: 2,
      minimap: { enabled: false },
    });
    expect(fake.textarea.getAttribute("aria-describedby")).toBe("hint");
  });

  it("defines the theme from the design tokens before mounting", () => {
    renderScript();
    expect(fake.monaco.editor.defineTheme).toHaveBeenCalledWith(
      "stackweight-light",
      expect.objectContaining({ base: "vs-dark" }),
    );
  });

  it("puts server diagnostics on their lines as markers, skipping lines past the end", () => {
    renderScript();
    expect(fake.monaco.editor.setModelMarkers).toHaveBeenLastCalledWith(fake.model, MARKER_OWNER, [
      expect.objectContaining({
        severity: 4,
        startLineNumber: 3,
        endLineNumber: 3,
        endColumn: 38,
        message: "not in the scan (relations[6].to)",
      }),
    ]);
  });

  it("Escape lets the next Tab leave the editor, and other keys restore Tab", () => {
    renderScript();
    const escape = fake.commands.find((c) => c.keybinding === fake.monaco.KeyCode.Escape);
    expect(escape?.context).toContain("!suggestWidgetVisible");
    escape?.handler();
    expect(fake.editor.updateOptions).toHaveBeenLastCalledWith({ tabFocusMode: true });
    for (const l of fake.keyListeners) l({ keyCode: fake.monaco.KeyCode.Tab });
    expect(fake.editor.updateOptions).toHaveBeenCalledTimes(1);
    for (const l of fake.keyListeners) l({ keyCode: fake.monaco.KeyCode.KeyA });
    expect(fake.editor.updateOptions).toHaveBeenLastCalledWith({ tabFocusMode: false });
    escape?.handler();
    for (const l of fake.blurListeners) l();
    expect(fake.editor.updateOptions).toHaveBeenLastCalledWith({ tabFocusMode: false });
  });

  it("reports an emptied model as empty text", () => {
    const onChange = renderScript();
    screen.getByRole("button", { name: "clear" }).click();
    expect(onChange).toHaveBeenCalledWith("");
  });
});
