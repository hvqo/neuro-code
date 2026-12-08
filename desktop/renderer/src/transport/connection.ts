import type { DesktopServerConnection } from '../../../electron/bridge';

export async function resolveServerConnection(): Promise<DesktopServerConnection> {
  if (typeof window !== 'undefined' && window.neuroDesktop) {
    return window.neuroDesktop.getServerConnection();
  }

  // Fallback for standalone browser development against a locally started server.
  const baseUrl =
    (import.meta.env.VITE_NEURO_SERVER_URL as string | undefined)?.replace(/\/+$/, '') ||
    'http://127.0.0.1:8765';
  const wsBaseUrl = baseUrl.replace(/^http/i, 'ws');
  const token = (import.meta.env.VITE_NEURO_SERVER_TOKEN as string | undefined) || '';

  return {
    baseUrl,
    wsBaseUrl,
    token,
    workspace: '.',
    platform: 'linux',
  };
}
