"use client";

import {
  Bot,
  ChevronDown,
  FileCode2,
  FilePlus2,
  Folder,
  RotateCcw,
  Save,
  Trash2,
  Undo2,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import {
  useProject,
  useReviseScan,
  useScanFile,
  useScanFiles,
  useScans,
} from "@/lib/api/hooks/projects";
import type { Project, ScanFile, ScanFiles, ScanSummary } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { fileTree, languageOf, sourcePathProblem, type TreeNode } from "@/lib/scan-files";
import { SourceEditor } from "./SourceEditor";

/** Left padding per tree depth, as classes (no inline styles under the CSP). */
const FOLDER_PAD = ["pl-3.5", "pl-7", "pl-[42px]", "pl-14", "pl-[70px]", "pl-[84px]"];
const FILE_PAD = ["pl-[27px]", "pl-[41px]", "pl-[55px]", "pl-[69px]", "pl-[83px]", "pl-[97px]"];
const pad = (list: string[], depth: number) => list[Math.min(depth, list.length - 1)];

const size = (n: number) =>
  n < 1024
    ? `${String(n)} B`
    : n < 1024 * 1024
      ? `${(n / 1024).toFixed(1)} KB`
      : `${(n / 1024 / 1024).toFixed(1)} MB`;

/** The files page of one scan: view, edit, add and delete files, then save a new scan. */
export function ScanFilesScreen({
  org,
  slug,
  scanId,
}: {
  org: string;
  slug: string;
  scanId: string;
}) {
  const project = useProject(org, slug);
  const scans = useScans(project.data?.id);
  const files = useScanFiles(scanId);
  const scan = scans.data?.find((s) => s.id === scanId);
  const base = `/${org}/p/${slug}`;
  const label = scan?.label ?? "this scan";
  return (
    <main id="main" className="page max-w-[1480px]">
      <PageHead
        eyebrow={
          <>
            project · {slug} ·{" "}
            <Link href={`${base}/scans`} className="text-ink-3">
              scans
            </Link>
          </>
        }
        title={`Files of ${label}`}
        lede="Edits are saved as a new scan that is parsed and estimated like an upload. This scan stays as it is, so the two can be compared."
      />
      <QueryState query={files} what="the scan's files">
        {files.data && project.data && scan ? (
          files.data.available ? (
            <FilesEditor
              key={scanId}
              base={base}
              project={project.data}
              scan={scan}
              files={files.data}
            />
          ) : (
            <Unavailable base={base} scan={scan} files={files.data} />
          )
        ) : null}
      </QueryState>
    </main>
  );
}

/** Why a scan has no files here, and what to do instead. */
function Unavailable({ base, scan, files }: { base: string; scan: ScanSummary; files: ScanFiles }) {
  if (files.reason === "agent") {
    return (
      <section className="sheet max-w-[860px] p-[18px]" data-settle>
        <h2 className="flex items-center gap-2 text-h3 font-semibold">
          <Bot aria-hidden size={16} /> {scan.label} came from the agent
        </h2>
        <p className="mt-2 max-w-[70ch] text-control text-ink-2">
          The agent parses the stack on its own machine and sends only the resources it found, never
          file contents, so the server has no files to show or edit. Change the files where the
          agent runs and scan again; the new scan appears in the list.
        </p>
        <CodeBlock className="mt-3" label="Command to scan again with the agent">
          stackweight agent scan ./infra --wait
        </CodeBlock>
        <p className="mt-3 text-control">
          <Link href={`${base}/access`}>Agent keys and setup</Link>
        </p>
      </section>
    );
  }
  return (
    <section className="sheet max-w-[860px] p-[18px]" data-settle>
      <h2 className="text-h3 font-semibold">The files of {scan.label} were not kept</h2>
      <p className="mt-2 max-w-[70ch] text-control text-ink-2">
        {files.keeps_uploads
          ? "This upload's archive is no longer on the server, so its files cannot be shown."
          : "This project deletes uploaded files once they are parsed, so there is nothing to edit."}{" "}
        Upload the edited archive as a new scan instead.
      </p>
      {!files.keeps_uploads ? (
        <Note className="mt-3">
          Turn on <strong>Keep uploaded archives after parsing</strong> in{" "}
          <Link href={`${base}/settings`}>project settings</Link> to edit the files of new uploads
          here.
        </Note>
      ) : null}
      <p className="mt-3 text-control">
        <Link href={base}>Upload a stack</Link>
      </p>
    </section>
  );
}

type Edits = Record<string, string>;

/** `edits` without `path`. */
const without = (edits: Edits, path: string): Edits =>
  Object.fromEntries(Object.entries(edits).filter(([p]) => p !== path));

function FilesEditor({
  base,
  project,
  scan,
  files,
}: {
  base: string;
  project: Project;
  scan: ScanSummary;
  files: ScanFiles;
}) {
  const canEdit = project.my_permissions.includes("scan.create");
  const [edits, setEdits] = useState<Edits>({});
  const [added, setAdded] = useState<string[]>([]);
  const [deleted, setDeleted] = useState<string[]>([]);
  const firstEditable = files.files.find((f) => f.editable)?.path ?? files.files[0]?.path ?? null;
  const [selected, setSelected] = useState<string | null>(firstEditable);
  const [name, setName] = useState("");
  const [created, setCreated] = useState<ScanSummary | null>(null);
  const [adding, setAdding] = useState(false);
  const revise = useReviseScan(project.id, scan.id);

  const all: ScanFile[] = useMemo(
    () => [
      ...files.files,
      ...added.map((path) => ({
        path,
        size: new TextEncoder().encode(edits[path] ?? "").length,
        editable: true,
      })),
    ],
    [files.files, added, edits],
  );
  const changed = Object.keys(edits).filter((p) => !deleted.includes(p));
  const dirty = changed.length > 0 || deleted.length > 0;
  const tree = useMemo(() => fileTree(all.map((f) => f.path)), [all]);

  useEffect(() => {
    if (!dirty || created) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
    };
  }, [dirty, created]);

  const current = all.find((f) => f.path === selected) ?? null;
  const state = (path: string): "added" | "deleted" | "edited" | null =>
    deleted.includes(path)
      ? "deleted"
      : added.includes(path)
        ? "added"
        : path in edits
          ? "edited"
          : null;

  if (created) {
    return (
      <section className="sheet max-w-[860px] p-[18px]" data-settle role="status">
        <h2 className="text-h3 font-semibold">{created.label} is queued</h2>
        <p className="mt-2 max-w-[70ch] text-control text-ink-2">
          It is parsed and estimated like an upload, with {changed.length} changed and{" "}
          {deleted.length} deleted file{changed.length + deleted.length === 1 ? "" : "s"}.{" "}
          {scan.label} stays as it was.
        </p>
        <div className="mt-4 flex flex-wrap gap-2">
          <Link
            className="btn primary no-underline"
            href={`${base}/compare?from=${String(scan.number)}&to=${String(created.number)}`}
          >
            Compare with {scan.label}
          </Link>
          <Link className="btn no-underline" href={`${base}/scans`}>
            Open the scan list
          </Link>
        </div>
      </section>
    );
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)]" data-settle>
      <aside className="sheet flex min-h-[520px] flex-col overflow-hidden" aria-label="Files">
        <header className="flex items-center gap-2 border-b border-line px-3.5 py-2.5">
          <h2 className="text-control font-semibold">Files</h2>
          <span className="text-caption text-ink-3">{all.length}</span>
          <span className="flex-1" />
          {canEdit && !adding ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setAdding(true);
              }}
            >
              <FilePlus2 aria-hidden size={13} /> New file
            </Button>
          ) : null}
        </header>
        {adding ? (
          <NewFile
            taken={all.map((f) => f.path)}
            onCancel={() => {
              setAdding(false);
            }}
            onAdd={(path) => {
              setAdded((a) => [...a, path]);
              setEdits((e) => ({ ...e, [path]: "" }));
              setSelected(path);
              setAdding(false);
            }}
          />
        ) : null}
        <div className="min-h-0 flex-1 overflow-auto py-1.5">
          <Tree nodes={tree} depth={0} selected={selected} state={state} onSelect={setSelected} />
        </div>
      </aside>
      <section className="flex min-w-0 flex-col gap-3" aria-label="Editor">
        {current ? (
          <FilePane
            key={current.path}
            scanId={scan.id}
            file={current}
            isNew={added.includes(current.path)}
            isDeleted={deleted.includes(current.path)}
            edited={edits[current.path]}
            canEdit={canEdit}
            limit={files.editable_limit}
            onEdit={(original, text) => {
              setEdits((e) =>
                text === original && !added.includes(current.path)
                  ? without(e, current.path)
                  : { ...e, [current.path]: text },
              );
            }}
            onRevert={() => {
              setEdits((e) => without(e, current.path));
            }}
            onDelete={() => {
              if (added.includes(current.path)) {
                setAdded((a) => a.filter((p) => p !== current.path));
                setEdits((e) => without(e, current.path));
                setSelected(firstEditable);
              } else {
                setDeleted((d) => [...d, current.path]);
              }
            }}
            onRestore={() => {
              setDeleted((d) => d.filter((p) => p !== current.path));
            }}
          />
        ) : (
          <p className="text-control text-ink-3">Pick a file to view it.</p>
        )}
        {canEdit ? (
          <form
            className="sheet flex flex-wrap items-end gap-3 px-[18px] py-3"
            noValidate
            onSubmit={(e) => {
              e.preventDefault();
              if (!dirty) return;
              revise.mutate(
                {
                  changes: changed.map((path) => ({ path, content: edits[path] ?? "" })),
                  deleted,
                  name: name.trim() || null,
                },
                {
                  onSuccess: (s) => {
                    setCreated(s);
                  },
                },
              );
            }}
          >
            <p className="min-w-[200px] flex-1 text-control text-ink-2" aria-live="polite">
              {dirty ? (
                <>
                  <span className="font-semibold text-ink">
                    {changed.length} changed, {deleted.length} deleted
                  </span>{" "}
                  · saved as a new scan edited from {scan.label}
                </>
              ) : (
                "No changes yet. Edit a file, add one or delete one."
              )}
            </p>
            <Field label="New scan's name" className="w-[260px]" hint="Optional">
              {({ id, describedBy }) => (
                <Input
                  id={id}
                  compact
                  value={name}
                  maxLength={200}
                  autoComplete="off"
                  placeholder="Scan #next"
                  aria-describedby={describedBy}
                  onChange={(e) => {
                    setName(e.target.value);
                  }}
                />
              )}
            </Field>
            <Button type="submit" variant="primary" disabled={!dirty} pending={revise.isPending}>
              <Save aria-hidden size={14} /> Save as new scan
            </Button>
            <div className="basis-full">
              <ErrorNote error={revise.error} />
            </div>
          </form>
        ) : (
          <Note>Your role can view these files. Editors and maintainers can edit them.</Note>
        )}
      </section>
    </div>
  );
}

function Tree({
  nodes,
  depth,
  selected,
  state,
  onSelect,
}: {
  nodes: TreeNode[];
  depth: number;
  selected: string | null;
  state: (path: string) => "added" | "deleted" | "edited" | null;
  onSelect: (path: string) => void;
}) {
  return (
    <ul className="flex flex-col">
      {nodes.map((n) =>
        n.path === null ? (
          <li key={`d:${n.name}`}>
            <span
              className={cn(
                "flex items-center gap-1.5 py-1 text-caption text-ink-3",
                pad(FOLDER_PAD, depth),
              )}
            >
              <ChevronDown aria-hidden size={12} />
              <Folder aria-hidden size={13} />
              {n.name}
            </span>
            <Tree
              nodes={n.children}
              depth={depth + 1}
              selected={selected}
              state={state}
              onSelect={onSelect}
            />
          </li>
        ) : (
          <li key={n.path}>
            <TreeFile
              node={n}
              path={n.path}
              depth={depth}
              selected={selected === n.path}
              mark={state(n.path)}
              onSelect={onSelect}
            />
          </li>
        ),
      )}
    </ul>
  );
}

function TreeFile({
  node,
  path,
  depth,
  selected,
  mark,
  onSelect,
}: {
  node: TreeNode;
  path: string;
  depth: number;
  selected: boolean;
  mark: "added" | "deleted" | "edited" | null;
  onSelect: (path: string) => void;
}) {
  return (
    <button
      type="button"
      aria-current={selected ? "true" : undefined}
      title={path}
      onClick={() => {
        onSelect(path);
      }}
      className={cn(
        "flex w-full items-center gap-1.5 py-1 pr-3 text-left text-control hover:bg-surface-2",
        selected && "bg-surface-3 font-semibold text-ink",
        mark === "deleted" && "text-ink-3 line-through",
        pad(FILE_PAD, depth),
      )}
    >
      <FileCode2 aria-hidden size={13} className="flex-none" />
      <span className="mono min-w-0 flex-1 truncate text-[12.5px]">{node.name}</span>
      {mark ? (
        <span className="text-caption font-medium text-ink-2">
          {mark === "edited" ? "edited" : mark === "added" ? "new" : "deleted"}
        </span>
      ) : null}
    </button>
  );
}

function NewFile({
  taken,
  onAdd,
  onCancel,
}: {
  taken: string[];
  onAdd: (path: string) => void;
  onCancel: () => void;
}) {
  const [path, setPath] = useState("");
  const trimmed = path.trim();
  const clash = taken.some((t) => t.toLowerCase() === trimmed.toLowerCase());
  const problem = trimmed
    ? clash
      ? "A file with this path exists."
      : sourcePathProblem(trimmed)
    : null;
  return (
    <form
      noValidate
      className="border-b border-line bg-surface-2 px-3.5 py-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (!trimmed || problem) return;
        onAdd(trimmed);
      }}
    >
      <Field
        label="New file path"
        error={problem ?? undefined}
        hint="For example envs/staging.tfvars"
      >
        {({ id, describedBy, invalid }) => (
          <Input
            id={id}
            compact
            autoFocus
            value={path}
            spellCheck={false}
            autoComplete="off"
            aria-describedby={describedBy}
            aria-invalid={invalid || undefined}
            onChange={(e) => {
              setPath(e.target.value);
            }}
            onKeyDown={(e) => {
              if (e.key === "Escape") onCancel();
            }}
          />
        )}
      </Field>
      <div className="mt-2 flex justify-end gap-2">
        <Button size="sm" onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" type="submit" variant="primary" disabled={!trimmed || Boolean(problem)}>
          Add file
        </Button>
      </div>
    </form>
  );
}

function FilePane({
  scanId,
  file,
  isNew,
  isDeleted,
  edited,
  canEdit,
  limit,
  onEdit,
  onRevert,
  onDelete,
  onRestore,
}: {
  scanId: string;
  file: ScanFile;
  isNew: boolean;
  isDeleted: boolean;
  edited: string | undefined;
  canEdit: boolean;
  limit: number;
  onEdit: (original: string, text: string) => void;
  onRevert: () => void;
  onDelete: () => void;
  onRestore: () => void;
}) {
  const text = useScanFile(scanId, file.editable && !isNew ? file.path : null);
  const original = isNew ? "" : (text.data ?? "");
  const value = edited ?? original;
  return (
    <div className="sheet flex min-h-[520px] flex-col overflow-hidden">
      <header className="flex flex-wrap items-center gap-2 border-b border-line px-3.5 py-2.5">
        <h2 className="mono min-w-0 truncate text-[13px] font-semibold">{file.path}</h2>
        <span className="text-caption text-ink-3">{size(file.size)}</span>
        {isNew ? <Badge tone="soft">new</Badge> : null}
        {edited !== undefined && !isNew && !isDeleted ? <Badge tone="soft">edited</Badge> : null}
        {isDeleted ? <Badge dashed>deleted in the new scan</Badge> : null}
        <span className="flex-1" />
        {canEdit && edited !== undefined && !isNew && !isDeleted ? (
          <Button size="sm" variant="ghost" onClick={onRevert}>
            <Undo2 aria-hidden size={13} /> Revert file
          </Button>
        ) : null}
        {canEdit && !isDeleted ? (
          <Button size="sm" variant="ghost" onClick={onDelete}>
            <Trash2 aria-hidden size={13} /> {isNew ? "Remove" : "Delete file"}
          </Button>
        ) : null}
        {canEdit && isDeleted ? (
          <Button size="sm" variant="ghost" onClick={onRestore}>
            <RotateCcw aria-hidden size={13} /> Keep file
          </Button>
        ) : null}
      </header>
      <div className="min-h-0 flex-1 p-2.5">
        {!file.editable ? (
          <Note>
            This file is {size(file.size)}, larger than the {size(limit)} shown here, or not UTF-8
            text. It is kept as it is in the new scan.
          </Note>
        ) : !isNew && text.isPending ? (
          <p role="status" className="px-1 text-caption text-ink-3">
            Reading {file.path}
          </p>
        ) : !isNew && text.isError ? (
          <ErrorNote error={text.error} />
        ) : (
          <SourceEditor
            scanId={scanId}
            path={file.path}
            language={languageOf(file.path)}
            value={value}
            readOnly={!canEdit || isDeleted}
            onChange={(t) => {
              onEdit(original, t);
            }}
          />
        )}
      </div>
    </div>
  );
}
