import { beforeEach, describe, expect, it } from 'vitest';
import type { ServerEventEnvelope } from '../transport/generated';
import {
  createEmptySessionStream,
  groupToolActivities,
  persistedToolCallsToActivities,
  reduceServerEvent,
  useStreamStore,
} from './streamStore';

function makeEnvelope(
  seq: number,
  type: ServerEventEnvelope['type'],
  payload: Record<string, unknown> = {},
  sessionId = 'sess-1',
): ServerEventEnvelope {
  return {
    seq,
    session_id: sessionId,
    timestamp: '2026-12-08T12:00:00Z',
    type,
    payload,
  };
}

describe('streamStore reducer and grouping', () => {
  beforeEach(() => {
    useStreamStore.setState({ sessions: {} });
  });

  it('accumulates reasoning, text deltas, and thinking elapsed duration', () => {
    let state = createEmptySessionStream();
    state = reduceServerEvent(state, makeEnvelope(1, 'reasoning_delta', { text: 'Step 1. ' }));
    state = reduceServerEvent(state, makeEnvelope(2, 'reasoning_delta', { text: 'Step 2.' }));
    state = reduceServerEvent(state, makeEnvelope(3, 'thinking_completed', { elapsed_ms: 1420 }));
    state = reduceServerEvent(state, makeEnvelope(4, 'text_delta', { text: 'Hello ' }));
    state = reduceServerEvent(state, makeEnvelope(5, 'text_delta', { text: 'world!' }));

    expect(state.isStreaming).toBe(true);
    expect(state.streamingReasoning).toBe('Step 1. Step 2.');
    expect(state.thinkingElapsedMs).toBe(1420);
    expect(state.streamingText).toBe('Hello world!');
  });

  it('tracks tool lifecycle and collapses consecutive read-only tools into a batch', () => {
    let state = createEmptySessionStream();
    state = reduceServerEvent(
      state,
      makeEnvelope(1, 'tool_requested', {
        call_id: 'c1',
        tool_name: 'read_file',
        arguments: { path: 'src/a.py' },
      }),
      1000,
    );
    state = reduceServerEvent(
      state,
      makeEnvelope(2, 'tool_completed', {
        call_id: 'c1',
        tool_name: 'read_file',
        output: 'ok',
        is_error: false,
      }),
      1150,
    );
    state = reduceServerEvent(
      state,
      makeEnvelope(3, 'tool_requested', {
        call_id: 'c2',
        tool_name: 'read_file',
        arguments: { path: 'src/b.py' },
      }),
      1200,
    );
    state = reduceServerEvent(
      state,
      makeEnvelope(4, 'tool_completed', {
        call_id: 'c2',
        tool_name: 'read_file',
        output: 'ok',
        is_error: false,
      }),
      1300,
    );
    state = reduceServerEvent(
      state,
      makeEnvelope(5, 'tool_requested', {
        call_id: 'c3',
        tool_name: 'grep',
        arguments: { query: 'DesktopServer' },
      }),
      1350,
    );
    state = reduceServerEvent(
      state,
      makeEnvelope(6, 'tool_completed', {
        call_id: 'c3',
        tool_name: 'grep',
        output: 'match',
        is_error: false,
      }),
      1400,
    );
    state = reduceServerEvent(
      state,
      makeEnvelope(7, 'tool_requested', {
        call_id: 'c4',
        tool_name: 'subagent',
        intent: 'Inspect server routes',
        arguments: { role: 'Route Researcher' },
      }),
      1450,
    );
    state = reduceServerEvent(
      state,
      makeEnvelope(8, 'tool_progress', {
        call_id: 'c4',
        tool_name: 'subagent',
        message: 'Scanning app.py',
      }),
      1500,
    );
    state = reduceServerEvent(
      state,
      makeEnvelope(9, 'tool_requested', {
        call_id: 'c5',
        tool_name: 'edit_file',
        intent: 'Update route handler',
        arguments: { path: 'src/app.py' },
      }),
      1600,
    );
    state = reduceServerEvent(
      state,
      makeEnvelope(10, 'tool_failed', {
        call_id: 'c5',
        tool_name: 'edit_file',
        error: 'permission denied',
      }),
      1700,
    );

    const groups = groupToolActivities(state.toolActivities);
    expect(groups).toHaveLength(3);

    const batch = groups[0];
    expect(batch?.kind).toBe('readonly_batch');
    if (batch?.kind === 'readonly_batch') {
      expect(batch.items).toHaveLength(3);
      expect(batch.summary).toBe('Read 2 files · Grep 1 query');
      expect(batch.totalDurationMs).toBe(300);
    }

    const subagentGroup = groups[1];
    expect(subagentGroup?.kind).toBe('single');
    if (subagentGroup?.kind === 'single') {
      expect(subagentGroup.item.isSubagent).toBe(true);
      expect(subagentGroup.item.progressMessages).toEqual(['Scanning app.py']);
    }

    const editGroup = groups[2];
    expect(editGroup?.kind).toBe('single');
    if (editGroup?.kind === 'single') {
      expect(editGroup.item.status).toBe('failed');
      expect(editGroup.item.error).toBe('permission denied');
      expect(editGroup.item.isReadOnly).toBe(false);
    }
  });

  it('queues and resolves approvals and user input requests cleanly', () => {
    let state = createEmptySessionStream();
    state = reduceServerEvent(
      state,
      makeEnvelope(1, 'approval_requested', {
        approval_id: 'apr-1',
        call_id: 'c1',
        tool_name: 'bash',
        intent: 'Run test suite',
        summary: 'pytest -q',
        reason: 'Shell execution requires approval',
      }),
    );
    // Duplicate approval_id is ignored
    state = reduceServerEvent(
      state,
      makeEnvelope(2, 'approval_requested', {
        approval_id: 'apr-1',
        call_id: 'c1',
        tool_name: 'bash',
        summary: 'pytest -q',
        reason: 'duplicate',
      }),
    );
    expect(state.pendingApprovals).toHaveLength(1);

    state = reduceServerEvent(
      state,
      makeEnvelope(3, 'approval_resolved', {
        approval_id: 'apr-1',
        call_id: 'c1',
        tool_name: 'bash',
        allowed: true,
        decision: 'allow_once',
        reason: 'approved',
      }),
    );
    expect(state.pendingApprovals).toHaveLength(0);

    state = reduceServerEvent(
      state,
      makeEnvelope(4, 'user_input_requested', {
        request_id: 'req-1',
        question: 'Which package manager?',
        options: [{ id: 'npm', label: 'npm' }],
      }),
    );
    expect(state.pendingUserInputs).toHaveLength(1);

    state = reduceServerEvent(
      state,
      makeEnvelope(5, 'user_input_resolved', {
        request_id: 'req-1',
        selected_option: 'npm',
      }),
    );
    expect(state.pendingUserInputs).toHaveLength(0);
  });

  it('resets streaming buffers on turn_completed and clears pending gates on disconnect', () => {
    const store = useStreamStore.getState();
    store.beginTurn('sess-1');
    store.applyServerEvent(makeEnvelope(1, 'text_delta', { text: 'Draft' }, 'sess-1'));
    store.applyServerEvent(
      makeEnvelope(
        2,
        'approval_requested',
        {
          approval_id: 'apr-2',
          call_id: 'c9',
          tool_name: 'write_file',
          summary: 'write README.md',
          reason: 'Needs approval',
        },
        'sess-1',
      ),
    );
    store.applyServerEvent(
      makeEnvelope(
        3,
        'context_usage_updated',
        { estimated_tokens: 34000, context_window_tokens: 100000, utilization_ratio: 0.34 },
        'sess-1',
      ),
    );

    // Fail-closed on WebSocket disconnect
    useStreamStore.getState().resetOnDisconnect('sess-1');
    const afterDisconnect = useStreamStore.getState().sessions['sess-1'];
    expect(afterDisconnect?.connectionStatus).toBe('disconnected');
    expect(afterDisconnect?.pendingApprovals).toEqual([]);
    expect(afterDisconnect?.pendingUserInputs).toEqual([]);

    // Turn completion resets transient streaming fields while preserving liveContextUsage
    useStreamStore.getState().applyServerEvent(
      makeEnvelope(4, 'turn_completed', { response: 'Done', steps: 2, turn_id: 't-42' }, 'sess-1'),
    );
    const afterTurn = useStreamStore.getState().sessions['sess-1'];
    expect(afterTurn?.isStreaming).toBe(false);
    expect(afterTurn?.streamingText).toBe('');
    expect(afterTurn?.lastCompletedTurnId).toBe('t-42');
    expect(afterTurn?.liveContextUsage?.utilization_ratio).toBe(0.34);
  });

  it('tracks optimistic pendingUserMessage, preserves context window across partial updates, and projects persisted tool calls', () => {
    const store = useStreamStore.getState();
    store.beginTurn('sess-2', {
      text: 'Second turn question',
      attachments: [],
      baselineMessageCount: 2,
    });
    expect(useStreamStore.getState().sessions['sess-2']?.pendingUserMessage).toEqual({
      text: 'Second turn question',
      attachments: [],
      baselineMessageCount: 2,
    });

    // Context usage with window followed by a partial update with null window must preserve window.
    store.applyServerEvent(
      makeEnvelope(
        1,
        'context_usage_updated',
        { estimated_tokens: 10000, context_window_tokens: 1000000, utilization_ratio: 0.01 },
        'sess-2',
      ),
    );
    store.applyServerEvent(
      makeEnvelope(
        2,
        'context_usage_updated',
        { estimated_tokens: 56873, context_window_tokens: null, utilization_ratio: null },
        'sess-2',
      ),
    );
    const usage = useStreamStore.getState().sessions['sess-2']?.liveContextUsage;
    expect(usage?.context_window_tokens).toBe(1000000);
    expect(usage?.estimated_tokens).toBe(56873);
    expect(usage?.utilization_ratio).toBeCloseTo(0.0569, 4);

    // Persisted tool calls convert into localized Chinese readonly batches.
    const persisted = persistedToolCallsToActivities([
      { call_id: 'p1', tool_name: 'list_dir', arguments: { path: '.' }, output: 'ok', is_error: false },
      { call_id: 'p2', tool_name: 'read_file', arguments: { path: 'a.ts' }, output: 'ok', is_error: false },
    ]);
    const zhGroups = groupToolActivities(persisted, 'zh-CN');
    expect(zhGroups).toHaveLength(1);
    expect(zhGroups[0]?.kind).toBe('readonly_batch');
    if (zhGroups[0]?.kind === 'readonly_batch') {
      expect(zhGroups[0].summary).toBe('查看 1 个目录 · 读取 1 个文件');
    }

    store.clearPendingUserMessage('sess-2');
    expect(useStreamStore.getState().sessions['sess-2']?.pendingUserMessage).toBeNull();
  });
});
