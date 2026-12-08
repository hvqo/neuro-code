import { QueryClientProvider } from '@tanstack/react-query';
import { useEffect } from 'react';
import { TooltipProvider } from '../design-system/primitives';
import { ConversationPane } from '../features/conversation/ConversationPane';
import { ExtensionsDialog } from '../features/sidebar/ExtensionsDialog';
import { SearchDialog } from '../features/sidebar/SearchDialog';
import { SettingsDialog } from '../features/sidebar/SettingsDialog';
import { Sidebar } from '../features/sidebar/Sidebar';
import { WorkbenchDrawer } from '../features/workbench/WorkbenchDrawer';
import { useLayoutStore } from '../stores/layoutStore';
import { queryClient } from '../stores/queryClient';
import { ServerProvider, useServer } from './ServerContext';

function DesktopShell() {
  const { bootError } = useServer();
  const setSearchOpen = useLayoutStore((s) => s.setSearchOpen);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setSearchOpen(true);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [setSearchOpen]);

  if (bootError) {
    return (
      <main
        className="flex h-full w-full items-center justify-center p-6"
        style={{ backgroundColor: 'var(--bg-chrome)', color: 'var(--text-primary)' }}
      >
        <div
          className="max-w-md rounded-[20px] p-6 text-center"
          style={{
            backgroundColor: 'var(--bg-canvas)',
            boxShadow: 'var(--shadow-canvas)',
          }}
        >
          <h1 className="text-base font-semibold">Unable to connect to Neuro Code</h1>
          <p className="mt-2 text-xs" style={{ color: 'var(--text-secondary)' }}>
            {bootError}
          </p>
        </div>
      </main>
    );
  }

  return (
    <div
      className="flex h-full w-full overflow-hidden"
      style={{ backgroundColor: 'var(--bg-chrome)' }}
    >
      <Sidebar />
      <main className="flex min-w-0 flex-1 gap-2 p-2">
        <ConversationPane />
        <WorkbenchDrawer />
      </main>

      <SearchDialog />
      <SettingsDialog />
      <ExtensionsDialog />
    </div>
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
