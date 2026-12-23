"use client";

import Editor, { type BeforeMount, type Monaco, type OnMount } from "@monaco-editor/react";
import { useEffect, useRef } from "react";
import { useTheme } from "@/components/ui/ThemeToggle";
import { buildMonacoTheme, MONACO_THEME, readThemeTokens } from "@/lib/definitions/monacoTheme";
import { sourceModelPath } from "@/lib/scan-files-monaco";

export interface MonacoSourceProps {
  scanId: string;
  path: string;
  language: string;
  value: string;
  onChange: (text: string) => void;
  readOnly: boolean;
  /** Id of the text that explains how to leave the editor with the keyboard. */
  describedBy: string;
}

type CodeEditor = Parameters<OnMount>[0];

const ESCAPE_WHEN =
  "editorTextFocus && !suggestWidgetVisible && !findWidgetVisible && !parameterHintsVisible && !renameInputVisible && !inSnippetMode && !editorHasSelection && !editorHasMultipleSelections";

/**
 * One source file in Monaco, highlighted by its kind, themed from the design tokens. As in
 * the definitions editor, Escape and then Tab move focus out of the editor.
 */
export function MonacoSource({
  scanId,
  path,
  language,
  value,
  onChange,
  readOnly,
  describedBy,
}: MonacoSourceProps) {
  const theme = useTheme() ?? "light";
  const monacoRef = useRef<Monaco | null>(null);
  const editorRef = useRef<CodeEditor | null>(null);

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
  };

  useEffect(() => {
    const monaco = monacoRef.current;
    if (!monaco) return;
    defineTheme(monaco);
    monaco.editor.setTheme(MONACO_THEME[theme]);
    // defineTheme reads only `theme`, which is listed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [theme]);

  return (
    <div className="h-full min-h-[420px] overflow-hidden rounded-control bg-code-bg py-2">
      <Editor
        value={value}
        onChange={(text) => {
          onChange(text ?? "");
        }}
        path={sourceModelPath(scanId, path)}
        language={language}
        theme={MONACO_THEME[theme]}
        beforeMount={beforeMount}
        onMount={onMount}
        loading={<p className="px-3 text-caption text-code-muted">Loading the code editor</p>}
        height="100%"
        options={{
          ariaLabel: `${path}, source file${readOnly ? ", read only" : ""}`,
          accessibilitySupport: "auto",
          readOnly,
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
          copyWithSyntaxHighlighting: false,
          // Black and white: brackets take the ink, not a colour per nesting level.
          bracketPairColorization: { enabled: false },
          links: false,
        }}
      />
    </div>
  );
}
