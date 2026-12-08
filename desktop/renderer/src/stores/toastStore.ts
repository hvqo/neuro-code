import { create } from 'zustand';

export type ToastKind = 'info' | 'success' | 'error';

export interface ToastItem {
  id: string;
  kind: ToastKind;
  title: string;
  description?: string;
  actionLabel?: string;
  onAction?: () => void;
}

interface ToastStoreState {
  items: ToastItem[];
  push: (toast: Omit<ToastItem, 'id'>, durationMs?: number) => string;
  dismiss: (id: string) => void;
  clear: () => void;
}

let counter = 0;
const timers = new Map<string, ReturnType<typeof setTimeout>>();

export const useToastStore = create<ToastStoreState>((set, get) => ({
  items: [],

  push: (toast, durationMs = 4500) => {
    const existing = get().items.find(
      (item) =>
        item.kind === toast.kind &&
        item.title === toast.title &&
        item.description === toast.description,
    );
    if (existing) {
      return existing.id;
    }
    counter += 1;
    const id = `toast-${counter}`;
    set((state) => ({
      items: [...state.items.slice(-4), { ...toast, id }],
    }));
    if (durationMs > 0) {
      const handle = setTimeout(() => {
        timers.delete(id);
        set((state) => ({
          items: state.items.filter((item) => item.id !== id),
        }));
      }, durationMs);
      timers.set(id, handle);
    }
    return id;
  },

  dismiss: (id) => {
    const existing = timers.get(id);
    if (existing) {
      clearTimeout(existing);
      timers.delete(id);
    }
    set((state) => ({
      items: state.items.filter((item) => item.id !== id),
    }));
  },

  clear: () => {
    for (const handle of timers.values()) {
      clearTimeout(handle);
    }
    timers.clear();
    set({ items: [] });
  },
}));

export function notifyError(
  title: string,
  error?: unknown,
  action?: { label: string; onClick: () => void },
): void {
  const description =
    error instanceof Error
      ? error.message
      : typeof error === 'string'
        ? error
        : undefined;
  useToastStore.getState().push(
    {
      kind: 'error',
      title,
      description,
      actionLabel: action?.label,
      onAction: action?.onClick,
    },
    6500,
  );
}

export function notifySuccess(title: string, description?: string): void {
  useToastStore.getState().push({ kind: 'success', title, description }, 3500);
}

export function notifyInfo(title: string, description?: string): void {
  useToastStore.getState().push({ kind: 'info', title, description }, 3500);
}
