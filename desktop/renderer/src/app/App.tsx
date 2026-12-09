import { QueryClientProvider, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { ToastViewport } from '../design-system/ToastViewport';
import { PanelResizeHandle, TooltipProvider } from '../design-system/primitives';
import { ConversationPane } from '../features/conversation/ConversationPane';
import { SettingsView } from '../features/settings/SettingsView';
import { ExtensionsDialog } from '../features/sidebar/ExtensionsDialog';
import { SearchDialog } from '../features/sidebar/SearchDialog';
import { Sidebar } from '../features/sidebar/Sidebar';
import { WorkbenchDrawer } from '../features/workbench/WorkbenchDrawer';
import {
  MIN_SIDEBAR_WIDTH,
  MIN_WORKBENCH_WIDTH,
  getMaxSidebarWidth,
  getMaxWorkbenchWidth,
  useLayoutStore,
} from '../stores/layoutStore';
import { queryClient } from '../stores/queryClient';
import { notifyError } from '../stores/toastStore';
import { ServerProvider, useServer } from './ServerContext';
import { TitleBar } from './TitleBar';

function DesktopShell() {
  const { client } = useServer();
  const qc = useQueryClient();
  const activeView = useLayoutStore((s) => s.activeView);
  const setSearchOpen = useLayoutStore((s) => s.setSearchOpen);
  const openSettings = useLayoutStore((s) => s.openSettings);
  const closeSettings = useLayoutStore((s) => s.closeSettings);
  const toggleSidebar = useLayoutStore((s) => s.toggleSidebar);
  const toggleWorkbench = useLayoutStore((s) => s.toggleWorkbench);
  const selectSession = useLayoutStore((s) => s.selectSession);
  const sidebarOpen = useLayoutStore((s) => s.sidebarOpen);
  const sidebarWidth = useLayoutStore((s) => s.sidebarWidth);
  const setSidebarWidth = useLayoutStore((s) => s.setSidebarWidth);
  const resetSidebarWidth = useLayoutStore((s) => s.resetSidebarWidth);
  const workbenchOpen = useLayoutStore((s) => s.workbenchOpen);
  const workbenchWidth = useLayoutStore((s) => s.workbenchWidth);
  const setWorkbenchWidth = useLayoutStore((s) => s.setWorkbenchWidth);
  const resetWorkbenchWidth = useLayoutStore((s) => s.resetWorkbenchWidth);
  const reconcilePanelWidthsForViewport = useLayoutStore((s) => s.reconcilePanelWidthsForViewport);
  const language = useLayoutStore((s) => s.language);

  const [viewportWidth, setViewportWidth] = useState(() =>
    typeof window !== 'undefined' && window.innerWidth > 0 ? window.innerWidth : 1440,
  );

  useEffect(() => {
    const onResize = () => {
      const nextWidth = window.innerWidth;
      setViewportWidth(nextWidth);
      reconcilePanelWidthsForViewport(nextWidth);
    };
    onResize();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [reconcilePanelWidthsForViewport]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const mod = event.metaKey || event.ctrlKey;
      const key = event.key.toLowerCase();

      if (mod && key === 'k') {
        event.preventDefault();
        setSearchOpen(true);
      } else if (mod && key === ',') {
        event.preventDefault();
        if (useLayoutStore.getState().activeView === 'settings') {
          closeSettings();
        } else {
          openSettings();
        }
      } else if (mod && key === 'b') {
        event.preventDefault();
        toggleSidebar();
      } else if (mod && key === 'j') {
        event.preventDefault();
        toggleWorkbench();
      } else if (mod && key === 'n') {
        event.preventDefault();
        if (!client) {
          notifyError('Cannot create conversation', 'Backend is not connected.');
          return;
        }
        void client
          .createSession({})
          .then((created) => {
            void qc.invalidateQueries({ queryKey: ['sessions'] });
            selectSession(created.session.id);
          })
          .catch((error) => notifyError('Failed to create conversation', error));
      } else if (key === 'escape' && useLayoutStore.getState().activeView === 'settings') {
        closeSettings();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [client, closeSettings, openSettings, qc, selectSession, setSearchOpen, toggleSidebar, toggleWorkbench]);

  return (
    <>
      {activeView === 'settings' ? (
        <SettingsView />
      ) : (
        <div className="neuro-shell-bg flex h-full w-full flex-col overflow-hidden">
          <TitleBar />
          <div className="flex min-h-0 flex-1 overflow-hidden">
            <Sidebar />
            {sidebarOpen ? (
              <PanelResizeHandle
                side="left"
                ariaLabel={language === 'zh-CN' ? '调整左侧栏宽度' : 'Resize sidebar'}
                value={sidebarWidth}
                min={MIN_SIDEBAR_WIDTH}
                max={getMaxSidebarWidth(viewportWidth, workbenchOpen, workbenchWidth)}
                onResize={(next) => setSidebarWidth(next, viewportWidth)}
                onReset={resetSidebarWidth}
              />
            ) : null}
            <main className="flex min-w-0 flex-1 overflow-hidden">
              <ConversationPane />
              {workbenchOpen ? (
                <PanelResizeHandle
                  side="right"
                  ariaLabel={language === 'zh-CN' ? '调整右侧工作台宽度' : 'Resize workbench'}
                  value={workbenchWidth}
                  min={MIN_WORKBENCH_WIDTH}
                  max={getMaxWorkbenchWidth(viewportWidth, sidebarOpen, sidebarWidth)}
                  onResize={(next) => setWorkbenchWidth(next, viewportWidth)}
                  onReset={resetWorkbenchWidth}
                />
              ) : null}
              <WorkbenchDrawer />
            </main>
          </div>
        </div>
      )}

      <SearchDialog />
      <ExtensionsDialog />
      <ToastViewport />
    </>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <ServerProvider>
          <DesktopShell />
        </ServerProvider>
      </TooltipProvider>
    </QueryClientProvider>
  );
}
