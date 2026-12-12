import { useQueryClient } from '@tanstack/react-query';
import { FitAddon } from '@xterm/addon-fit';
import { Terminal } from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';
import { RotateCw, Settings } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { unavailable, unavailableLabel, useActiveSession } from '../worktrees';
import { useServer } from '../../app/ServerContext';
import { Button } from '../../design-system/primitives';
import { translate, useT } from '../../i18n';
import { type DesktopTheme, useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { notifyError } from '../../stores/toastStore';
import { TerminalSocketClient } from '../../transport/ws';

function xtermThemeFor(theme: DesktopTheme) {
  if (theme === 'dark') {
    return {
      background: '#141416',
      foreground: '#F5F5F7',
      cursor: '#FFFFFF',
      selectionBackground: '#313137',
      black: '#141416',
      brightBlack: '#6F7078',
      white: '#E4E4E7',
      brightWhite: '#FFFFFF',
    };
  }
  return {
    background: '#FFFFFF',
    foreground: '#111111',
    cursor: '#111111',
    selectionBackground: '#E2E4E8',
    black: '#111111',
    brightBlack: '#555860',
    white: '#F3F4F6',
    brightWhite: '#FFFFFF',
  };
}

export function TerminalTab() {
  const { client, connection } = useServer();
  const session = useActiveSession();
  const worktreeId = session?.worktree_id;
  const cache = useQueryClient();
  const sessionId = useLayoutStore((s) => s.activeSessionId);
  const blocked = unavailable(session) || Boolean(sessionId && !session);
  const theme = useLayoutStore((s) => s.theme);
  const openSettings = useLayoutStore((s) => s.openSettings);
  const t = useT();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const termRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const socketRef = useRef<TerminalSocketClient | null>(null);

  const [status, setStatus] = useState<'connecting' | 'connected' | 'exited' | 'error'>(
    'connecting',
  );
  const [exitCode, setExitCode] = useState<number | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [instanceKey, setInstanceKey] = useState(0);

  useEffect(() => {
    if (termRef.current) {
      termRef.current.options.theme = xtermThemeFor(theme);
    }
  }, [theme]);

  const restartTerminal = useCallback(() => {
    setInstanceKey((k) => k + 1);
  }, []);

  useEffect(() => {
    if (blocked || !client || !connection || !containerRef.current) return;
    let disposed = false;
    let refreshTimer: ReturnType<typeof setTimeout> | undefined;
    const refreshCheckout = () => {
      if (!worktreeId || !sessionId) return;
      void cache.invalidateQueries({ queryKey: queryKeys.worktrees });
      void cache.invalidateQueries({ queryKey: queryKeys.diff(sessionId) });
    };

    const container = containerRef.current;
    const term = new Terminal({
      cursorBlink: true,
      fontSize: 13.5,
      lineHeight: 1.4,
      fontFamily:
        "'SF Mono', 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
      theme: xtermThemeFor(useLayoutStore.getState().theme),
    });
    const fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    term.open(container);
    termRef.current = term;
    fitRef.current = fitAddon;

    const safeFit = () => {
      if (disposed || !container.isConnected) return;
      if (container.clientWidth < 40 || container.clientHeight < 40) return;
      try {
        fitAddon.fit();
        if (socketRef.current && term.cols > 0 && term.rows > 0) {
          socketRef.current.sendResize(term.cols, term.rows);
        }
      } catch {
        // Ignore transient xterm render-service layout races.
      }
    };
    const initialFitFrame = requestAnimationFrame(safeFit);

    setStatus('connecting');
    setExitCode(null);
    setErrorMsg(null);

    let dataDisposable: { dispose(): void } | null = null;
    let resizeFrame: number | null = null;
    const resizeObserver =
      typeof ResizeObserver !== 'undefined'
        ? new ResizeObserver(() => {
            if (resizeFrame !== null) cancelAnimationFrame(resizeFrame);
            resizeFrame = requestAnimationFrame(safeFit);
          })
        : null;
    resizeObserver?.observe(container);

    // Defer creation by one animation frame so React StrictMode's immediate
    // dev unmount/remount cycle never spawns duplicate PTY processes or toasts.
    const launchFrame = requestAnimationFrame(() => {
      if (disposed) return;
      safeFit();
      const cols = Math.max(20, term.cols || 80);
      const rows = Math.max(5, term.rows || 24);

      client
        .createTerminal({ columns: cols, rows, session_id: sessionId })
        .then((created) => {
          const sock = new TerminalSocketClient({
            wsBaseUrl: connection.wsBaseUrl,
            token: connection.token,
            terminalId: created.terminal_id,
            // If the session switched before the POST completed, attach once to release the PTY.
            webSocketFactory: (url) => {
              const ws = new WebSocket(url);
              ws.addEventListener(
                'open',
                () => {
                  if (disposed) sock.close();
                },
                { once: true },
              );
              return ws;
            },
            onOutput: (event) => {
              term.write(event.data);
            },
            onExit: (event) => {
              setStatus('exited');
              setExitCode(event.exit_code ?? null);
              term.writeln(`\r\n[process exited: ${event.exit_code ?? 'unknown'}]`);
            },
            onError: (event) => {
              setErrorMsg(event.message);
              const lang = useLayoutStore.getState().language;
              notifyError(translate(lang, 'terminal.error'), event.message);
            },
            onClose: () => {
              if (!disposed) {
                setStatus((prev) => (prev === 'connected' ? 'exited' : prev));
              }
            },
          });
          sock.connect();
          if (disposed) return;
          socketRef.current = sock;
          setStatus('connected');
          requestAnimationFrame(() => {
            safeFit();
            if (!disposed) term.focus();
          });
          dataDisposable = term.onData((data) => {
            if (sock.sendInput(data) && worktreeId && /[\r\n]/.test(data)) {
              // Refresh after a terminal command without polling Git on every keystroke.
              clearTimeout(refreshTimer);
              refreshTimer = setTimeout(refreshCheckout, 750);
            }
          });
        })
        .catch((error: unknown) => {
          if (disposed) return;
          setStatus('error');
          const msg = error instanceof Error ? error.message : 'Unable to start terminal session';
          setErrorMsg(msg);
          term.writeln(`[terminal unavailable: ${msg}]`);
          const lang = useLayoutStore.getState().language;
          const isSandbox = /sandbox|provenance/i.test(msg);
          notifyError(
            translate(lang, 'terminal.failedTitle'),
            msg,
            isSandbox
              ? {
                  label: translate(lang, 'action.openSettings'),
                  onClick: () => useLayoutStore.getState().openSettings('general'),
                }
              : undefined,
          );
        });
    });

    return () => {
      disposed = true;
      if (refreshTimer) clearTimeout(refreshTimer);
      cancelAnimationFrame(initialFitFrame);
      cancelAnimationFrame(launchFrame);
      if (resizeFrame !== null) cancelAnimationFrame(resizeFrame);
      resizeObserver?.disconnect();
      dataDisposable?.dispose();
      socketRef.current?.close();
      socketRef.current = null;
      term.dispose();
      termRef.current = null;
      fitRef.current = null;
    };
  }, [client, connection, instanceKey, sessionId, blocked, worktreeId, cache]);

  const isSandboxError = Boolean(errorMsg && /sandbox|provenance/i.test(errorMsg));

  return (
    <div className="flex h-full flex-col">
      <div
        className="truncate border-b border-[var(--border-hairline)] px-3.5 py-2 text-xs text-[var(--text-secondary)]"
        title={session?.cwd ?? connection?.workspace}
      >
        {sessionId && !session
          ? t('terminal.starting')
          : (session?.worktree_id
              ? t('worktree.name') + ' (' + (session.worktree_branch ?? 'HEAD') + ')'
              : t('composer.local')) +
            ' · ' +
            (session?.cwd ?? connection?.workspace ?? '')}
      </div>
      <div
        className="flex items-center justify-between gap-2 border-b px-3.5 py-2"
        style={{ borderColor: 'var(--border-hairline)' }}
      >
        <span className="truncate text-[13px]" style={{ color: 'var(--text-secondary)' }}>
          {blocked
            ? session
              ? unavailableLabel(t, session.worktree_unavailable_reason)
              : t('terminal.starting')
            : status === 'connected'
              ? t('terminal.connected')
              : status === 'connecting'
                ? t('terminal.starting')
                : status === 'exited'
                  ? `${t('terminal.exited')}${exitCode !== null ? ` (${exitCode})` : ''}`
                  : errorMsg || t('terminal.error')}
        </span>
        <Button variant="ghost" size="sm" disabled={blocked} onClick={restartTerminal}>
          <RotateCw className="h-3.5 w-3.5" />
          {t('workbench.newTerminal')}
        </Button>
      </div>
      {status === 'error' && isSandboxError ? (
        <div
          className="mx-3 mt-3 space-y-2 rounded-xl border p-3 text-[12.5px]"
          style={{
            borderColor: 'var(--border-subtle)',
            backgroundColor: 'var(--bg-surface-subtle)',
            color: 'var(--text-secondary)',
          }}
        >
          <p className="leading-relaxed">{t('terminal.sandboxHint')}</p>
          <div className="flex items-center gap-2">
            <Button variant="secondary" size="sm" onClick={() => openSettings('general')}>
              <Settings className="h-3.5 w-3.5" />
              {t('action.openSettings')}
            </Button>
            <Button variant="ghost" size="sm" onClick={restartTerminal}>
              {t('action.retry')}
            </Button>
          </div>
        </div>
      ) : null}
      <div
        ref={containerRef}
        onClick={() => termRef.current?.focus()}
        className="min-h-0 flex-1 overflow-hidden p-2"
      />
    </div>
  );
}
