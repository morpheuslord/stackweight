/**
 * A small toast queue. Anything can call `toast(...)`; the Toaster in the providers shows it.
 * Toasts confirm what already happened; errors that need action stay on the page instead.
 */
export interface ToastItem {
  id: number;
  title: string;
  description?: string | undefined;
  tone?: "ok" | "warn" | "err" | undefined;
  action?: { label: string; onAction: () => void } | undefined;
}

type Listener = () => void;
let items: ToastItem[] = [];
let next = 1;
const listeners = new Set<Listener>();
const emit = () => {
  for (const l of listeners) l();
};

export function toast(t: Omit<ToastItem, "id">): number {
  const id = next++;
  items = [...items, { ...t, id }].slice(-4);
  emit();
  return id;
}

export function dismissToast(id: number): void {
  items = items.filter((t) => t.id !== id);
  emit();
}

export function subscribeToasts(l: Listener): () => void {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}

export const readToasts = (): ToastItem[] => items;
const EMPTY: ToastItem[] = [];
export const readToastsServer = (): ToastItem[] => EMPTY;
