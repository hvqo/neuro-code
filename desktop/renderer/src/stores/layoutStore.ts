import { create } from 'zustand';

export type DesktopTheme = 'light' | 'dark';
export type WorkbenchTab = 'diff' | 'terminal' | 'plan' | 'trace';

const THEME_STORAGE_KEY = 'neuro-desktop-theme';

function loadInitialTheme(): DesktopTheme {
  if (typeof window === 'undefined') return 'light';
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === 'light' || saved === 'dark') {
      return saved;
    }
  } catch {
    // Ignore storage unavailability in restricted contexts.
  }
  return 'light';
}

export function applyThemeToDocument(theme: DesktopTheme): void {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme;
}

interface LayoutStoreState {
  theme: DesktopTheme;
  sidebarOpen: boolean;
  workbenchOpen: boolean;
  workbenchTab: WorkbenchTab;
  activeSessionId: string | null;
  history: (string | null)[];
  historyIndex: number;
  collapsedProjects: Record<string, boolean>;
  searchOpen: boolean;
  settingsOpen: boolean;
  skillsOpen: boolean;
  mcpOpen: boolean;

  setTheme: (theme: DesktopTheme) => void;
  toggleTheme: () => void;
  toggleSidebar: () => void;
  setSidebarOpen: (open: boolean) => void;
  toggleWorkbench: () => void;
  setWorkbenchOpen: (open: boolean) => void;
  setWorkbenchTab: (tab: WorkbenchTab) => void;
  selectSession: (sessionId: string | null) => void;
  goBack: () => void;
  goForward: () => void;
  toggleProjectCollapsed: (projectId: string) => void;
  setSearchOpen: (open: boolean) => void;
  setSettingsOpen: (open: boolean) => void;
  setSkillsOpen: (open: boolean) => void;
  setMcpOpen: (open: boolean) => void;
}

const initialTheme = loadInitialTheme();
applyThemeToDocument(initialTheme);

export const useLayoutStore = create<LayoutStoreState>((set) => ({
  theme: initialTheme,
  sidebarOpen: true,
  workbenchOpen: false,
  workbenchTab: 'diff',
  activeSessionId: null,
  history: [null],
  historyIndex: 0,
  collapsedProjects: {},
  searchOpen: false,
  settingsOpen: false,
  skillsOpen: false,
  mcpOpen: false,

  setTheme: (theme) => {
    applyThemeToDocument(theme);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Ignore storage errors.
    }
    set({ theme });
  },

  toggleTheme: () =>
    set((state) => {
      const next: DesktopTheme = state.theme === 'light' ? 'dark' : 'light';
      applyThemeToDocument(next);
      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, next);
      } catch {
        // Ignore storage errors.
      }
      return { theme: next };
    }),

  toggleSidebar: () => set((state) => ({ sidebarOpen: !state.sidebarOpen })),
  setSidebarOpen: (open) => set({ sidebarOpen: open }),
  toggleWorkbench: () => set((state) => ({ workbenchOpen: !state.workbenchOpen })),
  setWorkbenchOpen: (open) => set({ workbenchOpen: open }),
  setWorkbenchTab: (tab) => set({ workbenchTab: tab, workbenchOpen: true }),

  selectSession: (sessionId) =>
    set((state) => {
      if (state.activeSessionId === sessionId) {
        return state;
      }
      const nextHistory = state.history.slice(0, state.historyIndex + 1);
      nextHistory.push(sessionId);
      // Bound navigation history cleanly.
      const trimmed = nextHistory.length > 50 ? nextHistory.slice(-50) : nextHistory;
      return {
        activeSessionId: sessionId,
        history: trimmed,
        historyIndex: trimmed.length - 1,
      };
    }),

  goBack: () =>
    set((state) => {
      if (state.historyIndex <= 0) return state;
      const nextIndex = state.historyIndex - 1;
      return {
        historyIndex: nextIndex,
        activeSessionId: state.history[nextIndex] ?? null,
      };
    }),

  goForward: () =>
    set((state) => {
      if (state.historyIndex >= state.history.length - 1) return state;
      const nextIndex = state.historyIndex + 1;
      return {
        historyIndex: nextIndex,
        activeSessionId: state.history[nextIndex] ?? null,
      };
    }),

  toggleProjectCollapsed: (projectId) =>
    set((state) => ({
      collapsedProjects: {
        ...state.collapsedProjects,
        [projectId]: !state.collapsedProjects[projectId],
      },
    })),

  setSearchOpen: (open) => set({ searchOpen: open }),
  setSettingsOpen: (open) => set({ settingsOpen: open }),
  setSkillsOpen: (open) => set({ skillsOpen: open }),
  setMcpOpen: (open) => set({ mcpOpen: open }),
}));
