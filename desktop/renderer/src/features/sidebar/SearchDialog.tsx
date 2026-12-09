import { useQuery } from '@tanstack/react-query';
import { MessageSquare, Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useServer } from '../../app/ServerContext';
import { Dialog } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { formatRelativeTime } from './relativeTime';

export function SearchDialog() {
  const { client } = useServer();
  const open = useLayoutStore((s) => s.searchOpen);
  const setOpen = useLayoutStore((s) => s.setSearchOpen);
  const selectSession = useLayoutStore((s) => s.selectSession);
  const t = useT();
  const [query, setQuery] = useState('');

  useEffect(() => {
    if (!open) setQuery('');
  }, [open]);

  const searchQuery = useQuery({
    queryKey: queryKeys.sessions({ query }),
    queryFn: async () => {
      if (!client) return { sessions: [], total: 0 };
      return client.listSessions({ q: query.trim() || undefined, limit: 30 });
    },
    enabled: open && Boolean(client),
  });

  const sessions = searchQuery.data?.sessions ?? [];

  return (
    <Dialog
      open={open}
      onOpenChange={setOpen}
      title={t('search.title')}
      description={t('search.desc')}
      maxWidthClass="max-w-xl"
    >
      <div
        className="flex items-center gap-2 rounded-xl px-3 py-2"
        style={{ backgroundColor: 'var(--bg-surface-soft)' }}
      >
        <Search className="h-4 w-4 shrink-0" style={{ color: 'var(--text-muted)' }} />
        <input
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t('search.placeholder')}
          className="w-full bg-transparent text-[14px] outline-none placeholder:text-[var(--text-muted)]"
        />
      </div>

      <div className="mt-3 max-h-[340px] space-y-1 overflow-y-auto">
        {searchQuery.isLoading ? (
          <p className="py-8 text-center text-[13px]" style={{ color: 'var(--text-muted)' }}>
            {t('search.searching')}
          </p>
        ) : sessions.length === 0 ? (
          <p className="py-8 text-center text-[13px]" style={{ color: 'var(--text-muted)' }}>
            {t('search.empty')}
          </p>
        ) : (
          sessions.map((session) => (
            <button
              key={session.id}
              type="button"
              onClick={() => {
                selectSession(session.id);
                setOpen(false);
              }}
              className="flex w-full cursor-pointer items-start justify-between gap-3 rounded-xl px-3 py-2.5 text-left transition-colors hover:bg-[var(--bg-hover)]"
            >
              <div className="flex min-w-0 items-start gap-2.5">
                <MessageSquare
                  className="mt-0.5 h-4 w-4 shrink-0"
                  style={{ color: 'var(--text-muted)' }}
                />
                <div className="min-w-0">
                  <div className="truncate text-[14px] font-medium">
                    {session.title?.trim() ||
                      session.snippet?.trim() ||
                      `Conversation ${session.id.slice(0, 8)}`}
                  </div>
                  {session.snippet && session.title ? (
                    <div
                      className="mt-0.5 line-clamp-2 text-[12.5px]"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      {session.snippet}
                    </div>
                  ) : (
                    <div
                      className="mt-0.5 truncate font-mono text-[12px]"
                      style={{ color: 'var(--text-muted)' }}
                    >
                      {session.provider} · {session.model}
                    </div>
                  )}
                </div>
              </div>
              <span
                className="tabular-nums shrink-0 text-[12px]"
                style={{ color: 'var(--text-muted)' }}
              >
                {formatRelativeTime(session.updated_at)}
              </span>
            </button>
          ))
        )}
      </div>
    </Dialog>
  );
}
