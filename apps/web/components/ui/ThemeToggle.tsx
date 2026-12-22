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
export function setTheme(next: Theme): void {
  document.documentElement.dataset.theme = next;
  localStorage.setItem(KEY, next);
  window.dispatchEvent(new Event(THEME_EVENT));
}

/** Flips the theme in effect. Ctrl+Shift+L (Cmd+Shift+L on a Mac) does the same. */
export function toggleTheme(): void {
  setTheme(readTheme() === "dark" ? "light" : "dark");
}

export function ThemeToggle() {
  const theme = useTheme();
  useEffect(() => {
    const saved = localStorage.getItem(KEY);
    if (saved === "light" || saved === "dark") {
      document.documentElement.dataset.theme = saved;
      window.dispatchEvent(new Event(THEME_EVENT));
    }
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "l") {
        e.preventDefault();
        toggleTheme();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, []);
  const next: Theme = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      onClick={() => {
        setTheme(next);
      }}
      aria-label={`Switch to ${next} theme`}
      title={`Switch to ${next} theme (Ctrl+Shift+L)`}
      className="icon-btn bordered"
    >
      {theme === "dark" ? (
        <Sun aria-hidden size={15} strokeWidth={1.75} />
      ) : (
        <Moon aria-hidden size={15} strokeWidth={1.75} />
      )}
    </button>
  );
}
