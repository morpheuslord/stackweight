"use client";

import { Moon, Sun } from "lucide-react";
import { useEffect, useSyncExternalStore } from "react";

export type Theme = "light" | "dark";
const KEY = "stackweight-theme";
export const THEME_EVENT = "stackweight-theme";

function systemTheme(): Theme {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function readTheme(): Theme {
  const t = document.documentElement.dataset.theme;
  return t === "dark" || t === "light" ? t : systemTheme();
}

function subscribe(onChange: () => void): () => void {
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  window.addEventListener(THEME_EVENT, onChange);
  mq.addEventListener("change", onChange);
  return () => {
    window.removeEventListener(THEME_EVENT, onChange);
    mq.removeEventListener("change", onChange);
  };
}

/** The theme in effect: the saved choice, else the system setting. Null during server render. */
export function useTheme(): Theme | null {
  return useSyncExternalStore(subscribe, readTheme, () => null);
}

/** Switches between light and dark. Without a saved choice the system setting applies. */
export function ThemeToggle() {
  const theme = useTheme();
  useEffect(() => {
    const saved = localStorage.getItem(KEY);
    if (saved === "light" || saved === "dark") {
      document.documentElement.dataset.theme = saved;
      window.dispatchEvent(new Event(THEME_EVENT));
    }
  }, []);
  const next: Theme = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      onClick={() => {
        document.documentElement.dataset.theme = next;
        localStorage.setItem(KEY, next);
        window.dispatchEvent(new Event(THEME_EVENT));
      }}
      aria-label={`Switch to ${next} theme`}
      className="rounded-control p-2 text-ink-2 hover:bg-surface-3 hover:text-ink"
    >
      {theme === "dark" ? <Sun aria-hidden size={16} /> : <Moon aria-hidden size={16} />}
    </button>
  );
}
