import type { TerminalSummary } from '../../transport/generated';
import { DesktopApiError } from '../../transport/http';
import { useQueryClient, useQuery, useMutation } from '@tanstack/react-query';
import { FitAddon } from '@xterm/addon-fit';
import { Terminal } from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';
import { RotateCw, Plus, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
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

function TerminalPane({ item, active }: { item: TerminalSummary; active: boolean }) {
  const { connection } = useServer();
  const cache = useQueryClient();
  const { terminal_id: id, session_id: sessionId, worktree_id: tree } = item;
  const container = useRef<HTMLDivElement>(null);
  const terminal = useRef<Terminal | null>(null);
  const activate = useRef<() => void>(() => {});
  const theme = useLayoutStore((s) => s.theme);
  const [disconnected, setDisconnected] = useState(false);
  const t = useT();

  useEffect(() => {
    const host = container.current;
    if (!connection || !host) return;
    const term = new Terminal({
      cursorBlink: true,
      fontSize: 13.5,
      lineHeight: 1.4,
      fontFamily:
        "'SF Mono', 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
      theme: xtermThemeFor(useLayoutStore.getState().theme),
    });
    terminal.current = term;
    const addon = new FitAddon();
    term.loadAddon(addon);
    term.open(host);
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refresh = () => {
      if (tree) void cache.invalidateQueries({ queryKey: queryKeys.worktrees });
      if (sessionId) {
        void cache.invalidateQueries({ queryKey: queryKeys.diff(sessionId) });
        void cache.invalidateQueries({ queryKey: queryKeys.checkpoints(sessionId) });
      }
      void cache.invalidateQueries({ queryKey: queryKeys.terminals });
    };
    const socket = new TerminalSocketClient({
      wsBaseUrl: connection.wsBaseUrl,
      token: connection.token,
      terminalId: id,
      onOpen: () => fit(),
      onOutput: (event) => {
        term.write(event.data);
      },
      onExit: () => {
        if (!disposed) refresh();
      },
      onError: (event) =>
        !disposed &&
        notifyError(translate(useLayoutStore.getState().language, 'terminal.error'), event.message),
      onClose: () => {
        if (!disposed) {
          setDisconnected(true);
          refresh();
        }
      },
    });
    function fit() {
      if (disposed || !host?.isConnected || host.clientWidth < 40 || host.clientHeight < 40) return;
      try {
        addon.fit();
        socket.sendResize(term.cols, term.rows);
      } catch {
        /* Wait for the next layout pass. */
      }
    }
    activate.current = () => {
      fit();
      term.focus();
    };
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(fit);
    observer?.observe(host);
    const input = term.onData((data) => {
      if (socket.sendInput(data) && /[\r\n]/.test(data)) {
        clearTimeout(timer);
        timer = setTimeout(refresh, 700);
      }
    });
    const launch = requestAnimationFrame(() => socket.connect());
    return () => {
      disposed = true;
      cancelAnimationFrame(launch);
      clearTimeout(timer);
      observer?.disconnect();
      input.dispose();
      socket.close();
      term.dispose();
      terminal.current = null;
    };
  }, [connection, cache, id, sessionId, tree]);
  useEffect(() => {
    if (terminal.current) terminal.current.options.theme = xtermThemeFor(theme);
  }, [theme]);
  useEffect(() => {
    if (!active) return;
    const frame = requestAnimationFrame(() => activate.current());
    return () => cancelAnimationFrame(frame);
  }, [active, connection]);
  return (
    <div style={{ display: active ? 'flex' : 'none' }} className="min-h-0 min-w-0 flex-1 flex-col">
      {disconnected && item.status === 'running' && (
        <p role="alert" className="px-3 text-xs">
          {t('terminal.disconnected')}
        </p>
      )}
      <div
        className="min-h-0 flex-1 overflow-hidden p-2"
        ref={container}
        onClick={() => terminal.current?.focus()}
      />
    </div>
  );
}

export function TerminalTab({ visible = true }: { visible?: boolean }) {
  const { connection, isSwitchingWorkspace } = useServer();
  const [visited, setVisited] = useState(false);
  useEffect(() => {
    if (visible) setVisited(true);
  }, [visible]);
  if (isSwitchingWorkspace || !connection || (!visited && !visible)) return null;
  return <TerminalTabs key={connection.wsBaseUrl} visible={visible} />;
}

function TerminalTabs({ visible }: { visible: boolean }) {
  const { client } = useServer();
  const session = useActiveSession();
  const sessionId = useLayoutStore((s) => s.activeSessionId);
  const blocked = unavailable(session) || !!(sessionId && !session);
  const cache = useQueryClient();
  const t = useT();
  const [selected, select] = useState<string>();
  const initial = useRef(true);
  const openSettings = useLayoutStore((s) => s.openSettings);
  const query = useQuery({
    queryKey: queryKeys.terminals,
    queryFn: () => client!.getTerminals(),
    enabled: !!client,
    refetchOnMount: 'always',
  });
  const tabs = query.data?.terminals ?? [];
  const current = tabs.find((item) => item.terminal_id === selected) ?? tabs[0];
  const change = useMutation({
    mutationFn: async ({
      remove,
      restart = false,
    }: {
      remove?: TerminalSummary;
      restart?: boolean;
    }) => {
      if (remove) {
        try {
          await client!.deleteTerminal(remove.terminal_id);
        } catch (error) {
          if (!(error instanceof DesktopApiError && error.status === 404)) throw error;
        }
        if (!restart) {
          if (current === remove) {
            const index = tabs.indexOf(remove);
            select((tabs[index + 1] ?? tabs[index - 1])?.terminal_id);
          }
          return;
        }
      }
      const label = t('workbench.terminal');
      let n = 1;
      while (tabs.some((tab) => tab.title === label + ' ' + n)) n++;
      const body = remove
        ? {
            session_id: remove.session_id,
            worktree_id: remove.session_id ? null : remove.worktree_id,
            title: remove.title,
          }
        : { session_id: sessionId, title: label + ' ' + n };
      const result = await client!.createTerminal(body);
      select(result.terminal_id);
    },
    onError: (error, { remove, restart }) => {
      const limit = error instanceof DesktopApiError && error.code === 'terminal_limit';
      notifyError(
        t(
          limit ? 'terminal.limit' : remove && !restart ? 'terminal.error' : 'terminal.failedTitle',
        ),
        limit ? undefined : error,
      );
    },
    onSettled: () => cache.invalidateQueries({ queryKey: queryKeys.terminals }),
  });
  useEffect(() => {
    if (!visible || !initial.current || !query.data || query.isFetching || blocked || !client)
      return;
    initial.current = false;
    if (!query.data.terminals.length) change.mutate({});
  }, [visible, query.data, query.isFetching, blocked, client, change]);
  useEffect(() => {
    if (visible)
      document
        .getElementById('pty-' + current?.terminal_id)
        ?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }, [visible, current?.terminal_id]);

  return (
    <div className="flex h-full min-w-0 flex-col">
      <div className="flex items-center gap-1 border-b border-[var(--border-hairline)] p-1.5">
        <div
          role="tablist"
          aria-label={t('workbench.terminal')}
          className="flex min-w-0 flex-1 gap-1 overflow-x-auto"
        >
          {tabs.map((item) => {
            const running = item.status === 'running';
            const path = item.worktree_branch ?? item.cwd.split(/[\\/]/).pop() ?? item.cwd;
            return (
              <div
                key={item.terminal_id}
                id={'pty-' + item.terminal_id}
                className={
                  'flex shrink-0 items-center gap-1 rounded-xl border px-1 text-xs ' +
                  (item === current
                    ? 'border-[var(--border-hairline)] bg-[var(--bg-surface-soft)]'
                    : 'border-transparent')
                }
              >
                <button
                  role="tab"
                  aria-selected={current === item}
                  title={item.cwd}
                  className="flex items-center gap-1.5 py-1.5 pl-1"
                  onClick={() => select(item.terminal_id)}
                >
                  <span
                    aria-label={t(running ? 'runs.running' : 'terminal.exited')}
                    className={
                      'size-1.5 rounded-full border border-current ' +
                      (running ? 'bg-current' : 'opacity-50')
                    }
                  />
                  <span className="max-w-28 truncate">{item.title}</span>
                  <span className="max-w-20 truncate text-[11px] text-[var(--text-muted)]">
                    {path}
                  </span>
                </button>
                <button
                  className="rounded-full p-1 hover:bg-[var(--bg-hover)]"
                  disabled={change.isPending}
                  aria-label={t('action.close') + ' ' + item.title}
                  onClick={() => change.mutate({ remove: item })}
                >
                  <X size={12} />
                </button>
              </div>
            );
          })}
        </div>
        <Button
          size="sm"
          variant="icon"
          aria-label={t('workbench.newTerminal')}
          title={t('workbench.newTerminal')}
          disabled={!client || blocked || change.isPending || query.isPending}
          onClick={() => {
            initial.current = false;
            change.mutate({});
          }}
        >
          <Plus size={15} />
        </Button>
      </div>
      {blocked && (
        <p className="p-2 text-xs">
          {session
            ? unavailableLabel(t, session.worktree_unavailable_reason)
            : t('terminal.starting')}
        </p>
      )}
      {current && (
        <div className="flex items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3 py-1 text-xs text-[var(--text-secondary)]">
          <span className="truncate" title={current.cwd}>
            {(current.worktree_id
              ? t('worktree.name') + ' (' + (current.worktree_branch ?? 'HEAD') + ')'
              : t('composer.local')) +
              ' · ' +
              current.cwd}
          </span>
          {current.status === 'exited' && (
            <span className="shrink-0">
              {t('terminal.exited')} ({current.exit_code ?? '—'})
            </span>
          )}
          <Button
            variant="ghost"
            size="sm"
            disabled={change.isPending}
            onClick={() => change.mutate({ remove: current, restart: true })}
          >
            <RotateCw size={13} />
            {t('terminal.restart')}
          </Button>
        </div>
      )}
      {query.isError && <Button onClick={() => void query.refetch()}>{t('action.retry')}</Button>}
      {!current && !blocked && !query.isError && (
        <p className="p-4 text-center text-xs text-[var(--text-muted)]">
          {t(query.isPending || change.isPending ? 'terminal.starting' : 'terminal.empty')}
        </p>
      )}
      {change.error && /sandbox|provenance/i.test(change.error.message) && (
        <div className="m-3 rounded-xl border border-[var(--border-hairline)] p-3 text-xs">
          {t('terminal.sandboxHint')}
          <Button onClick={() => openSettings('general')}>{t('action.openSettings')}</Button>
        </div>
      )}
      {tabs.map((item) => (
        <TerminalPane key={item.terminal_id} item={item} active={visible && item === current} />
      ))}
    </div>
  );
}
