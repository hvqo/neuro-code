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

export type PendingAttachment = { path: string; name: string; preview?: string };

export interface PendingUserMessage {
  text: string;
  attachments: PendingAttachment[];
  baselineMessageCount: number;
  /** Zero-based index of this prompt among the session's user messages. */
  userOrdinal?: number;
}

/** Ordered live timeline entry so intermediate narration can be separated from the final answer. */
export type StreamTimelineEntry =
  | { kind: 'reasoning'; text: string; startedAt: number }
  | { kind: 'text'; text: string; startedAt: number }
  | { kind: 'tools'; callIds: string[]; startedAt: number };

/** Wall-clock duration recorded for a completed turn, keyed to its user prompt. */
export interface RecordedTurnDuration {
  userOrdinal: number;
  userText: string;
  durationMs: number;
}

/** Renderable step inside a turn's collapsible work process. */
export type TurnProcessStep =
  | { kind: 'reasoning'; key: string; text: string }
  | { kind: 'text'; key: string; text: string }
  | { kind: 'tools'; key: string; items: ToolActivityItem[] };

export interface SplitTurn {
  /** Thinking, tool calls and intermediate narration that should fold away. */
  process: TurnProcessStep[];
  /** Final user-facing answer text (text emitted after the last tool batch). */
  answer: string;
}

export interface SessionStreamState {
  isStreaming: boolean;
  connectionStatus: SocketConnectionStatus;
  pendingUserMessage: PendingUserMessage | null;
  streamingText: string;
  streamingReasoning: string;
  thinkingElapsedMs: number | null;
  toolActivities: ToolActivityItem[];
  timeline: StreamTimelineEntry[];
  turnStartedAt: number | null;
  turnDurations: RecordedTurnDuration[];
  lastApproval?: ApprovalResolvedPayload;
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
    timeline: [],
    turnStartedAt: null,
    turnDurations: [],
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

function appendTimelineText(
  timeline: StreamTimelineEntry[],
  kind: 'reasoning' | 'text',
  text: string,
  nowMs: number,
): StreamTimelineEntry[] {
  if (!text) return timeline;
  const last = timeline[timeline.length - 1];
  if (last && last.kind === kind) {
    const next = timeline.slice();
    next[next.length - 1] = { ...last, text: last.text + text };
    return next;
  }
  return [...timeline, { kind, text, startedAt: nowMs }];
}

function appendTimelineTools(
  timeline: StreamTimelineEntry[],
  previousItems: ToolActivityItem[],
  nextItems: ToolActivityItem[],
  nowMs: number,
): StreamTimelineEntry[] {
  if (nextItems.length === previousItems.length) return timeline;
  const known = new Set(previousItems.map((item) => item.callId));
  const added = nextItems.filter((item) => !known.has(item.callId)).map((item) => item.callId);
  if (added.length === 0) return timeline;
  const last = timeline[timeline.length - 1];
  if (last && last.kind === 'tools') {
    const next = timeline.slice();
    next[next.length - 1] = { ...last, callIds: [...last.callIds, ...added] };
    return next;
  }
  return [...timeline, { kind: 'tools', callIds: added, startedAt: nowMs }];
}

function withToolUpdate(
  prev: SessionStreamState,
  nextItems: ToolActivityItem[],
  nowMs: number,
): Pick<SessionStreamState, 'toolActivities' | 'timeline'> {
  return {
    toolActivities: nextItems,
    timeline: appendTimelineTools(prev.timeline, prev.toolActivities, nextItems, nowMs),
  };
}

/**
 * Split an ordered list of turn steps into the foldable work process and the final answer.
 * Text emitted after the last tool batch is treated as the answer; everything else
 * (thinking, tool calls, intermediate narration) belongs to the process.
 */
export function splitTurnSteps(steps: TurnProcessStep[]): SplitTurn {
  let lastToolIndex = -1;
  steps.forEach((step, index) => {
    if (step.kind === 'tools') lastToolIndex = index;
  });
  const process: TurnProcessStep[] = [];
  const answerParts: string[] = [];
  steps.forEach((step, index) => {
    if (index > lastToolIndex && step.kind === 'text') {
      answerParts.push(step.text);
    } else {
      process.push(step);
    }
  });
  return { process, answer: answerParts.join('\n\n').trim() ? answerParts.join('\n\n') : '' };
}

/** Resolve the live timeline into renderable steps plus the time the answer began streaming. */
export function splitLiveTurn(
  state: Pick<SessionStreamState, 'timeline' | 'toolActivities'>,
): SplitTurn & { answerStartedAt: number | null } {
  const byId = new Map(state.toolActivities.map((item) => [item.callId, item]));
  const steps: TurnProcessStep[] = [];
  state.timeline.forEach((entry, index) => {
    const key = `live-${index}`;
    if (entry.kind === 'tools') {
      const items = entry.callIds
        .map((id) => byId.get(id))
        .filter((item): item is ToolActivityItem => Boolean(item));
      if (items.length > 0) steps.push({ kind: 'tools', key, items });
    } else if (entry.text) {
      steps.push({ kind: entry.kind, key, text: entry.text });
    }
  });
  const split = splitTurnSteps(steps);

  let lastToolIndex = -1;
  state.timeline.forEach((entry, index) => {
    if (entry.kind === 'tools') lastToolIndex = index;
  });
  const firstAnswer = state.timeline.find(
    (entry, index) => index > lastToolIndex && entry.kind === 'text' && entry.text.trim(),
  );
  return { ...split, answerStartedAt: split.answer && firstAnswer ? firstAnswer.startedAt : null };
}

interface PersistedMessageLike {
  role: string;
  content: string;
  reasoning?: string | null;
  tool_calls?: SessionToolCallSchema[];
}

export type ConversationBlock<M extends PersistedMessageLike = PersistedMessageLike> =
  | { kind: 'user'; key: string; message: M; userOrdinal: number }
  | { kind: 'assistant'; key: string; userOrdinal: number | null; turn: SplitTurn };

/**
 * Group persisted history into user prompts and one folded assistant turn per prompt,
 * mirroring how mainstream agents collapse the work process behind a single summary row.
 */
export function buildConversationBlocks<M extends PersistedMessageLike>(
  messages: M[],
): ConversationBlock<M>[] {
  const blocks: ConversationBlock<M>[] = [];
  let userOrdinal = -1;
  let steps: TurnProcessStep[] = [];
  let turnStartIndex = 0;

  const flush = () => {
    if (steps.length === 0) return;
    const turn = splitTurnSteps(steps);
    if (turn.process.length > 0 || turn.answer) {
      blocks.push({
        kind: 'assistant',
        key: `turn-${turnStartIndex}`,
        userOrdinal: userOrdinal >= 0 ? userOrdinal : null,
        turn,
      });
    }
    steps = [];
  };

  messages.forEach((message, index) => {
    if (message.role === 'user') {
      flush();
      userOrdinal += 1;
      blocks.push({ kind: 'user', key: `msg-${index}`, message, userOrdinal });
      turnStartIndex = index + 1;
      return;
    }
    if (message.role !== 'assistant') return;
    if (message.reasoning?.trim()) {
      steps.push({ kind: 'reasoning', key: `m${index}-r`, text: message.reasoning });
    }
    if (message.content?.trim()) {
      steps.push({ kind: 'text', key: `m${index}-t`, text: message.content });
    }
    const tools = persistedToolCallsToActivities(message.tool_calls);
    if (tools.length > 0) {
      steps.push({ kind: 'tools', key: `m${index}-c`, items: tools });
    }
  });
  flush();
  return blocks;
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
        timeline: appendTimelineText(prev.timeline, 'text', p.text ?? '', nowMs),
      };
    }

    case 'reasoning_delta': {
      const p = payload as unknown as ReasoningDeltaPayload;
      return {
        ...prev,
        isStreaming: true,
        streamingReasoning: prev.streamingReasoning + (p.text ?? ''),
        timeline: appendTimelineText(prev.timeline, 'reasoning', p.text ?? '', nowMs),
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
      const nextItems = upsertTool(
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
        );
      return { ...prev, isStreaming: true, ...withToolUpdate(prev, nextItems, nowMs) };
    }

    case 'tool_started': {
      const p = payload as unknown as ToolStartedPayload;
      const toolName = p.tool_name ?? '';
      const nextItems = upsertTool(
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
        );
      return { ...prev, isStreaming: true, ...withToolUpdate(prev, nextItems, nowMs) };
    }

    case 'tool_progress': {
      const p = payload as unknown as ToolProgressPayload;
      const toolName = p.tool_name ?? '';
      const nextItems = upsertTool(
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
        );
      return { ...prev, ...withToolUpdate(prev, nextItems, nowMs) };
    }

    case 'tool_completed': {
      const p = payload as unknown as ToolCompletedPayload;
      const toolName = p.tool_name ?? '';
      const nextItems = upsertTool(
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
        );
      return { ...prev, ...withToolUpdate(prev, nextItems, nowMs) };
    }

    case 'tool_failed': {
      const p = payload as unknown as ToolFailedPayload;
      const toolName = p.tool_name ?? '';
      const nextItems = upsertTool(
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
        );
      return { ...prev, ...withToolUpdate(prev, nextItems, nowMs) };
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
        lastApproval: p,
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
      const ordinal = prev.pendingUserMessage?.userOrdinal;
      const recorded =
        prev.turnStartedAt !== null && typeof ordinal === 'number' && prev.pendingUserMessage
          ? [
              ...prev.turnDurations.filter((entry) => entry.userOrdinal !== ordinal),
              {
                userOrdinal: ordinal,
                userText: prev.pendingUserMessage.text,
                durationMs: Math.max(0, nowMs - prev.turnStartedAt),
              },
            ].slice(-200)
          : prev.turnDurations;
      return {
        ...prev,
        isStreaming: false,
        streamingText: '',
        streamingReasoning: '',
        thinkingElapsedMs: null,
        toolActivities: [],
        timeline: [],
        turnStartedAt: null,
        turnDurations: recorded,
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
  stagePrompt: (sessionId: string, message: PendingUserMessage) => void;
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

  stagePrompt: (sessionId, pendingUserMessage) =>
    set((state) => ({
      sessions: {
        ...state.sessions,
        [sessionId]: {
          ...(state.sessions[sessionId] ?? createEmptySessionStream()),
          pendingUserMessage,
        },
      },
    })),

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
            timeline: [],
            turnStartedAt: Date.now(),
            lastApproval: undefined,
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
