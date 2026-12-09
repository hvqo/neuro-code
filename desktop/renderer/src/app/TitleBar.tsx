import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowRight,
  Minus,
  PanelLeft,
  PanelRight,
  Search,
  Square,
  X,
} from 'lucide-react';
import { NeuroLogo } from '../design-system/NeuroLogo';
import { Button, Tooltip } from '../design-system/primitives';
import { useT } from '../i18n';
import { useLayoutStore } from '../stores/layoutStore';
import { queryKeys } from '../stores/queryClient';
import { useServer } from './ServerContext';

function workspaceBasename(workspace: string): string {
  const cleaned = workspace.replace(/[\\/]+$/, '');
  const parts = cleaned.split(/[\\/]/);
  return parts[parts.length - 1] || workspace;
}

/**
 * Unified top window chrome bar spanning full width above all three panes.
 * Keeps the center sheet's top-left corner comfortably below the window edge.
 */
export function TitleBar() {
  const { client, connection } = useServer();
  const t = useT();

  const sidebarOpen = useLayoutStore((s) => s.sidebarOpen);
  const sidebarWidth = useLayoutStore((s) => s.sidebarWidth);
  const toggleSidebar = useLayoutStore((s) => s.toggleSidebar);
  const workbenchOpen = useLayoutStore((s) => s.workbenchOpen);
  const toggleWorkbench = useLayoutStore((s) => s.toggleWorkbench);
  const activeSessionId = useLayoutStore((s) => s.activeSessionId);
  const selectSession = useLayoutStore((s) => s.selectSession);
  const historyIndex = useLayoutStore((s) => s.historyIndex);
  const historyLength = useLayoutStore((s) => s.history.length);
  const goBack = useLayoutStore((s) => s.goBack);
  const goForward = useLayoutStore((s) => s.goForward);
  const setSearchOpen = useLayoutStore((s) => s.setSearchOpen);

  const workspaceQuery = useQuery({
    queryKey: queryKeys.workspace,
    queryFn: async () => {
      if (!client) throw new Error('Server unavailable');
      return client.getWorkspace();
    },
    enabled: Boolean(client),
  });

  const sessionsQuery = useQuery({
    queryKey: queryKeys.sessions(),
    queryFn: async () => {
      if (!client) return { sessions: [], total: 0 };
      return client.listSessions({ limit: 100 });
    },
    enabled: Boolean(client),
  });

  const activeSession = activeSessionId
    ? (sessionsQuery.data?.sessions.find((s) => s.id === activeSessionId) ?? null)
    : null;
  const workspaceName = workspaceQuery.data?.workspace
    ? workspaceBasename(workspaceQuery.data.workspace)
    : null;
  const sessionTitle =
    activeSession?.title?.trim() || activeSession?.snippet?.trim() || null;

  const isMac = connection?.platform === 'darwin';
  const isElectronNonMac = Boolean(window.neuroDesktop) && !isMac;

  return (
    <header className="drag-region flex h-[42px] shrink-0 items-center select-none">
      {/* Left navigation cluster aligned cleanly with the sidebar column */}
      <div
        className={`flex shrink-0 items-center justify-between px-3 ${
          isMac ? 'pl-[76px]' : ''
        }`}
        style={sidebarOpen ? { width: `${sidebarWidth}px` } : undefined}
      >
        <div className="no-drag flex min-w-0 items-center gap-1">
          <button
            type="button"
            onClick={() => selectSession(null)}
            aria-label="Neuro Code Home"
            className="inline-flex cursor-pointer items-center rounded-lg px-1.5 py-1 transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-primary)' }}
          >
            <NeuroLogo size="sm" />
          </button>

          <Tooltip content={sidebarOpen ? t('nav.collapseSidebar') : t('nav.expandSidebar')}>
            <Button
              variant="icon"
              size="sm"
              aria-label={sidebarOpen ? t('nav.collapseSidebar') : t('nav.expandSidebar')}
              onClick={toggleSidebar}
            >
              <PanelLeft className="h-4 w-4" />
            </Button>
          </Tooltip>

          <Tooltip content={t('nav.back')}>
            <Button
              variant="icon"
              size="sm"
              aria-label={t('nav.back')}
              disabled={historyIndex <= 0}
              onClick={goBack}
            >
              <ArrowLeft className="h-3.5 w-3.5" />
            </Button>
          </Tooltip>

          <Tooltip content={t('nav.forward')}>
            <Button
              variant="icon"
              size="sm"
              aria-label={t('nav.forward')}
              disabled={historyIndex >= historyLength - 1}
              onClick={goForward}
            >
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </Tooltip>
        </div>

        <div className="no-drag shrink-0">
          <Tooltip content={`${t('nav.search')} (${isMac ? '⌘K' : 'Ctrl+K'})`}>
            <Button
              variant="icon"
              size="sm"
              aria-label={t('nav.search')}
              onClick={() => setSearchOpen(true)}
            >
              <Search className="h-4 w-4" />
            </Button>
          </Tooltip>
        </div>
      </div>

      {/* Center breadcrumb + right controls */}
      <div className="flex min-w-0 flex-1 items-center justify-between px-4">
        <div className="flex min-w-0 items-center gap-1.5 text-[13px]">
          {workspaceName ? (
            <span className="truncate font-medium" style={{ color: 'var(--text-secondary)' }}>
              {workspaceName}
            </span>
          ) : null}
          {workspaceName && sessionTitle ? (
            <span style={{ color: 'var(--text-muted)' }}>/</span>
          ) : null}
          {sessionTitle ? (
            <span className="truncate" style={{ color: 'var(--text-primary)' }}>
              {sessionTitle}
            </span>
          ) : null}
        </div>

        <div className="no-drag flex shrink-0 items-center gap-1">
          <Tooltip content={t('nav.toggleWorkbench')}>
            <Button
              variant="icon"
              size="sm"
              aria-label={t('nav.toggleWorkbench')}
              aria-pressed={workbenchOpen}
              onClick={toggleWorkbench}
            >
              <PanelRight className="h-4 w-4" />
            </Button>
          </Tooltip>

          {isElectronNonMac ? (
            <div className="ml-1 flex items-center gap-0.5 pl-1">
              <Button
                variant="icon"
                size="sm"
                aria-label="Minimize window"
                onClick={() => void window.neuroDesktop?.windowControls.minimize()}
              >
                <Minus className="h-3.5 w-3.5" />
              </Button>
              <Button
                variant="icon"
                size="sm"
                aria-label="Maximize window"
                onClick={() => void window.neuroDesktop?.windowControls.toggleMaximize()}
              >
                <Square className="h-3 w-3" />
              </Button>
              <Button
                variant="icon"
                size="sm"
                aria-label="Close window"
                onClick={() => void window.neuroDesktop?.windowControls.close()}
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            </div>
          ) : null}
        </div>
      </div>
    </header>
  );
}
