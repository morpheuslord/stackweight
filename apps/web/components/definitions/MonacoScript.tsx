"use client";

import Editor, { type BeforeMount, type Monaco, type OnMount } from "@monaco-editor/react";
import { useEffect, useRef } from "react";
import { useTheme } from "@/components/ui/ThemeToggle";
import type { LineDiagnostic } from "@/lib/definitions/lineDiagnostic";
import { toMarkers } from "@/lib/definitions/markers";
import { SCRIPT_MODEL_PATH } from "@/lib/definitions/monacoSetup";
import { buildMonacoTheme, MONACO_THEME, readThemeTokens } from "@/lib/definitions/monacoTheme";

export interface MonacoScriptProps {
  value: string;
  onChange: (text: string) => void;
  diagnostics: LineDiagnostic[];
  /** Id of the text that explains how to leave the editor with the keyboard. */
  describedBy: string;
}

type CodeEditor = Parameters<OnMount>[0];

/** Owner of the server's markers; monaco-yaml's schema markers use their own owner. */
export const MARKER_OWNER = "stackweight";

/** Widgets that Escape closes first; only a plain Escape leaves the editor. */
const ESCAPE_WHEN =
  "editorTextFocus && !suggestWidgetVisible && !findWidgetVisible && !parameterHintsVisible && !renameInputVisible && !inSnippetMode && !editorHasSelection && !editorHasMultipleSelections";

/**
 * The script view in Monaco: YAML highlighting, schema checks from schema.json (monaco-yaml),
 * the server's diagnostics as markers on their lines, and themes from the design tokens.
 *
 * Keyboard: Tab indents inside the editor. Escape turns on Monaco's tab focus mode until the
 * editor loses focus or another key is pressed, so the next Tab or Shift+Tab leaves the
 * editor. Ctrl+M (Ctrl+Shift+M on macOS) toggles tab focus mode for longer, as in Monaco.
 */
export function MonacoScript({ value, onChange, diagnostics, describedBy }: MonacoScriptProps) {
  const theme = useTheme() ?? "light";
  const monacoRef = useRef<Monaco | null>(null);
  const editorRef = useRef<CodeEditor | null>(null);

  // The tokens in effect belong to the current app theme, so only that theme is (re)defined.
  const defineTheme = (monaco: Monaco) => {
    monaco.editor.defineTheme(MONACO_THEME[theme], buildMonacoTheme(readThemeTokens(), theme));
  };

  const beforeMount: BeforeMount = (monaco) => {
    monacoRef.current = monaco;
    defineTheme(monaco);
  };

  const onMount: OnMount = (editor, monaco) => {
    editorRef.current = editor;
    monacoRef.current = monaco;
    editor.getDomNode()?.querySelector("textarea")?.setAttribute("aria-describedby", describedBy);
    let leaving = false;
    const leave = (on: boolean) => {
      leaving = on;
      editor.updateOptions({ tabFocusMode: on });
    };
    editor.addCommand(
      monaco.KeyCode.Escape,
      () => {
        leave(true);
      },
      ESCAPE_WHEN,
    );
    editor.onKeyDown((e) => {
      if (!leaving) return;
      if (e.keyCode !== monaco.KeyCode.Tab && e.keyCode !== monaco.KeyCode.Shift) leave(false);
    });
    editor.onDidBlurEditorText(() => {
      if (leaving) leave(false);
    });
    setMarkers(monaco, editor, diagnostics);
  };

  // The tokens change with the app theme, so rebuild the theme before switching to it.
  useEffect(() => {
    const monaco = monacoRef.current;
    if (!monaco) return;
    defineTheme(monaco);
    monaco.editor.setTheme(MONACO_THEME[theme]);
    // defineTheme reads only `theme`, which is listed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [theme]);

  useEffect(() => {
    if (monacoRef.current && editorRef.current) {
      setMarkers(monacoRef.current, editorRef.current, diagnostics);
    }
  }, [diagnostics, value]);

  return (
    <div className="h-[420px] overflow-hidden rounded-control bg-code-bg py-2">
      <Editor
        value={value}
        onChange={(text) => {
          onChange(text ?? "");
        }}
        path={SCRIPT_MODEL_PATH}
        language="yaml"
        theme={MONACO_THEME[theme]}
        beforeMount={beforeMount}
        onMount={onMount}
        loading={<p className="px-3 text-caption text-code-muted">Loading the code editor</p>}
        height="100%"
        options={{
          ariaLabel: "Definition script, YAML",
          accessibilitySupport: "auto",
          fontFamily: "IBM Plex Mono, ui-monospace, SFMono-Regular, Menlo, monospace",
          fontSize: 12.5,
          lineHeight: 19,
          tabSize: 2,
          insertSpaces: true,
          minimap: { enabled: false },
          scrollBeyondLastLine: false,
          renderLineHighlight: "line",
          automaticLayout: true,
          wordWrap: "off",
          fixedOverflowWidgets: true,
          // Copy as plain text: a rich copy writes an inline style block into the clipboard.
          copyWithSyntaxHighlighting: false,
          links: false,
        }}
      />
    </div>
  );
}

function setMarkers(monaco: Monaco, editor: CodeEditor, diagnostics: LineDiagnostic[]): void {
  const model = editor.getModel();
  if (!model) return;
  const lines = model.getLineCount();
  const markers = toMarkers(
    diagnostics.filter((d) => d.line === null || d.line <= lines),
    (line) => model.getLineLength(line),
  );
  monaco.editor.setModelMarkers(
    model,
    MARKER_OWNER,
    markers.map((m) => ({
      ...m,
      severity:
        m.severity === "error" ? monaco.MarkerSeverity.Error : monaco.MarkerSeverity.Warning,
    })),
  );
}
