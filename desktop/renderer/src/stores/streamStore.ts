import { create } from 'zustand';
import type {
  ApprovalRequestedPayload,
  ApprovalResolvedPayload,
  ContextUsageUpdatedPayload,
  ErrorEventPayload,
  PlanUpdatedPayload,
  ReasoningDeltaPayload,
  ServerEventEnvelope,
  SessionToolCallSchema,
  TextDeltaPayload,
  ThinkingCompletedPayload,
  ToolCompletedPayload,
  ToolFailedPayload,
  ToolProgressPayload,
  ToolRequestedPayload,
  ToolStartedPayload,
  TurnCancelledPayload,
  TurnCompletedPayload,
  TurnFailedPayload,
  UserInputRequestedPayload,
  UserInputResolvedPayload,
  WorkspaceUndoStatePayload,
} from '../transport/generated';
import type { DesktopLanguage } from './layoutStore';
import type { SocketConnectionStatus } from '../transport/ws';

const READ_ONLY_TOOL_NAMES = new Set([
  'read_file',
  'grep',
  'glob',
  'list_dir',
  'lsp',
  'git_inspect',
  'workspace_diff',
  'read_project_memory',
  'session_history',
  'session_working_set',
  'skill',
]);

export interface ToolActivityItem {
  callId: string;
  toolName: string;
  status: 'requested' | 'running' | 'completed' | 'failed';
  intent: string | null;
  arguments: Record<string, unknown>;
  output: string;
  isError: boolean;
  error: string | null;
  startedAt: number;
  completedAt: number | null;
  progressMessages: string[];
  isReadOnly: boolean;
  isSubagent: boolean;
}

export type ToolActivityGroup =
  | {
      kind: 'readonly_batch';
      id: string;
      items: ToolActivityItem[];
      summary: string;
      totalDurationMs: number;
    }
  | {
      kind: 'single';
      id: string;
      item: ToolActivityItem;
    };

export interface PendingUserMessage {
  text: string;
  attachments: string[];
  baselineMessageCount: number;
}

export interface SessionStreamState {
  isStreaming: boolean;
  connectionStatus: SocketConnectionStatus;
  pendingUserMessage: PendingUserMessage | null;
  streamingText: string;
  streamingReasoning: string;
  thinkingElapsedMs: number | null;
  toolActivities: ToolActivityItem[];
  pendingApprovals: ApprovalRequestedPayload[];
  pendingUserInputs: UserInputRequestedPayload[];
  liveContextUsage: ContextUsageUpdatedPayload | null;
  livePlan: PlanUpdatedPayload | null;
  liveUndoState: WorkspaceUndoStatePayload | null;
  isCompacting: boolean;
  lastError: string | null;
  lastCompletedTurnId: string | null;
}

export function createEmptySessionStream(): SessionStreamState {
  return {
    isStreaming: false,
    connectionStatus: 'disconnected',
    pendingUserMessage: null,
    streamingText: '',
    streamingReasoning: '',
    thinkingElapsedMs: null,
    toolActivities: [],
    pendingApprovals: [],
    pendingUserInputs: [],
    liveContextUsage: null,
    livePlan: null,
    liveUndoState: null,
    isCompacting: false,
    lastError: null,
    lastCompletedTurnId: null,
  };
}

export const EMPTY_SESSION_STREAM: SessionStreamState = Object.freeze(createEmptySessionStream());

function formatReadonlyBatchSummary(
  items: ToolActivityItem[],
  language: DesktopLanguage = 'en',
): string {
  const counts = new Map<string, number>();
  for (const item of items) {
    counts.set(item.toolName, (counts.get(item.toolName) ?? 0) + 1);
  }
  const parts: string[] = [];
  for (const [toolName, count] of counts.entries()) {
    if (language === 'zh-CN') {
      if (toolName === 'read_file') {
        parts.push(`读取 ${count} 个文件`);
      } else if (toolName === 'grep') {
        parts.push(`搜索 ${count} 次`);
      } else if (toolName === 'glob') {
        parts.push(`匹配 ${count} 次文件`);
      } else if (toolName === 'list_dir') {
        parts.push(`查看 ${count} 个目录`);
      } else if (toolName === 'lsp') {
        parts.push(`LSP 查询 ${count} 次`);
      } else {
        parts.push(`${toolName} ×${count}`);
      }
    } else if (toolName === 'read_file') {
      parts.push(`Read ${count} ${count === 1 ? 'file' : 'files'}`);
    } else if (toolName === 'grep') {
      parts.push(`Grep ${count} ${count === 1 ? 'query' : 'queries'}`);
    } else if (toolName === 'glob') {
      parts.push(`Glob ${count} ${count === 1 ? 'pattern' : 'patterns'}`);
    } else if (toolName === 'list_dir') {
      parts.push(`List ${count} ${count === 1 ? 'dir' : 'dirs'}`);
    } else if (toolName === 'lsp') {
      parts.push(`LSP ${count} ${count === 1 ? 'query' : 'queries'}`);
    } else {
      parts.push(`${toolName} ×${count}`);
    }
  }
  return parts.join(' · ');
}

export function persistedToolCallsToActivities(
  toolCalls: SessionToolCallSchema[] | undefined,
): ToolActivityItem[] {
  if (!toolCalls || toolCalls.length === 0) return [];
  return toolCalls.map((call, idx) => {
    const toolName = call.tool_name || '';
    const args = (call.arguments ?? {}) as Record<string, unknown>;
    const rawIntent = typeof args.intent === 'string' && args.intent.trim() ? args.intent : null;
    return {
      callId: call.call_id || `persisted-${idx}`,
      toolName,
      status: call.is_error ? 'failed' : 'completed',
      intent: rawIntent,
      arguments: args,
      output: call.output ?? '',
      isError: Boolean(call.is_error),
      error: call.is_error ? call.output || 'tool failed' : null,
      startedAt: 0,
      completedAt: null,
      progressMessages: [],
      isReadOnly: READ_ONLY_TOOL_NAMES.has(toolName),
      isSubagent: toolName === 'subagent',
    };
  });
}

export function groupToolActivities(
  items: ToolActivityItem[],
  language: DesktopLanguage = 'en',
): ToolActivityGroup[] {
  const groups: ToolActivityGroup[] = [];
  let readonlyRun: ToolActivityItem[] = [];

  const flushReadonly = () => {
    if (readonlyRun.length === 0) return;
    const first = readonlyRun[0];
    if (!first) return;
    if (readonlyRun.length === 1) {
      groups.push({ kind: 'single', id: first.callId, item: first });
    } else {
      const totalDurationMs = readonlyRun.reduce((sum, item) => {
        if (item.completedAt !== null) {
          return sum + Math.max(0, item.completedAt - item.startedAt);
        }
        return sum;
      }, 0);
      groups.push({
        kind: 'readonly_batch',
        id: `batch-${first.callId}-${readonlyRun.length}`,
        items: readonlyRun,
        summary: formatReadonlyBatchSummary(readonlyRun, language),
        totalDurationMs,
      });
    }
    readonlyRun = [];
  };

  for (const item of items) {
    if (item.isReadOnly && !item.isSubagent) {
      readonlyRun.push(item);
    } else {
      flushReadonly();
      groups.push({ kind: 'single', id: item.callId, item });
    }
  }
  flushReadonly();
  return groups;
}

function upsertTool(
  items: ToolActivityItem[],
  callId: string,
  updater: (existing: ToolActivityItem | undefined) => ToolActivityItem,
  options?: { allowAppendWhenEmptyId?: boolean; fallbackToolName?: string },
): ToolActivityItem[] {
  if (!callId) {
    if (options?.allowAppendWhenEmptyId) {
      const syntheticId = `tool-${items.length + 1}`;
      const created = updater(undefined);
      return [...items, { ...created, callId: syntheticId }];
    }
    // Match the most recent in-flight tool call (optionally by name) if callId was omitted.
    let matchIndex = -1;
    for (let i = items.length - 1; i >= 0; i -= 1) {
      const entry = items[i];
      if (
        entry &&
        (entry.status === 'requested' || entry.status === 'running') &&
        (!options?.fallbackToolName || entry.toolName === options.fallbackToolName)
      ) {
        matchIndex = i;
        break;
      }
    }
    if (matchIndex === -1) {
      const syntheticId = `tool-${items.length + 1}`;
      const created = updater(undefined);
      return [...items, { ...created, callId: syntheticId }];
    }
    const next = items.slice();
    const target = items[matchIndex];
    next[matchIndex] = { ...updater(target), callId: target?.callId ?? `tool-${matchIndex + 1}` };
    return next;
  }
  const index = items.findIndex((entry) => entry.callId === callId);
  if (index === -1) {
    return [...items, updater(undefined)];
  }
  const next = items.slice();
  next[index] = updater(items[index]);
  return next;
}

export function reduceServerEvent(
  prev: SessionStreamState,
  envelope: ServerEventEnvelope,
  nowMs: number = Date.now(),
): SessionStreamState {
  const payload = envelope.payload ?? {};

  switch (envelope.type) {
    case 'text_delta': {
      const p = payload as unknown as TextDeltaPayload;
      return {
        ...prev,
        isStreaming: true,
        streamingText: prev.streamingText + (p.text ?? ''),
      };
    }

    case 'reasoning_delta': {
      const p = payload as unknown as ReasoningDeltaPayload;
      return {
        ...prev,
        isStreaming: true,
        streamingReasoning: prev.streamingReasoning + (p.text ?? ''),
      };
    }

    case 'thinking_completed': {
      const p = payload as unknown as ThinkingCompletedPayload;
      return {
        ...prev,
        thinkingElapsedMs: typeof p.elapsed_ms === 'number' ? p.elapsed_ms : prev.thinkingElapsedMs,
      };
    }

    case 'tool_requested': {
      const p = payload as unknown as ToolRequestedPayload;
      const toolName = p.tool_name ?? '';
      return {
        ...prev,
        isStreaming: true,
        toolActivities: upsertTool(
          prev.toolActivities,
          p.call_id,
          (existing) => ({
            callId: p.call_id,
            toolName,
            status: existing?.status === 'running' ? 'running' : 'requested',
            intent: p.intent ?? existing?.intent ?? null,
            arguments: p.arguments ?? existing?.arguments ?? {},
            output: existing?.output ?? '',
            isError: existing?.isError ?? false,
            error: existing?.error ?? null,
            startedAt: existing?.startedAt ?? nowMs,
            completedAt: existing?.completedAt ?? null,
            progressMessages: existing?.progressMessages ?? [],
            isReadOnly: READ_ONLY_TOOL_NAMES.has(toolName),
            isSubagent: toolName === 'subagent',
          }),
          { allowAppendWhenEmptyId: true, fallbackToolName: toolName },
        ),
      };
    }

    case 'tool_started': {
      const p = payload as unknown as ToolStartedPayload;
      const toolName = p.tool_name ?? '';
      return {
        ...prev,
        isStreaming: true,
        toolActivities: upsertTool(
          prev.toolActivities,
          p.call_id,
          (existing) => ({
            callId: p.call_id,
            toolName: existing?.toolName || toolName,
            status: 'running',
            intent: existing?.intent ?? null,
            arguments: existing?.arguments ?? {},
            output: existing?.output ?? '',
            isError: false,
            error: null,
            startedAt: existing?.startedAt ?? nowMs,
            completedAt: null,
            progressMessages: existing?.progressMessages ?? [],
            isReadOnly: READ_ONLY_TOOL_NAMES.has(existing?.toolName || toolName),
            isSubagent: (existing?.toolName || toolName) === 'subagent',
          }),
          { fallbackToolName: toolName },
        ),
      };
    }

    case 'tool_progress': {
      const p = payload as unknown as ToolProgressPayload;
      const toolName = p.tool_name ?? '';
      return {
        ...prev,
        toolActivities: upsertTool(
          prev.toolActivities,
          p.call_id,
          (existing) => {
            const msgs = existing?.progressMessages ?? [];
            const nextMsgs = p.message ? [...msgs, p.message] : msgs;
            return {
              callId: p.call_id,
              toolName: existing?.toolName || toolName,
              status: 'running',
              intent: existing?.intent ?? null,
              arguments: existing?.arguments ?? {},
              output: existing?.output ?? '',
              isError: existing?.isError ?? false,
              error: existing?.error ?? null,
              startedAt: existing?.startedAt ?? nowMs,
              completedAt: existing?.completedAt ?? null,
              progressMessages: nextMsgs,
              isReadOnly: READ_ONLY_TOOL_NAMES.has(existing?.toolName || toolName),
              isSubagent: (existing?.toolName || toolName) === 'subagent',
            };
          },
          { fallbackToolName: toolName },
        ),
      };
    }

    case 'tool_completed': {
      const p = payload as unknown as ToolCompletedPayload;
      const toolName = p.tool_name ?? '';
      return {
        ...prev,
        toolActivities: upsertTool(
          prev.toolActivities,
          p.call_id,
          (existing) => ({
            callId: p.call_id,
            toolName: existing?.toolName || toolName,
            status: p.is_error ? 'failed' : 'completed',
            intent: existing?.intent ?? null,
            arguments: existing?.arguments ?? {},
            output: p.output ?? '',
            isError: Boolean(p.is_error),
            error: p.is_error ? (p.output ?? 'tool error') : null,
            startedAt: existing?.startedAt ?? nowMs,
            completedAt: nowMs,
            progressMessages: existing?.progressMessages ?? [],
            isReadOnly: READ_ONLY_TOOL_NAMES.has(existing?.toolName || toolName),
            isSubagent: (existing?.toolName || toolName) === 'subagent',
          }),
          { fallbackToolName: toolName },
        ),
      };
    }

    case 'tool_failed': {
      const p = payload as unknown as ToolFailedPayload;
      const toolName = p.tool_name ?? '';
      return {
        ...prev,
        toolActivities: upsertTool(
          prev.toolActivities,
          p.call_id,
          (existing) => ({
            callId: p.call_id,
            toolName: existing?.toolName || toolName,
            status: 'failed',
            intent: existing?.intent ?? null,
            arguments: existing?.arguments ?? {},
            output: existing?.output ?? '',
            isError: true,
            error: p.error ?? 'tool failed',
            startedAt: existing?.startedAt ?? nowMs,
            completedAt: nowMs,
            progressMessages: existing?.progressMessages ?? [],
            isReadOnly: READ_ONLY_TOOL_NAMES.has(existing?.toolName || toolName),
            isSubagent: (existing?.toolName || toolName) === 'subagent',
          }),
          { fallbackToolName: toolName },
        ),
      };
    }

    case 'approval_requested': {
      const p = payload as unknown as ApprovalRequestedPayload;
      if (prev.pendingApprovals.some((entry) => entry.approval_id === p.approval_id)) {
        return prev;
      }
      return {
        ...prev,
        pendingApprovals: [...prev.pendingApprovals, p],
      };
    }

    case 'approval_resolved': {
      const p = payload as unknown as ApprovalResolvedPayload;
      return {
        ...prev,
        pendingApprovals: prev.pendingApprovals.filter(
          (entry) => entry.approval_id !== p.approval_id,
        ),
      };
    }

    case 'user_input_requested': {
      const p = payload as unknown as UserInputRequestedPayload;
      if (prev.pendingUserInputs.some((entry) => entry.request_id === p.request_id)) {
        return prev;
      }
      return {
        ...prev,
        pendingUserInputs: [...prev.pendingUserInputs, p],
      };
    }

    case 'user_input_resolved': {
      const p = payload as unknown as UserInputResolvedPayload;
      return {
        ...prev,
        pendingUserInputs: prev.pendingUserInputs.filter(
          (entry) => entry.request_id !== p.request_id,
        ),
      };
    }

    case 'context_usage_updated': {
      const p = payload as unknown as ContextUsageUpdatedPayload;
      const nextEstimated = p.estimated_tokens ?? prev.liveContextUsage?.estimated_tokens ?? null;
      const nextWindow =
        p.context_window_tokens ?? prev.liveContextUsage?.context_window_tokens ?? null;
      const nextRatio =
        p.utilization_ratio ??
        (nextEstimated !== null && nextWindow !== null && nextWindow > 0
          ? Math.round((nextEstimated / nextWindow) * 10000) / 10000
          : null);
      return {
        ...prev,
        liveContextUsage: {
          ...p,
          estimated_tokens: nextEstimated,
          context_window_tokens: nextWindow,
          utilization_ratio: nextRatio,
        },
      };
    }

    case 'plan_updated': {
      return {
        ...prev,
        livePlan: payload as unknown as PlanUpdatedPayload,
      };
    }

    case 'workspace_undo_state': {
      return {
        ...prev,
        liveUndoState: payload as unknown as WorkspaceUndoStatePayload,
      };
    }

    case 'compaction_started': {
      return {
        ...prev,
        isCompacting: true,
      };
    }

    case 'compaction_completed': {
      return {
        ...prev,
        isCompacting: false,
      };
    }

    case 'turn_completed': {
      const p = payload as unknown as TurnCompletedPayload;
      return {
        ...prev,
        isStreaming: false,
        streamingText: '',
        streamingReasoning: '',
        thinkingElapsedMs: null,
        toolActivities: [],
        pendingApprovals: [],
        pendingUserInputs: [],
        isCompacting: false,
        lastError: null,
        lastCompletedTurnId: p.turn_id ?? `done-${envelope.seq}`,
      };
    }

    case 'turn_failed': {
      const p = payload as unknown as TurnFailedPayload;
      return {
        ...prev,
        isStreaming: false,
        pendingApprovals: [],
        pendingUserInputs: [],
        isCompacting: false,
        lastError: p.error ?? 'Turn failed',
      };
    }

    case 'turn_cancelled': {
      const p = payload as unknown as TurnCancelledPayload;
      return {
        ...prev,
        isStreaming: false,
        pendingApprovals: [],
        pendingUserInputs: [],
        isCompacting: false,
        lastError: p.reason ?? null,
      };
    }

    case 'error': {
      const p = payload as unknown as ErrorEventPayload;
      return {
        ...prev,
        lastError: p.message ?? 'Server error',
      };
    }

    case 'pong':
    default:
      return prev;
  }
}

interface StreamStoreState {
  sessions: Record<string, SessionStreamState>;
  beginTurn: (sessionId: string, pendingUserMessage?: PendingUserMessage | null) => void;
  clearPendingUserMessage: (sessionId: string) => void;
  applyServerEvent: (envelope: ServerEventEnvelope) => void;
  setConnectionStatus: (sessionId: string, status: SocketConnectionStatus) => void;
  resetOnDisconnect: (sessionId: string) => void;
  clearError: (sessionId: string) => void;
  clearSessionStream: (sessionId: string) => void;
}

export const useStreamStore = create<StreamStoreState>((set) => ({
  sessions: {},

  beginTurn: (sessionId, pendingUserMessage = null) =>
    set((state) => {
      const current = state.sessions[sessionId] ?? createEmptySessionStream();
      return {
        sessions: {
          ...state.sessions,
          [sessionId]: {
            ...current,
            isStreaming: true,
            pendingUserMessage,
            streamingText: '',
            streamingReasoning: '',
            thinkingElapsedMs: null,
            toolActivities: [],
            pendingApprovals: [],
            pendingUserInputs: [],
            lastError: null,
          },
        },
      };
    }),

  clearPendingUserMessage: (sessionId) =>
    set((state) => {
      const current = state.sessions[sessionId];
      if (!current || current.pendingUserMessage === null) return state;
      return {
        sessions: {
          ...state.sessions,
          [sessionId]: {
            ...current,
            pendingUserMessage: null,
          },
        },
      };
    }),

  applyServerEvent: (envelope) =>
    set((state) => {
      const current = state.sessions[envelope.session_id] ?? createEmptySessionStream();
      const updated = reduceServerEvent(current, envelope);
      if (updated === current) return state;
      return {
        sessions: {
          ...state.sessions,
          [envelope.session_id]: updated,
        },
      };
    }),

  setConnectionStatus: (sessionId, status) =>
    set((state) => {
      const current = state.sessions[sessionId] ?? createEmptySessionStream();
      if (current.connectionStatus === status) return state;
      return {
        sessions: {
          ...state.sessions,
          [sessionId]: {
            ...current,
            connectionStatus: status,
          },
        },
      };
    }),

  resetOnDisconnect: (sessionId) =>
    set((state) => {
      const current = state.sessions[sessionId];
      if (!current) return state;
      return {
        sessions: {
          ...state.sessions,
          [sessionId]: {
            ...current,
            connectionStatus: 'disconnected',
            pendingApprovals: [],
            pendingUserInputs: [],
          },
        },
      };
    }),

  clearError: (sessionId) =>
    set((state) => {
      const current = state.sessions[sessionId];
      if (!current || current.lastError === null) return state;
      return {
        sessions: {
          ...state.sessions,
          [sessionId]: {
            ...current,
            lastError: null,
          },
        },
      };
    }),

  clearSessionStream: (sessionId) =>
    set((state) => {
      if (!(sessionId in state.sessions)) return state;
      const next = { ...state.sessions };
      delete next[sessionId];
      return { sessions: next };
    }),
}));
