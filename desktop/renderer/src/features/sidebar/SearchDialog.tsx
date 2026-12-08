import { useQuery } from '@tanstack/react-query';
import { MessageSquare, Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useServer } from '../../app/ServerContext';
import { Dialog } from '../../design-system/primitives';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { formatRelativeTime } from './relativeTime';

export function SearchDialog() {
  const { client } = useServer();
  const open = useLayoutStore((s) => s.searchOpen);
  const setOpen = useLayoutStore((s) => s.setSearchOpen);
  const selectSession = useLayoutStore((s) => s.selectSession);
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
      title="Search Conversations"
      description="Full-text search across session titles and messages"
      maxWidthClass="max-w-xl"
    >
      <div
        className="flex items-center gap-2 rounded-xl px-3 py-2"
        style={{
          backgroundColor: 'var(--bg-surface-soft)',
        }}
      >
        <Search className="h-4 w-4 shrink-0" style={{ color: 'var(--text-muted)' }} />
        <input
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search conversations…"
          className="w-full bg-transparent text-sm outline-none placeholder:text-[var(--text-muted)]"
        />
      </div>

      <div className="mt-3 max-h-[340px] space-y-1 overflow-y-auto">
        {searchQuery.isLoading ? (
          <p className="py-8 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
            Searching…
          </p>
        ) : sessions.length === 0 ? (
          <p className="py-8 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
            No matching conversations.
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
                  className="mt-0.5 h-3.5 w-3.5 shrink-0"
                  style={{ color: 'var(--text-muted)' }}
                />
                <div className="min-w-0">
                  <div className="truncate text-[13px] font-medium">
                    {session.snippet?.trim() || `Conversation ${session.id.slice(0, 8)}`}
                  </div>
                  <div
                    className="mt-0.5 truncate text-[11px]"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    {session.provider} · {session.model}
                  </div>
                </div>
              </div>
              <span
                className="tabular-nums shrink-0 text-[11px]"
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
