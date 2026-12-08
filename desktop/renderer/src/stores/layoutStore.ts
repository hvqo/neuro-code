import { create } from 'zustand';

export type DesktopTheme = 'light' | 'dark';
export type DesktopThemeMode = 'light' | 'dark' | 'system';
export type DesktopFontScale = 'standard' | 'comfortable' | 'large';
export type DesktopLanguage = 'en' | 'zh-CN';
export type WorkbenchTab = 'diff' | 'terminal' | 'plan' | 'trace';
export type ActiveAppView = 'workspace' | 'settings';
export type SettingsSectionId =
  | 'general'
  | 'appearance'
  | 'shortcuts'
  | 'providers'
  | 'tools'
  | 'integrations'
  | 'data';

const THEME_STORAGE_KEY = 'neuro-desktop-theme';
const FONT_SCALE_STORAGE_KEY = 'neuro-desktop-font-scale';
const LANGUAGE_STORAGE_KEY = 'neuro-desktop-language';

function getSystemTheme(): DesktopTheme {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return 'light';
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function resolveThemeMode(mode: DesktopThemeMode): DesktopTheme {
  return mode === 'system' ? getSystemTheme() : mode;
}

function loadInitialThemeMode(): DesktopThemeMode {
  if (typeof window === 'undefined') return 'light';
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === 'light' || saved === 'dark' || saved === 'system') {
      return saved;
    }
  } catch {
    // Ignore storage unavailability in restricted contexts.
  }
  return 'light';
}

function loadInitialFontScale(): DesktopFontScale {
  if (typeof window === 'undefined') return 'comfortable';
  try {
    const saved = window.localStorage.getItem(FONT_SCALE_STORAGE_KEY);
    if (saved === 'standard' || saved === 'comfortable' || saved === 'large') {
      return saved;
    }
  } catch {
    // Ignore storage unavailability.
  }
  return 'comfortable';
}

function loadInitialLanguage(): DesktopLanguage {
  if (typeof window === 'undefined') return 'en';
  try {
    const saved = window.localStorage.getItem(LANGUAGE_STORAGE_KEY);
    if (saved === 'en' || saved === 'zh-CN') {
      return saved;
    }
  } catch {
    // Ignore storage unavailability.
  }
  return 'en';
}

export function applyThemeToDocument(theme: DesktopTheme): void {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.colorScheme = theme;
}

export function applyFontScaleToDocument(scale: DesktopFontScale): void {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.fontScale = scale;
}

export function mapBackendThemeToMode(backendTheme: string | undefined): DesktopThemeMode {
  if (!backendTheme) return 'light';
  if (backendTheme === 'system') return 'system';
  if (backendTheme === 'dark' || backendTheme === 'graphite') return 'dark';
  if (backendTheme === 'light' || backendTheme === 'porcelain') return 'light';
  return 'dark';
}

interface LayoutStoreState {
  themeMode: DesktopThemeMode;
  theme: DesktopTheme;
  fontScale: DesktopFontScale;
  language: DesktopLanguage;
  activeView: ActiveAppView;
  settingsSection: SettingsSectionId;
  sidebarOpen: boolean;
  workbenchOpen: boolean;
  workbenchTab: WorkbenchTab;
  activeSessionId: string | null;
  history: (string | null)[];
  historyIndex: number;
  collapsedProjects: Record<string, boolean>;
  searchOpen: boolean;
  skillsOpen: boolean;
  mcpOpen: boolean;

  setThemeMode: (mode: DesktopThemeMode) => void;
  setTheme: (theme: DesktopTheme) => void;
  toggleTheme: () => void;
  syncSystemTheme: () => void;
  setFontScale: (scale: DesktopFontScale) => void;
  setLanguage: (language: DesktopLanguage) => void;
  openSettings: (section?: SettingsSectionId) => void;
  closeSettings: () => void;
  setSettingsSection: (section: SettingsSectionId) => void;
  toggleSidebar: () => void;
  setSidebarOpen: (open: boolean) => void;
  toggleWorkbench: () => void;
  setWorkbenchOpen: (open: boolean) => void;
  setWorkbenchTab: (tab: WorkbenchTab) => void;
  selectSession: (sessionId: string | null) => void;
  goBack: () => void;
  goForward: () => void;
  toggleProjectCollapsed: (projectId: string) => void;
  settingsOpen: boolean;
  setSettingsOpen: (open: boolean) => void;
  setSearchOpen: (open: boolean) => void;
  setSkillsOpen: (open: boolean) => void;
  setMcpOpen: (open: boolean) => void;
}

const initialThemeMode = loadInitialThemeMode();
const initialResolvedTheme = resolveThemeMode(initialThemeMode);
const initialFontScale = loadInitialFontScale();
const initialLanguage = loadInitialLanguage();
applyThemeToDocument(initialResolvedTheme);
applyFontScaleToDocument(initialFontScale);

export const useLayoutStore = create<LayoutStoreState>((set) => ({
  themeMode: initialThemeMode,
  theme: initialResolvedTheme,
  fontScale: initialFontScale,
  language: initialLanguage,
  activeView: 'workspace',
  settingsSection: 'general',
  sidebarOpen: true,
  workbenchOpen: false,
  workbenchTab: 'diff',
  activeSessionId: null,
  history: [null],
  historyIndex: 0,
  collapsedProjects: {},
  searchOpen: false,
  skillsOpen: false,
  mcpOpen: false,

  setThemeMode: (mode) => {
    const resolved = resolveThemeMode(mode);
    applyThemeToDocument(resolved);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, mode);
    } catch {
      // Ignore storage errors.
    }
    set({ themeMode: mode, theme: resolved });
  },

  setTheme: (theme) => {
    applyThemeToDocument(theme);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Ignore storage errors.
    }
    set({ themeMode: theme, theme });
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
      return { themeMode: next, theme: next };
    }),

  syncSystemTheme: () =>
    set((state) => {
      if (state.themeMode !== 'system') return state;
      const resolved = getSystemTheme();
      applyThemeToDocument(resolved);
      return { theme: resolved };
    }),

  setFontScale: (fontScale) => {
    applyFontScaleToDocument(fontScale);
    try {
      window.localStorage.setItem(FONT_SCALE_STORAGE_KEY, fontScale);
    } catch {
      // Ignore storage errors.
    }
    set({ fontScale });
  },

  setLanguage: (language) => {
    try {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
    } catch {
      // Ignore storage errors.
    }
    set({ language });
  },

  openSettings: (section) =>
    set((state) => ({
      activeView: 'settings',
      settingsSection: section ?? state.settingsSection,
    })),

  closeSettings: () => set({ activeView: 'workspace' }),

  setSettingsSection: (section) => set({ settingsSection: section, activeView: 'settings' }),

  toggleSidebar: () => set((state) => ({ sidebarOpen: !state.sidebarOpen })),
  setSidebarOpen: (open) => set({ sidebarOpen: open }),
  toggleWorkbench: () => set((state) => ({ workbenchOpen: !state.workbenchOpen })),
  setWorkbenchOpen: (open) => set({ workbenchOpen: open }),
  setWorkbenchTab: (tab) => set({ workbenchTab: tab, workbenchOpen: true }),

  selectSession: (sessionId) =>
    set((state) => {
      if (state.activeSessionId === sessionId) {
        return state.activeView === 'settings' ? { activeView: 'workspace' } : state;
      }
      const nextHistory = state.history.slice(0, state.historyIndex + 1);
      nextHistory.push(sessionId);
      const trimmed = nextHistory.length > 50 ? nextHistory.slice(-50) : nextHistory;
      return {
        activeView: 'workspace',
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
        activeView: 'workspace',
        historyIndex: nextIndex,
        activeSessionId: state.history[nextIndex] ?? null,
      };
    }),

  goForward: () =>
    set((state) => {
      if (state.historyIndex >= state.history.length - 1) return state;
      const nextIndex = state.historyIndex + 1;
      return {
        activeView: 'workspace',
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

  settingsOpen: false,
  setSettingsOpen: (open) => set({ activeView: open ? 'settings' : 'workspace', settingsOpen: open }),
  setSearchOpen: (open) => set({ searchOpen: open }),
  setSkillsOpen: (open) => set({ skillsOpen: open }),
  setMcpOpen: (open) => set({ mcpOpen: open }),
}));
