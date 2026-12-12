import { QueryClient } from '@tanstack/react-query';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
    mutations: {
      retry: 0,
    },
  },
});

export const queryKeys = {
  workspace: ['workspace'] as const,
  worktrees: ['worktrees'] as const,
  projects: ['projects'] as const,
  sessions: (params?: { projectId?: string; query?: string }) =>
    ['sessions', params?.projectId ?? null, params?.query ?? ''] as const,
  sessionDetail: (sessionId: string) => ['session-detail', sessionId] as const,
  git: ['workspace-git'] as const,
  diff: (sessionId: string) => ['session-diff', sessionId] as const,
  undo: (sessionId: string) => ['session-undo', sessionId] as const,
  providers: ['providers'] as const,
  providerCatalog: ['provider-catalog'] as const,
  settings: ['settings'] as const,
  extensions: ['extensions'] as const,
  trace: (sessionId: string) => ['session-trace', sessionId] as const,
};
