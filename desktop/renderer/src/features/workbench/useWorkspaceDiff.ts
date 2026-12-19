import { useQuery } from '@tanstack/react-query';
import { useServer } from '../../app/ServerContext';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { unavailable } from '../worktrees';
import type { SessionSummarySchema } from '../../transport/generated';
import { parseDiff, filePath } from './parseDiff';

export function useWorkspaceDiff(session: SessionSummarySchema | undefined, baseline: boolean) {
  const { client } = useServer();
  const activeSessionId = useLayoutStore((s) => s.activeSessionId);
  return useQuery({
    queryKey: activeSessionId
      ? [...queryKeys.diff(activeSessionId), baseline ? 'baseline' : 'working']
      : queryKeys.git,
    queryFn: async () => {
      if (!client) return null;
      if (activeSessionId) {
        return baseline
          ? client.getSessionDiff(activeSessionId, 'baseline')
          : client.getSessionDiff(activeSessionId);
      }
      const git = await client.getWorkspaceGit('all');
      const combined = [git.staged_diff?.text, git.unstaged_diff?.text].filter(Boolean).join('\n');
      const entries = (git.status?.entries ?? []).map((entry) => ({
        path: entry.path,
        status:
          entry.kind === 'untracked' || entry.xy.includes('A')
            ? ('created' as const)
            : entry.xy.includes('D')
              ? ('deleted' as const)
              : ('modified' as const),
        additions: 0,
        deletions: 0,
      }));
      return {
        session_id: '',
        scan_limited: false,
        files: parseDiff(combined, entries).map((f) => ({
          path: filePath(f),
          status: f.status,
          additions: f.additions,
          deletions: f.deletions,
        })),
        unified_diff: combined,
      };
    },
    refetchOnWindowFocus: 'always',
    enabled: Boolean(client && (!activeSessionId || session) && !unavailable(session)),
  });
}
