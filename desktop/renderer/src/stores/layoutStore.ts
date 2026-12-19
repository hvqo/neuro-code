import type { Editor } from '../../../electron/bridge';
import { create } from 'zustand';

export type DesktopTheme = 'light' | 'dark';
export type DesktopThemeMode = 'light' | 'dark' | 'system';
export type DesktopFontScale = 'standard' | 'comfortable' | 'large';
export type DesktopLanguage = 'en' | 'zh-CN';
export type WorkbenchTab = 'diff' | 'terminal' | 'plan' | 'runs' | 'trace';
export type ActiveAppView = 'workspace' | 'settings';
export type IntegrationTab = 'mcp' | 'skills' | 'memory' | 'lsp';

export type SettingsSectionId =
  'general' | 'appearance' | 'shortcuts' | 'providers' | 'tools' | 'integrations' | 'data';

const THEME_STORAGE_KEY = 'neuro-desktop-theme';
const FONT_SCALE_STORAGE_KEY = 'neuro-desktop-font-scale';
const LANGUAGE_STORAGE_KEY = 'neuro-desktop-language';
const SIDEBAR_WIDTH_STORAGE_KEY = 'neuro-desktop-sidebar-width';
const WORKBENCH_WIDTH_STORAGE_KEY = 'neuro-desktop-workbench-width';

type ComposerDraft = { text: string; attachments: { path: string; name: string }[] };
const DRAFT_STORAGE_KEY = 'neuro-composer-drafts-v1';
function drafts(): Map<string, ComposerDraft> {
  const data = new Map<string, ComposerDraft>();
  try {
    const raw = localStorage.getItem(DRAFT_STORAGE_KEY);
    if (!raw || raw.length > 500000) return data;
    const rows: [string, ComposerDraft][] = JSON.parse(raw);
    for (const [key, draft] of rows) {
      if (
        typeof key === 'string' &&
        typeof draft?.text === 'string' &&
        Array.isArray(draft.attachments) &&
        draft.attachments.every((a) => typeof a?.path === 'string' && typeof a.name === 'string')
      ) {
        data.set(key, {
          text: draft.text,
          attachments: draft.attachments.map(({ name, path }) => ({ name, path })),
        });
      }
    }
  } catch {
    /* Storage may be disabled or contain an incomplete value. */
  }
  return data;
}

export function readComposerDraft(key: string) {
  return drafts().get(key);
}

export function saveComposerDraft(key: string, draft: ComposerDraft) {
  const data = drafts();
  data.delete(key);
  if (draft.text || draft.attachments.length) {
    const entry = {
      text: draft.text,
      attachments: draft.attachments.map(({ path, name }) => ({ path, name })),
    };
    if (JSON.stringify(entry).length > 100000) return false;
    data.set(key, entry);
  }
  const rows = [...data].slice(-24);
  while (rows.length && JSON.stringify(rows).length > 500000) rows.shift();
  try {
    if (rows.length) localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(rows));
    else localStorage.removeItem(DRAFT_STORAGE_KEY);
    return true;
  } catch {
    return false;
  }
}

export const DEFAULT_SIDEBAR_WIDTH = 268;
export const MIN_SIDEBAR_WIDTH = 210;
export const MAX_SIDEBAR_WIDTH = 420;
export const MAX_SIDEBAR_RATIO = 0.34;

export const DEFAULT_WORKBENCH_WIDTH = 440;
export const MIN_WORKBENCH_WIDTH = 300;
export const MAX_WORKBENCH_WIDTH = 720;
export const MAX_WORKBENCH_RATIO = 0.48;

export const MIN_CENTER_WIDTH = 420;
const SHELL_OUTER_PADDING = 0; // Seamless edge-to-edge chrome (no outer card frame)
const RESIZE_HANDLE_WIDTH = 0; // Zero-width hairline seam handles

function getViewportWidth(): number {
  if (
    typeof window === 'undefined' ||
    !Number.isFinite(window.innerWidth) ||
    window.innerWidth <= 0
  ) {
    return 1440;
  }
  return window.innerWidth;
}

export function getMaxSidebarWidth(
  viewportWidth: number,
  workbenchOpen: boolean,
  workbenchWidth: number,
): number {
  const handles = workbenchOpen ? RESIZE_HANDLE_WIDTH * 2 : RESIZE_HANDLE_WIDTH;
  const reservedWorkbench = workbenchOpen ? workbenchWidth : 0;
  const available =
    viewportWidth - SHELL_OUTER_PADDING - handles - reservedWorkbench - MIN_CENTER_WIDTH;
  const ratioCap = Math.floor(viewportWidth * MAX_SIDEBAR_RATIO);
  return Math.max(MIN_SIDEBAR_WIDTH, Math.min(MAX_SIDEBAR_WIDTH, ratioCap, available));
}

export function getMaxWorkbenchWidth(
  viewportWidth: number,
  sidebarOpen: boolean,
  sidebarWidth: number,
): number {
  const handles = sidebarOpen ? RESIZE_HANDLE_WIDTH * 2 : RESIZE_HANDLE_WIDTH;
  const reservedSidebar = sidebarOpen ? sidebarWidth : 0;
  const available =
    viewportWidth - SHELL_OUTER_PADDING - handles - reservedSidebar - MIN_CENTER_WIDTH;
  const ratioCap = Math.floor(viewportWidth * MAX_WORKBENCH_RATIO);
  return Math.max(MIN_WORKBENCH_WIDTH, Math.min(MAX_WORKBENCH_WIDTH, ratioCap, available));
}

export function clampSidebarWidth(
  requested: number,
  viewportWidth: number,
  workbenchOpen: boolean,
  workbenchWidth: number,
): number {
  const max = getMaxSidebarWidth(viewportWidth, workbenchOpen, workbenchWidth);
  return Math.round(Math.min(max, Math.max(MIN_SIDEBAR_WIDTH, requested)));
}

export function clampWorkbenchWidth(
  requested: number,
  viewportWidth: number,
  sidebarOpen: boolean,
  sidebarWidth: number,
): number {
  const max = getMaxWorkbenchWidth(viewportWidth, sidebarOpen, sidebarWidth);
  return Math.round(Math.min(max, Math.max(MIN_WORKBENCH_WIDTH, requested)));
}

export function reconcilePanelWidths(
  sidebarWidth: number,
  workbenchWidth: number,
  sidebarOpen: boolean,
  workbenchOpen: boolean,
  viewportWidth: number,
): { sidebarWidth: number; workbenchWidth: number } {
  let nextSidebar = Math.round(
    Math.min(
      MAX_SIDEBAR_WIDTH,
      Math.floor(viewportWidth * MAX_SIDEBAR_RATIO),
      Math.max(MIN_SIDEBAR_WIDTH, sidebarWidth),
    ),
  );
  nextSidebar = Math.max(MIN_SIDEBAR_WIDTH, nextSidebar);

  let nextWorkbench = Math.round(
    Math.min(
      MAX_WORKBENCH_WIDTH,
      Math.floor(viewportWidth * MAX_WORKBENCH_RATIO),
      Math.max(MIN_WORKBENCH_WIDTH, workbenchWidth),
    ),
  );
  nextWorkbench = Math.max(MIN_WORKBENCH_WIDTH, nextWorkbench);

  if (sidebarOpen && workbenchOpen) {
    const budget = viewportWidth - SHELL_OUTER_PADDING - RESIZE_HANDLE_WIDTH * 2 - MIN_CENTER_WIDTH;
    const overflow = nextSidebar + nextWorkbench - budget;
    if (overflow > 0) {
      const shrinkWorkbench = Math.min(overflow, Math.max(0, nextWorkbench - MIN_WORKBENCH_WIDTH));
      nextWorkbench -= shrinkWorkbench;
      const remaining = overflow - shrinkWorkbench;
      if (remaining > 0) {
        const shrinkSidebar = Math.min(remaining, Math.max(0, nextSidebar - MIN_SIDEBAR_WIDTH));
        nextSidebar -= shrinkSidebar;
      }
    }
  } else if (sidebarOpen) {
    nextSidebar = clampSidebarWidth(nextSidebar, viewportWidth, false, nextWorkbench);
  } else if (workbenchOpen) {
    nextWorkbench = clampWorkbenchWidth(nextWorkbench, viewportWidth, false, nextSidebar);
  }

  return { sidebarWidth: nextSidebar, workbenchWidth: nextWorkbench };
}

function loadInitialWidth(storageKey: string, fallback: number, min: number, max: number): number {
  if (typeof window === 'undefined') return fallback;
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (raw !== null) {
      const parsed = Number(raw);
      if (Number.isFinite(parsed) && parsed >= min && parsed <= max) {
        return Math.round(parsed);
      }
    }
  } catch {
    // Ignore storage unavailability.
  }
  return fallback;
}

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

export const backendThemes = { light: 'porcelain', dark: 'graphite', system: 'system' } as const;

export function mapBackendThemeToMode(theme: string): DesktopThemeMode | undefined {
  switch (theme) {
    case 'light':
    case 'porcelain':
      return 'light';
    case 'system':
      return 'system';
    // Named CLI palettes project to desktop dark without rewriting the backend.
    case 'dark':
    case 'graphite':
    case 'tokyonight':
    case 'everforest':
    case 'ayu':
    case 'catppuccin':
    case 'catppuccin-macchiato':
    case 'gruvbox':
    case 'kanagawa':
    case 'nord':
    case 'matrix':
    case 'one-dark':
      return 'dark';
    default:
      return undefined;
  }
}

function panelOpen(key: string, fallback: boolean) {
  try {
    const value = localStorage.getItem(key);
    return value === 'true' || (value !== 'false' && fallback);
  } catch {
    return fallback;
  }
}

function readNativePrefs() {
  try {
    const data = JSON.parse(localStorage.getItem('neuro-native-v1') ?? '{}');
    return {
      defaultEditor: (['vscode', 'cursor', 'pycharm', 'system'].includes(data.defaultEditor)
        ? data.defaultEditor
        : 'system') as Editor,
      notifications: data.notifications !== false,
      recentWorkspaces: Array.isArray(data.recentWorkspaces)
        ? (data.recentWorkspaces
            .filter((p: unknown): p is string => typeof p === 'string')
            .slice(0, 10) as string[])
        : [],
    };
  } catch {
    return {
      defaultEditor: 'system' as Editor,
      notifications: true,
      recentWorkspaces: [] as string[],
    };
  }
}
function saveNative(state: LayoutStoreState, patch: Partial<ReturnType<typeof readNativePrefs>>) {
  const { defaultEditor, notifications, recentWorkspaces } = state;
  try {
    localStorage.setItem(
      'neuro-native-v1',
      JSON.stringify({ defaultEditor, notifications, recentWorkspaces, ...patch }),
    );
  } catch {
    /* Preferences still apply in memory. */
  }
  return patch;
}
function workspaceKey(root: string) {
  return /^[a-z]:/i.test(root)
    ? root.replaceAll('\\', '/').toLowerCase().replace(/\/+$/, '')
    : root;
}

interface LayoutStoreState {
  defaultEditor: Editor;
  notifications: boolean;
  recentWorkspaces: string[];
  setDefaultEditor: (editor: Editor) => void;
  setNotifications: (enabled: boolean) => void;
  rememberWorkspace: (root: string) => void;
  forgetWorkspace: (root: string) => void;
  themeMode: DesktopThemeMode;
  theme: DesktopTheme;
  fontScale: DesktopFontScale;
  language: DesktopLanguage;
  activeView: ActiveAppView;
  settingsSection: SettingsSectionId;
  sidebarOpen: boolean;
  sidebarWidth: number;
  workbenchOpen: boolean;
  workbenchWidth: number;
  workbenchTab: WorkbenchTab;
  showCheckpoints: boolean;
  restoredPrompt?: { sessionId: string; text: string };
  activeSessionId: string | null;
  history: (string | null)[];
  historyIndex: number;
  collapsedProjects: Record<string, boolean>;
  searchOpen: boolean;
  integrationTab: IntegrationTab;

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
  setSidebarWidth: (width: number, viewportWidth?: number) => void;
  resetSidebarWidth: () => void;
  toggleWorkbench: () => void;
  setWorkbenchOpen: (open: boolean) => void;
  setWorkbenchWidth: (width: number, viewportWidth?: number) => void;
  resetWorkbenchWidth: () => void;
  reconcilePanelWidthsForViewport: (viewportWidth?: number) => void;
  setWorkbenchTab: (tab: WorkbenchTab, showCheckpoints?: boolean) => void;
  selectSession: (sessionId: string | null) => void;
  goBack: () => void;
  goForward: () => void;
  toggleProjectCollapsed: (projectId: string) => void;
  setSearchOpen: (open: boolean) => void;
  openIntegration: (tab: IntegrationTab) => void;
}

const initialThemeMode = loadInitialThemeMode();
const initialResolvedTheme = resolveThemeMode(initialThemeMode);
const initialFontScale = loadInitialFontScale();
const initialLanguage = loadInitialLanguage();
const initialSidebarWidth = loadInitialWidth(
  SIDEBAR_WIDTH_STORAGE_KEY,
  DEFAULT_SIDEBAR_WIDTH,
  MIN_SIDEBAR_WIDTH,
  MAX_SIDEBAR_WIDTH,
);
const initialWorkbenchWidth = loadInitialWidth(
  WORKBENCH_WIDTH_STORAGE_KEY,
  DEFAULT_WORKBENCH_WIDTH,
  MIN_WORKBENCH_WIDTH,
  MAX_WORKBENCH_WIDTH,
);
applyThemeToDocument(initialResolvedTheme);
applyFontScaleToDocument(initialFontScale);

export const useLayoutStore = create<LayoutStoreState>((set) => ({
  ...readNativePrefs(),
  setDefaultEditor: (defaultEditor) => set((s) => saveNative(s, { defaultEditor })),
  setNotifications: (notifications) => set((s) => saveNative(s, { notifications })),
  rememberWorkspace: (root) =>
    set((s) =>
      saveNative(s, {
        recentWorkspaces: [
          root,
          ...s.recentWorkspaces.filter((item) => workspaceKey(item) !== workspaceKey(root)),
        ].slice(0, 10),
      }),
    ),
  forgetWorkspace: (root) =>
    set((s) =>
      saveNative(s, { recentWorkspaces: s.recentWorkspaces.filter((item) => item !== root) }),
    ),
  themeMode: initialThemeMode,
  theme: initialResolvedTheme,
  fontScale: initialFontScale,
  language: initialLanguage,
  activeView: 'workspace',
  settingsSection: 'general',
  sidebarOpen: panelOpen('neuro-sidebar-open', true),
  sidebarWidth: initialSidebarWidth,
  workbenchOpen: panelOpen('neuro-workbench-open', false),
  workbenchWidth: initialWorkbenchWidth,
  workbenchTab: 'diff',
  showCheckpoints: false,
  activeSessionId: null,
  history: [null],
  historyIndex: 0,
  collapsedProjects: {},
  searchOpen: false,
  integrationTab: 'mcp',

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

  toggleSidebar: () =>
    set((state) => {
      const nextOpen = !state.sidebarOpen;
      const reconciled = reconcilePanelWidths(
        state.sidebarWidth,
        state.workbenchWidth,
        nextOpen,
        state.workbenchOpen,
        getViewportWidth(),
      );
      return { sidebarOpen: nextOpen, ...reconciled };
    }),
  setSidebarOpen: (open) =>
    set((state) => {
      const reconciled = reconcilePanelWidths(
        state.sidebarWidth,
        state.workbenchWidth,
        open,
        state.workbenchOpen,
        getViewportWidth(),
      );
      return { sidebarOpen: open, ...reconciled };
    }),
  setSidebarWidth: (width, viewportWidth = getViewportWidth()) =>
    set((state) => {
      const clamped = clampSidebarWidth(
        width,
        viewportWidth,
        state.workbenchOpen,
        state.workbenchWidth,
      );
      try {
        window.localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, String(clamped));
      } catch {
        // Ignore storage errors.
      }
      return { sidebarWidth: clamped };
    }),
  resetSidebarWidth: () =>
    set((state) => {
      const clamped = clampSidebarWidth(
        DEFAULT_SIDEBAR_WIDTH,
        getViewportWidth(),
        state.workbenchOpen,
        state.workbenchWidth,
      );
      try {
        window.localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, String(clamped));
      } catch {
        // Ignore storage errors.
      }
      return { sidebarWidth: clamped };
    }),
  toggleWorkbench: () =>
    set((state) => {
      const nextOpen = !state.workbenchOpen;
      const reconciled = reconcilePanelWidths(
        state.sidebarWidth,
        state.workbenchWidth,
        state.sidebarOpen,
        nextOpen,
        getViewportWidth(),
      );
      return { workbenchOpen: nextOpen, ...reconciled };
    }),
  setWorkbenchOpen: (open) =>
    set((state) => {
      const reconciled = reconcilePanelWidths(
        state.sidebarWidth,
        state.workbenchWidth,
        state.sidebarOpen,
        open,
        getViewportWidth(),
      );
      return { workbenchOpen: open, ...reconciled };
    }),
  setWorkbenchWidth: (width, viewportWidth = getViewportWidth()) =>
    set((state) => {
      const clamped = clampWorkbenchWidth(
        width,
        viewportWidth,
        state.sidebarOpen,
        state.sidebarWidth,
      );
      try {
        window.localStorage.setItem(WORKBENCH_WIDTH_STORAGE_KEY, String(clamped));
      } catch {
        // Ignore storage errors.
      }
      return { workbenchWidth: clamped };
    }),
  resetWorkbenchWidth: () =>
    set((state) => {
      const clamped = clampWorkbenchWidth(
        DEFAULT_WORKBENCH_WIDTH,
        getViewportWidth(),
        state.sidebarOpen,
        state.sidebarWidth,
      );
      try {
        window.localStorage.setItem(WORKBENCH_WIDTH_STORAGE_KEY, String(clamped));
      } catch {
        // Ignore storage errors.
      }
      return { workbenchWidth: clamped };
    }),
  reconcilePanelWidthsForViewport: (viewportWidth = getViewportWidth()) =>
    set((state) => {
      const reconciled = reconcilePanelWidths(
        state.sidebarWidth,
        state.workbenchWidth,
        state.sidebarOpen,
        state.workbenchOpen,
        viewportWidth,
      );
      if (
        reconciled.sidebarWidth === state.sidebarWidth &&
        reconciled.workbenchWidth === state.workbenchWidth
      ) {
        return state;
      }
      return reconciled;
    }),
  setWorkbenchTab: (tab, showCheckpoints = false) =>
    set((state) => {
      const reconciled = reconcilePanelWidths(
        state.sidebarWidth,
        state.workbenchWidth,
        state.sidebarOpen,
        true,
        getViewportWidth(),
      );
      return { workbenchTab: tab, workbenchOpen: true, showCheckpoints, ...reconciled };
    }),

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

  setSearchOpen: (open) => set({ searchOpen: open }),
  openIntegration: (tab) =>
    set({ activeView: 'settings', settingsSection: 'integrations', integrationTab: tab }),
}));

useLayoutStore.subscribe((next, previous) => {
  try {
    if (next.sidebarOpen !== previous.sidebarOpen)
      localStorage.setItem('neuro-sidebar-open', String(next.sidebarOpen));
    if (next.workbenchOpen !== previous.workbenchOpen)
      localStorage.setItem('neuro-workbench-open', String(next.workbenchOpen));
  } catch {
    /* Layout remains usable when storage is disabled. */
  }
});
