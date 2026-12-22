"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

/** Something the command palette can run: open a page, switch a view, select a resource. */
export interface Command {
  id: string;
  /** Group heading, for example "resources in scan 14" or "actions". */
  group: string;
  label: string;
  /** Mono text after the label, such as a resource address. */
  detail?: string | undefined;
  /** Short tag before the label, such as "RDS". */
  tag?: string | undefined;
  /** Shown on the right, such as a load figure. */
  aside?: ReactNode;
  /** Key caps shown on the right. */
  keys?: string[] | undefined;
  icon?: ReactNode;
  keywords?: string[] | undefined;
  run: () => void;
}

interface Registry {
  open: boolean;
  setOpen: (open: boolean) => void;
  commands: Command[];
  register: (source: string, commands: Command[]) => void;
  unregister: (source: string) => void;
}

const Ctx = createContext<Registry | null>(null);

export function CommandProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [sources, setSources] = useState<Record<string, Command[]>>({});
  const register = useCallback((source: string, commands: Command[]) => {
    setSources((s) => ({ ...s, [source]: commands }));
  }, []);
  const unregister = useCallback((source: string) => {
    setSources((s) => Object.fromEntries(Object.entries(s).filter(([k]) => k !== source)));
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, []);
  const commands = useMemo(() => Object.values(sources).flat(), [sources]);
  const value = useMemo(
    () => ({ open, setOpen, commands, register, unregister }),
    [open, commands, register, unregister],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

const NOOP: Registry = {
  open: false,
  setOpen: () => undefined,
  commands: [],
  register: () => undefined,
  unregister: () => undefined,
};

export function useCommands(): Registry {
  return useContext(Ctx) ?? NOOP;
}

/** Adds commands while the calling component is mounted. Pass a stable list (useMemo). */
export function useRegisterCommands(source: string, commands: Command[]): void {
  const { register, unregister } = useCommands();
  useEffect(() => {
    register(source, commands);
    return () => {
      unregister(source);
    };
  }, [source, commands, register, unregister]);
}
