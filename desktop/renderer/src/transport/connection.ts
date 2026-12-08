import type { DesktopServerConnection } from '../../../electron/bridge';

export async function resolveServerConnection(): Promise<DesktopServerConnection> {
  if (typeof window !== 'undefined' && window.neuroDesktop) {
    return window.neuroDesktop.getServerConnection();
  }

  // Browser dev mode: ask Vite's dev middleware for the live local sidecar handshake.
  if (typeof window !== 'undefined') {
    try {
      const resp = await fetch('/__neuro_dev_connection.json', { cache: 'no-store' });
      if (resp.ok) {
        const data = (await resp.json()) as Partial<DesktopServerConnection>;
        if (typeof data.token === 'string' && data.token.trim()) {
          const originWs = window.location.origin.replace(/^http/i, 'ws');
          return {
            baseUrl: typeof data.baseUrl === 'string' ? data.baseUrl.replace(/\/+$/, '') : '',
            wsBaseUrl:
              typeof data.wsBaseUrl === 'string' && data.wsBaseUrl
                ? data.wsBaseUrl.replace(/\/+$/, '')
                : originWs,
            token: data.token,
            workspace: typeof data.workspace === 'string' ? data.workspace : '.',
            platform: (data.platform as NodeJS.Platform) ?? 'linux',
          };
        }
      }
    } catch {
      // Fall through to explicit env fallback below.
    }
  }

  const envBase = (import.meta.env.VITE_NEURO_SERVER_URL as string | undefined)?.replace(
    /\/+$/,
    '',
  );
  const envToken = (import.meta.env.VITE_NEURO_SERVER_TOKEN as string | undefined)?.trim() || '';
  if (envBase && envToken) {
    return {
      baseUrl: envBase,
      wsBaseUrl: envBase.replace(/^http/i, 'ws'),
      token: envToken,
      workspace: '.',
      platform: 'linux',
    };
  }

  throw new Error(
    'Unable to connect to local Neuro Code backend. Launch via `npm run dev` inside desktop/ so the local Python server is started automatically.',
  );
}
