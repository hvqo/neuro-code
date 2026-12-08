import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, RefreshCw, SlidersHorizontal, WifiOff } from 'lucide-react';
import { Button } from '../design-system/primitives';
import { useT } from '../i18n';
import { useLayoutStore } from '../stores/layoutStore';
import { queryKeys } from '../stores/queryClient';
import { useServer } from './ServerContext';

export function ConnectionBanner() {
  const { client, connectionState, bootError, retryConnection } = useServer();
  const openSettings = useLayoutStore((s) => s.openSettings);
  const activeView = useLayoutStore((s) => s.activeView);
  const t = useT();

  const providersQuery = useQuery({
    queryKey: queryKeys.providers,
    queryFn: async () => {
      if (!client) return null;
      return client.listProviders();
    },
    enabled: Boolean(client) && connectionState === 'connected',
  });

  if (connectionState === 'error') {
    return (
      <div
        role="alert"
        className="mx-4 mt-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2 text-[13px]"
        style={{
          borderColor: 'var(--border-subtle)',
          backgroundColor: 'var(--bg-surface-subtle)',
        }}
      >
        <div className="flex min-w-0 items-center gap-2">
          <WifiOff className="h-4 w-4 shrink-0" />
          <span className="font-medium">{t('banner.disconnected')}</span>
          {bootError ? (
            <span className="truncate" style={{ color: 'var(--text-secondary)' }}>
              — {bootError}
            </span>
          ) : null}
        </div>
        <Button variant="primary" size="sm" onClick={() => void retryConnection()}>
          <RefreshCw className="h-3.5 w-3.5" />
          {t('action.retry')}
        </Button>
      </div>
    );
  }

  if (connectionState === 'connecting') {
    return (
      <div
        role="status"
        className="mx-4 mt-2 flex items-center gap-2 rounded-xl border px-3.5 py-2 text-[13px]"
        style={{
          borderColor: 'var(--border-hairline)',
          backgroundColor: 'var(--bg-surface-subtle)',
          color: 'var(--text-secondary)',
        }}
      >
        <RefreshCw className="h-3.5 w-3.5 animate-spin" />
        <span>{t('banner.connecting')}</span>
      </div>
    );
  }

  const providers = providersQuery.data?.profiles ?? [];
  const hasReadyProvider = providers.some((p) => p.available && p.credential_configured);

  if (
    providersQuery.isSuccess &&
    !hasReadyProvider &&
    activeView !== 'settings'
  ) {
    return (
      <div
        role="status"
        className="mx-4 mt-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2 text-[13px]"
        style={{
          borderColor: 'var(--border-hairline)',
          backgroundColor: 'var(--bg-surface-subtle)',
        }}
      >
        <div className="flex min-w-0 items-center gap-2">
          <AlertTriangle className="h-4 w-4 shrink-0" style={{ color: 'var(--text-secondary)' }} />
          <span style={{ color: 'var(--text-primary)' }}>{t('banner.noProvider')}</span>
        </div>
        <Button variant="primary" size="sm" onClick={() => openSettings('providers')}>
          <SlidersHorizontal className="h-3.5 w-3.5" />
          {t('banner.configureProvider')}
        </Button>
      </div>
    );
  }

  return null;
}
