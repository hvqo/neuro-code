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
  terminals: ['terminals'] as const,
  subagents: (id: string) => ['subagents', id] as const,
  backgroundTasks: (id: string) => ['background-tasks', id] as const,
  workspace: ['workspace'] as const,
  worktrees: ['worktrees'] as const,
  projects: ['projects'] as const,
  sessions: (params?: { projectId?: string; query?: string }) =>
    ['sessions', params?.projectId ?? null, params?.query ?? ''] as const,
  sessionDetail: (sessionId: string) => ['session-detail', sessionId] as const,
  git: ['workspace-git'] as const,
  diff: (sessionId: string) => ['session-diff', sessionId] as const,
  checkpoints: (sessionId: string) => ['session-checkpoints', sessionId] as const,
  undo: (sessionId: string) => ['session-undo', sessionId] as const,
  providers: ['providers'] as const,
  providerCatalog: ['provider-catalog'] as const,
  settings: ['settings'] as const,
  extensions: ['extensions'] as const,
  skillDetail: (scope: string, name: string) => ['extensions', 'skill', scope, name] as const,
  memory: (projectId?: string) => ['memory', projectId] as const,
  memoryDetail: (projectId: string | undefined, id: string) => ['memory', projectId, id] as const,
  trace: (sessionId: string) => ['session-trace', sessionId] as const,
};
