import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import type { DesktopHttpClient } from '../../transport/http';
import type { PromptCommandSchema } from '../../transport/generated';

const actions = {
  new: 'nav.newConversation',
  compact: 'composer.compactNow',
  undo: 'workbench.undo',
  diff: 'workbench.diff',
  terminal: 'workbench.terminal',
  runs: 'workbench.runs',
  settings: 'settings.title',
} as const;
type Action = keyof typeof actions;
type Item = { name: string; detail: string; group: string; action?: Action; template?: string };

export function useSuggestions({
  client,
  sessionId,
  input,
  text,
  setText,
  onUndo,
  onCompact,
  busy,
}: {
  client?: DesktopHttpClient | null;
  sessionId?: string;
  input: RefObject<HTMLTextAreaElement | null>;
  text: string;
  setText: (s: string) => void;
  onUndo?: () => void;
  onCompact: () => void;
  busy: boolean;
}) {
  const t = useT();
  const [cursor, move] = useState<number | null>(null);
  const [index, highlight] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const [files, setFiles] = useState<string[]>([]);
  const [commands, setCommands] = useState<PromptCommandSchema[]>([]);
  const [status, setStatus] = useState<'loading' | 'error' | 'ready'>('ready');
  const prefix = cursor === null ? '' : text.slice(0, cursor);
  const mention = prefix.match(/(?:^|\s)@([^\s@]*)$/);
  const slash = prefix.match(/(?:^|\n)\/([\w.\p{L}-]*)(?:[ \t]+([^\n]*))?$/u);
  const mode = mention ? 'files' : slash ? 'commands' : null;
  const query = mention?.[1] ?? slash?.[1] ?? '';
  const search = mention ? query : '';
  useEffect(() => {
    setFiles([]);
    setCommands([]);
    if (!mode || !client) {
      setStatus('ready');
      return;
    }
    let active = true;
    setStatus('loading');
    const timer = setTimeout(
      async () => {
        try {
          if (mode === 'files') {
            const response = await client.searchFiles(search, sessionId);
            if (active) setFiles(response.files);
          } else {
            const response = await client.getCommands(sessionId);
            if (active) setCommands(response.commands);
          }
          if (active) setStatus('ready');
        } catch {
          if (active) setStatus('error');
        }
      },
      mode === 'files' ? 120 : 0,
    );
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [client, mode, search, sessionId]);

  const items: Item[] = [];
  if (mode === 'files')
    for (const file of files) items.push({ name: file, detail: '', group: t('composer.files') });
  if (mode === 'commands') {
    const matches = (name: string) => name.toLowerCase().startsWith(query.toLowerCase());
    for (const action of Object.keys(actions) as Action[]) {
      if (
        !matches(action) ||
        (!sessionId && ['compact', 'undo'].includes(action)) ||
        (busy && ['compact', 'undo', 'new'].includes(action))
      )
        continue;
      items.push({
        name: '/' + action,
        detail: t(actions[action]),
        group: t('composer.builtin'),
        action,
      });
    }
    for (const cmd of commands)
      if (matches(cmd.name))
        items.push({
          name: '/' + cmd.name,
          detail: cmd.description,
          group: t(cmd.source === 'workspace' ? 'composer.workspace' : 'composer.user'),
          template: cmd.template,
        });
  }
  const current = index < items.length ? index : 0;
  useEffect(() => {
    list.current?.querySelector('[aria-selected=true]')?.scrollIntoView?.({ block: 'nearest' });
  }, [current, mode]);
  function track(el: HTMLTextAreaElement) {
    move(el.selectionStart === el.selectionEnd ? el.selectionStart : null);
    highlight(0);
  }
  function choose(item: Item) {
    if (cursor === null) return;
    const start = mention ? cursor - query.length - 1 : prefix.lastIndexOf('\n') + 1;
    const replacement = mention
      ? '@' + item.name + ' '
      : (item.template ?? '').replaceAll('$ARGUMENTS', () => slash?.[2] ?? '');
    setText(text.slice(0, start) + replacement + text.slice(cursor));
    move(null);
    const layout = useLayoutStore.getState();
    switch (item.action) {
      case 'new':
        layout.selectSession(null);
        break;
      case 'compact':
        onCompact();
        break;
      case 'undo':
        onUndo?.();
        break;
      case 'settings':
        layout.openSettings();
        break;
      case 'diff':
      case 'terminal':
      case 'runs':
        layout.setWorkbenchTab(item.action);
        break;
      default:
        requestAnimationFrame(() => {
          const pos = start + replacement.length;
          input.current?.focus();
          input.current?.setSelectionRange(pos, pos);
        });
    }
  }
  function keyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.nativeEvent.isComposing) return true;
    if (!mode || !['ArrowUp', 'ArrowDown', 'Tab', 'Enter', 'Escape'].includes(event.key))
      return false;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === 'Escape') move(null);
    else if (items.length) {
      if (event.key === 'Enter' || event.key === 'Tab') choose(items[current]!);
      else highlight((current + items.length + (event.key === 'ArrowUp' ? -1 : 1)) % items.length);
    }
    return true;
  }
  const panel = mode ? (
    <div
      ref={list}
      role="listbox"
      aria-label={t(mode === 'files' ? 'composer.files' : 'composer.builtin')}
      className="neuro-acrylic-card absolute inset-x-0 bottom-full z-40 mb-2 max-h-[min(35vh,300px)] overflow-auto rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-1.5 text-[13px] shadow-lg backdrop-blur-xl"
    >
      {items.map((item, i) => (
        <div key={item.group + item.name}>
          {items[i - 1]?.group !== item.group && (
            <div className="px-3 py-1 text-[11px] text-[var(--text-muted)]">{item.group}</div>
          )}
          <button
            type="button"
            role="option"
            aria-selected={current === i}
            tabIndex={-1}
            onMouseDown={(event) => event.preventDefault()}
            onMouseMove={() => highlight(i)}
            onClick={() => choose(item)}
            className="flex w-full items-center gap-3 rounded-xl px-3 py-2 text-left aria-selected:bg-[var(--bg-active-nav)]"
          >
            <span className="truncate font-mono">{item.name}</span>
            <span className="truncate text-xs text-[var(--text-muted)]">{item.detail}</span>
          </button>
        </div>
      ))}
      {(!items.length || status === 'error') && (
        <p className="px-3 py-2 text-xs text-[var(--text-muted)]">
          {t(
            status === 'error'
              ? 'composer.discoveryError'
              : status === 'loading'
                ? 'composer.loading'
                : 'composer.none',
          )}
        </p>
      )}
    </div>
  ) : null;
  return { panel, track, keyDown, close: () => move(null) };
}
