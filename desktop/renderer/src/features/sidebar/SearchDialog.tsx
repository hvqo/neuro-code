import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Search, CornerDownLeft } from 'lucide-react';
import { useEffect, useState, useRef } from 'react';
import { useServer } from '../../app/ServerContext';
import { useSwitchWorkspace } from '../../app/native';
import { Dialog } from '../../design-system/primitives';
import { useT, translate, type TranslationKey } from '../../i18n';
import { backendThemes, useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { useStreamStore } from '../../stores/streamStore';
import { notifyError, notifyInfo } from '../../stores/toastStore';
import type { SessionDetailResponse, UpdateSettingsRequest } from '../../transport/generated';
import { formatRelativeTime } from './relativeTime';

type Item = { group: string; label: string; hint?: string; run: () => void | Promise<void> };
function matches(query: string, text: string) {
  const value = text.toLowerCase();
  return query
    .toLowerCase()
    .split(/\s+/)
    .every((word) => {
      if (value.includes(word)) return true;
      let i = 0;
      for (const c of value) {
        if (c === '·') i = 0;
        else if (c === word[i]) i++;
        if (i === word.length) return true;
      }
      return i === word.length;
    });
}

export function SearchDialog() {
  const open = useLayoutStore((s) => s.searchOpen);
  const setOpen = useLayoutStore((s) => s.setSearchOpen);
  const t = useT();
  useEffect(() => {
    const onShortcut = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener('keydown', onShortcut);
    return () => window.removeEventListener('keydown', onShortcut);
  }, [setOpen]);
  return (
    <Dialog
      open={open}
      onOpenChange={setOpen}
      title={t('palette.title')}
      description={t('palette.hint')}
      maxWidthClass="neuro-solid max-w-xl"
    >
      {open && <Palette />}
    </Dialog>
  );
}

function Palette() {
  const { client, connection } = useServer();
  const cache = useQueryClient();
  const layout = useLayoutStore();
  const id = layout.activeSessionId;
  const busy = useStreamStore((s) => !!id && s.sessions[id]?.isStreaming);
  const change = useSwitchWorkspace();
  const t = useT();
  const [text, setText] = useState('');
  const [search, setSearch] = useState('');
  const query = text.trim();
  const [cursor, move] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const timer = setTimeout(() => setSearch(query), 130);
    return () => clearTimeout(timer);
  }, [query]);
  const sessions = useQuery({
    queryKey: [...queryKeys.sessions({ query: search }), 'palette'],
    queryFn: () => client!.listSessions({ q: search || undefined, limit: 30 }),
    enabled: !!client,
    retry: false,
  });
  const providers = useQuery({
    queryKey: queryKeys.providers,
    queryFn: () => client!.listProviders(),
    enabled: !!client,
  });
  const items: Item[] = [];
  const add = (
    key: TranslationKey,
    run: Item['run'],
    prefix?: TranslationKey,
    group = 'palette.actions' as TranslationKey,
  ) => {
    const name = (lang: 'en' | 'zh-CN') =>
      (prefix ? translate(lang, prefix) + ' · ' : '') + translate(lang, key);
    if (matches(query, name('en')) || matches(query, name('zh-CN')))
      items.push({ group: t(group), label: name(layout.language), run });
  };
  const update = async (patch: UpdateSettingsRequest) => {
    if (!client) return;
    await cache.cancelQueries({queryKey:queryKeys.settings});
    const settings = await client.updateSettings(patch);
    cache.setQueryData(queryKeys.settings, settings);
    void cache.invalidateQueries({ queryKey: queryKeys.workspace });
  };
  add('nav.newConversation', () => layout.selectSession(null));
  if (client) {
    add('worktree.new', async () => {
      const detail = id
        ? cache.getQueryData<SessionDetailResponse>(queryKeys.sessionDetail(id))
        : undefined;
      const created = await client.createSession({
        execution_mode: 'worktree',
        project_id: detail?.session.project_id,
      });
      layout.selectSession(created.session.id);
      void cache.invalidateQueries({ queryKey: ['sessions'] });
      void cache.invalidateQueries({ queryKey: queryKeys.worktrees });
    });
    if (id && !busy) {
      add('composer.compactNow', async () => {
        const res = await client.compactSession(id);
        void cache.invalidateQueries({ queryKey: queryKeys.sessionDetail(id) });
        notifyInfo(
          t(res.compacted ? 'palette.compacted' : 'palette.skipped'),
          res.reason ?? undefined,
        );
      });
      add('workbench.undo', async () => {
        if (!window.confirm(t('composer.confirmUndo'))) return;
        const res = await client.executeSessionUndo(id);
        if (!res.rolled_back) {
          notifyError(t('composer.undoError'), res.reason ?? undefined);
          return;
        }
        for (const queryKey of [
          queryKeys.diff(id),
          queryKeys.undo(id),
          queryKeys.checkpoints(id),
          queryKeys.worktrees,
          queryKeys.workspace,
          queryKeys.git,
        ])
          void cache.invalidateQueries({ queryKey });
        notifyInfo(t('checkpoint.restored'));
      });
    }
  }
  add('palette.toggleSidebar', () => {
    layout.closeSettings();
    layout.toggleSidebar();
  });
  add('nav.toggleWorkbench', () => {
    layout.closeSettings();
    layout.toggleWorkbench();
  });
  for (const tab of ['diff', 'terminal', 'plan', 'runs', 'trace'] as const)
    add(
      ('workbench.' + tab) as TranslationKey,
      () => {
        layout.closeSettings();
        layout.setWorkbenchTab(tab);
      },
      'workbench.title',
    );
  for (const theme of ['light', 'dark', 'system'] as const)
    add(
      ('settings.appearance.' + theme) as TranslationKey,
      () => update({ theme: backendThemes[theme] }),
      'palette.theme',
    );
  for (const section of ['general', 'appearance', 'providers', 'tools', 'integrations'] as const)
    add(
      ('settings.nav.' + section) as TranslationKey,
      () => layout.openSettings(section),
      'nav.settings',
    );
  if (client) {
    for (const profile of providers.data?.profiles ?? []) {
      const label = profile.name + ' · ' + profile.model;
      if (profile.available && profile.credential_configured && matches(query, label))
        items.push({
          group: t('palette.models'),
          label,
          hint: profile.selected ? '✓' : undefined,
          run: async () => {
            await client.switchActiveProvider({ profile: profile.name });
            void cache.invalidateQueries({ queryKey: queryKeys.providers });
            void cache.invalidateQueries({ queryKey: queryKeys.workspace });
            notifyInfo(t('palette.ok'), label);
          },
        });
    }
    for (const mode of ['normal', 'accept-edits', 'auto'] as const)
      add(
        ('mode.' + mode) as TranslationKey,
        async () => {
          if (mode === 'auto' && !window.confirm(t('palette.confirm'))) return;
          await update({ interaction_mode: mode });
          notifyInfo(t('palette.ok'), t(('mode.' + mode) as TranslationKey));
        },
        'palette.permission',
        'palette.models',
      );
  }
  for (const root of layout.recentWorkspaces) {
    if (matches(query, root))
      items.push({
        group: t('native.recent'),
        label: root,
        hint: connection?.workspace === root ? '✓' : undefined,
        run: () => change(root),
      });
  }
  for (const session of sessions.data?.sessions ?? []) {
    const label = session.title?.trim() || session.snippet?.trim() || t('nav.untitledConversation');
    if (query !== search && !matches(query, label + ' ' + (session.snippet ?? ''))) continue;
    items.push({
      group: t('palette.history'),
      label,
      hint: formatRelativeTime(session.updated_at),
      run: () => layout.selectSession(session.id),
    });
  }
  const active = cursor < items.length ? cursor : 0;
  useEffect(() => {
    list.current?.querySelector('[aria-selected=true]')?.scrollIntoView?.({ block: 'nearest' });
  }, [active, items.length, query]);
  async function choose(item?: Item) {
    if (!item) return;
    layout.setSearchOpen(false);
    try {
      await item.run();
    } catch (error) {
      notifyError(t('palette.failed'), error);
    }
  }
  return (
    <>
      <div className="flex items-center gap-2 rounded-xl bg-[var(--bg-surface-soft)] px-3 py-2">
        <Search size={16} />
        <input
          autoFocus
          role="combobox"
          aria-expanded
          aria-controls="palette-results"
          aria-activedescendant={items.length ? 'command-' + active : undefined}
          aria-label={t('palette.title')}
          placeholder={t('palette.search')}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            move(0);
          }}
          className="w-full bg-transparent text-sm outline-none"
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === 'Escape') {
              e.preventDefault();
              e.stopPropagation();
              layout.setSearchOpen(false);
            }
            if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
              e.preventDefault();
              if (items.length)
                move((active + (e.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length);
            }
            if (e.key === 'Enter') {
              e.preventDefault();
              void choose(items[active]);
            }
          }}
        />
      </div>
      <div
        ref={list}
        role="listbox"
        id="palette-results"
        className="mt-2 max-h-[min(56vh,460px)] overflow-y-auto"
      >
        {items.map((item, i) => (
          <div key={item.group + i}>
            {items[i - 1]?.group !== item.group && (
              <h3 className="px-2 pb-1 pt-3 text-xs font-medium text-[var(--text-muted)]">
                {item.group}
              </h3>
            )}
            <button
              type="button"
              role="option"
              id={'command-' + i}
              tabIndex={-1}
              aria-selected={active === i}
              className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-[13px] aria-selected:bg-[var(--bg-active-nav)]"
              onMouseMove={() => move(i)}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => void choose(item)}
            >
              <span className="min-w-0 flex-1 truncate" title={item.label}>
                {item.label}
              </span>
              {item.hint && <span className="text-xs text-[var(--text-muted)]">{item.hint}</span>}
              {i === active && <CornerDownLeft size={13} />}
            </button>
          </div>
        ))}
        {!items.length && (
          <p className="py-8 text-center text-xs">
            {t(sessions.isFetching || search !== query ? 'search.searching' : 'palette.empty')}
          </p>
        )}
      </div>
    </>
  );
}
