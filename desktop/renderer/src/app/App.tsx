import { QueryClientProvider, useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import { ToastViewport } from '../design-system/ToastViewport';
import { TooltipProvider } from '../design-system/primitives';
import { ConversationPane } from '../features/conversation/ConversationPane';
import { SettingsView } from '../features/settings/SettingsView';
import { ExtensionsDialog } from '../features/sidebar/ExtensionsDialog';
import { SearchDialog } from '../features/sidebar/SearchDialog';
import { Sidebar } from '../features/sidebar/Sidebar';
import { WorkbenchDrawer } from '../features/workbench/WorkbenchDrawer';
import { useLayoutStore } from '../stores/layoutStore';
import { queryClient } from '../stores/queryClient';
import { notifyError } from '../stores/toastStore';
import { ServerProvider, useServer } from './ServerContext';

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
        <div
          className="flex h-full w-full overflow-hidden"
          style={{ backgroundColor: 'var(--bg-chrome)' }}
        >
          <Sidebar />
          <main className="flex min-w-0 flex-1 gap-2 p-2">
            <ConversationPane />
            <WorkbenchDrawer />
          </main>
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
