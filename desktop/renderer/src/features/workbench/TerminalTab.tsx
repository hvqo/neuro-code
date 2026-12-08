import { FitAddon } from '@xterm/addon-fit';
import { Terminal } from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';
import { RotateCw } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useServer } from '../../app/ServerContext';
import { Button } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { type DesktopTheme, useLayoutStore } from '../../stores/layoutStore';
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
  const theme = useLayoutStore((s) => s.theme);
  const t = useT();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const termRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const socketRef = useRef<TerminalSocketClient | null>(null);

  const [status, setStatus] = useState<'connecting' | 'connected' | 'exited' | 'error'>('connecting');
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
    if (!client || !connection || !containerRef.current) return;
    let disposed = false;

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

    const cols = Math.max(20, term.cols || 80);
    const rows = Math.max(5, term.rows || 24);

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

    client
      .createTerminal({ columns: cols, rows })
      .then((created) => {
        if (disposed) return;
        const sock = new TerminalSocketClient({
          wsBaseUrl: connection.wsBaseUrl,
          token: connection.token,
          terminalId: created.terminal_id,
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
            notifyError('Terminal error', event.message);
          },
          onClose: () => {
            if (!disposed) {
              setStatus((prev) => (prev === 'connected' ? 'exited' : prev));
            }
          },
        });
        socketRef.current = sock;
        sock.connect();
        setStatus('connected');
        requestAnimationFrame(() => {
          safeFit();
          if (!disposed) term.focus();
        });
        dataDisposable = term.onData((data) => {
          sock.sendInput(data);
        });
      })
      .catch((error: unknown) => {
        if (disposed) return;
        setStatus('error');
        const msg = error instanceof Error ? error.message : 'Unable to start terminal session';
        setErrorMsg(msg);
        term.writeln(`[terminal unavailable: ${msg}]`);
        notifyError('Failed to start terminal', error);
      });

    return () => {
      disposed = true;
      cancelAnimationFrame(initialFitFrame);
      if (resizeFrame !== null) cancelAnimationFrame(resizeFrame);
      resizeObserver?.disconnect();
      dataDisposable?.dispose();
      socketRef.current?.close();
      socketRef.current = null;
      term.dispose();
      termRef.current = null;
      fitRef.current = null;
    };
  }, [client, connection, instanceKey]);

  return (
    <div className="flex h-full flex-col">
      <div
        className="flex items-center justify-between border-b px-3.5 py-2"
        style={{ borderColor: 'var(--border-hairline)' }}
      >
        <span className="text-[13px]" style={{ color: 'var(--text-secondary)' }}>
          {status === 'connected'
            ? 'Interactive shell'
            : status === 'connecting'
              ? 'Starting terminal…'
              : status === 'exited'
                ? `Exited${exitCode !== null ? ` (${exitCode})` : ''}`
                : errorMsg || 'Terminal error'}
        </span>
        <Button variant="ghost" size="sm" onClick={restartTerminal}>
          <RotateCw className="h-3.5 w-3.5" />
          {t('workbench.newTerminal')}
        </Button>
      </div>
      <div
        ref={containerRef}
        onClick={() => termRef.current?.focus()}
        className="min-h-0 flex-1 overflow-hidden p-2"
      />
    </div>
  );
}
