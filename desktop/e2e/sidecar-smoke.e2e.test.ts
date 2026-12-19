import { execFileSync, spawn, type ChildProcess } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { createServer, type ServerResponse } from 'node:http';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { json } from 'node:stream/consumers';
import { fileURLToPath } from 'node:url';
import { stripVTControlCharacters } from 'node:util';
import { afterAll, beforeAll, expect, it, vi } from 'vitest';
import type { ReadyHandshake } from '../electron/sidecar';
import type {
  ApprovalRequestedPayload,
  ServerEventEnvelope,
} from '../renderer/src/transport/generated';
import { DesktopHttpClient } from '../renderer/src/transport/http';
import { SessionSocketClient, TerminalSocketClient } from '../renderer/src/transport/ws';

const windows = process.platform === 'win32';
const repo = fileURLToPath(new URL('../../', import.meta.url));
const host = '127.0.0.1';
const original = 'hello world\n';
const updated = 'updated by e2e\n';
const reply = 'Updated hello.txt successfully.';
const callId = 'call_e2e_write';
const token = randomBytes(32).toString('hex');
const mockKey = 'offline-e2e-key';
const chatRequests: string[] = [];
let lastPromptContext = '';

function streamCompletion(
  res: ServerResponse,
  kind: 'write' | 'reply' | 'memory',
  id = callId,
  content = updated,
) {
  res.writeHead(200, { 'Content-Type': 'text/event-stream' });
  function chunk(delta: object, finish_reason: string | null = null) {
    const choices = [{ index: 0, delta, finish_reason }];
    res.write('data: ' + JSON.stringify({ choices }) + '\n\n');
  }
  chunk({ role: 'assistant' });
  if (kind !== 'write') {
    chunk({ content: kind === 'memory' ? '{"memories":[]}' : reply });
    chunk({}, 'stop');
  } else {
    const args = { path: 'hello.txt', content, intent: 'Update hello.txt' };
    chunk({
      tool_calls: [
        {
          index: 0,
          id,
          type: 'function',
          function: { name: 'write_file', arguments: JSON.stringify(args) },
        },
      ],
    });
    chunk({}, 'tool_calls');
  }
  res.end('data: [DONE]\n\n');
}

const mock = createServer(async (req, res) => {
  if (req.method !== 'POST' || req.url !== '/v1/chat/completions') {
    res.writeHead(404).end();
    return;
  }
  try {
    const body = (await json(req)) as {
      model: string;
      stream: boolean;
      tools?: unknown[];
      messages: { role: string; tool_call_id?: string }[];
    };
    const round = JSON.stringify(body.messages)
      .match(/Checkpoint round [123]/g)
      ?.at(-1);
    const id = round ? callId + round.at(-1) : callId;
    const result = body.messages.find(
      (message) => message.role === 'tool' && message.tool_call_id === id,
    );
    if (
      req.headers.authorization !== 'Bearer ' + mockKey ||
      body.model !== 'e2e-model' ||
      !body.stream ||
      (!round && body.messages.some((m) => m.role === 'tool' && m.tool_call_id !== callId))
    ) {
      res.writeHead(400).end('Unexpected chat request');
      return;
    }
    // The finalizer and background project memory extraction also use this provider.
    const imageTurn = JSON.stringify(body.messages).includes('Describe this screenshot');
    const kind = result || imageTurn ? 'reply' : body.tools?.length ? 'write' : 'memory';
    if (kind === 'write') lastPromptContext = JSON.stringify(body.messages);
    if (body.tools?.length) chatRequests.push(kind);
    streamCompletion(res, kind, id, round ? round + '\n' : updated);
  } catch {
    res.writeHead(400).end('Malformed chat request');
  }
});

let root: string;
let workspace: string;
let file: string;
let env: NodeJS.ProcessEnv;
let child: ChildProcess | undefined;
let serverPid: number | undefined;
let http: DesktopHttpClient;
let wsBaseUrl: string;
let chat: SessionSocketClient | undefined;
let terminal: TerminalSocketClient | undefined;
const sockets = new Set<WebSocket>();

function webSocketFactory(url: string) {
  const socket = new WebSocket(url);
  sockets.add(socket);
  socket.addEventListener('close', () => sockets.delete(socket), { once: true });
  return socket;
}

function waitForExit(pid: number) {
  return vi.waitUntil(
    () => {
      try {
        process.kill(pid, 0);
        return false;
      } catch (err) {
        if ((err as NodeJS.ErrnoException).code === 'ESRCH') return true;
        throw err;
      }
    },
    { timeout: 5_000 },
  );
}

function git(...args: string[]) {
  return execFileSync('git', args, { cwd: workspace, env, windowsHide: true, encoding: 'utf8' });
}

// Mirror PythonServerSidecar's launch and stdin handshake with a child-only environment.
// Keep ownership of the launcher too (uv and Windows venvs can spawn a separate Python).
async function startServer() {
  const python = path.join(repo, '.venv', windows ? 'Scripts/python.exe' : 'bin/python');
  const direct = existsSync(python);
  const args = direct ? ['-m', 'neuro_code'] : ['run', '--offline', 'neuro-code'];
  args.push('server', '--host', host, '--port', '0', '--workspace', workspace, '--token-stdin');
  const server = spawn(direct ? python : 'uv', args, {
    cwd: repo,
    env,
    windowsHide: true,
    detached: !windows,
    stdio: ['pipe', 'pipe', 'inherit'],
  });
  child = server;
  const lines = createInterface({ input: server.stdout });
  try {
    const signal = AbortSignal.timeout(20_000);
    const readyLine = once(lines, 'line', { signal });
    const exited = once(server, 'exit', { signal }).then(([code]) => {
      throw new Error('Sidecar exited before ready, code ' + code);
    });
    server.stdin.end(token + '\n');
    const [line] = await Promise.race([readyLine, exited]);
    const ready = JSON.parse(line) as ReadyHandshake;
    expect(ready.event).toBe('ready');
    expect(ready.host).toBe(host);
    expect(ready.api_version).toBe('v1');
    expect(ready.pid).toBeGreaterThan(0);
    expect(ready.port).toBeGreaterThan(0);
    serverPid = ready.pid;
    const address = host + ':' + ready.port;
    http = new DesktopHttpClient({ baseUrl: 'http://' + address, token });
    wsBaseUrl = 'ws://' + address;
  } finally {
    lines.close();
  }
}

async function stopServer() {
  if (!child?.pid || child.exitCode !== null || child.signalCode !== null) return;
  const pid = child.pid;
  if (windows) {
    // The Windows server loop has no SIGTERM handler. Stop the entire launcher tree.
    execFileSync('taskkill', ['/pid', String(pid), '/t', '/f'], { env, windowsHide: true });
    await once(child, 'close', { signal: AbortSignal.timeout(5_000) });
  } else {
    process.kill(-pid, 'SIGTERM');
    const force = setTimeout(() => process.kill(-pid, 'SIGKILL'), 5_000);
    try {
      await once(child, 'close', { signal: AbortSignal.timeout(8_000) });
    } finally {
      clearTimeout(force);
    }
  }
  if (serverPid) await waitForExit(serverPid);
}

beforeAll(async () => {
  root = await mkdtemp(path.join(tmpdir(), 'neuro-desktop-e2e-'));
  workspace = path.join(root, 'workspace');
  file = path.join(workspace, 'hello.txt');
  const state = path.join(root, 'state');
  await mkdir(workspace);
  await mkdir(state);
  // Do not inherit developer credentials, Git overrides, proxy settings or user profiles.
  env = {
    PATH: process.env.PATH,
    SystemRoot: process.env.SystemRoot,
    COMSPEC: process.env.COMSPEC,
    PATHEXT: process.env.PATHEXT,
    HOME: root,
    USERPROFILE: root,
    APPDATA: root,
    LOCALAPPDATA: root,
    XDG_CONFIG_HOME: root,
    XDG_CACHE_HOME: root,
    XDG_DATA_HOME: root,
    TMP: root,
    TEMP: root,
    TMPDIR: root,
    GIT_CONFIG_NOSYSTEM: '1',
    PYTHONUTF8: '1',
    PYTHONNOUSERSITE: '1',
    NEURO_CODE_HOME: state,
    NEURO_E2E_MOCK_KEY: mockKey,
    NO_PROXY: '127.0.0.1,localhost',
  };
  git('init', '--quiet');
  git('config', '--local', 'core.autocrlf', 'false');
  git('config', '--local', 'user.name', 'Desktop E2E');
  git('config', '--local', 'user.email', 'desktop@example.invalid');
  await writeFile(file, original);
  git('add', 'hello.txt');
  git('commit', '--quiet', '-m', 'Initial workspace');

  mock.listen(0, host);
  await once(mock, 'listening');
  const address = mock.address();
  if (!address || typeof address === 'string') throw new Error('Missing mock HTTP port');
  await writeFile(
    path.join(state, 'config.toml'),
    [
      '[routing]',
      'default = "e2e-mock"',
      '[providers.e2e-mock]',
      'protocol = "openai-chat"',
      'model = "e2e-model"',
      'base_url = "http://127.0.0.1:' + address.port + '/v1"',
      'api_key_env = "NEURO_E2E_MOCK_KEY"',
      '',
    ].join('\n'),
  );
  await startServer();
});

afterAll(async () => {
  chat?.close();
  terminal?.close();
  try {
    try {
      await vi.waitUntil(() => sockets.size === 0, { timeout: 3_000 });
    } finally {
      await stopServer();
    }
  } finally {
    await new Promise<void>((resolve) => {
      mock.close(() => resolve());
      mock.closeAllConnections();
    });
    if (root) await rm(root, { recursive: true, force: true, maxRetries: 5 });
  }
});

it('serves public health and requires the stdin bearer token for workspace metadata', async () => {
  expect(await http.getHealth()).toMatchObject({ status: 'ok', api_version: 'v1' });
  const url = http.baseUrl + '/api/v1/workspace';
  expect((await fetch(url)).status).toBe(401);
  expect((await fetch(url, { headers: { Authorization: 'Bearer wrong' } })).status).toBe(401);
  const diagnostics = await http.getDiagnostics();
  expect(await realpath(diagnostics.workspace)).toBe(await realpath(workspace));
  expect(diagnostics.providers.some((p) => p.has_api_key)).toBe(true);
  expect(JSON.stringify(diagnostics)).not.toContain(mockKey);
  expect(JSON.stringify(diagnostics)).not.toContain(token);
  const metadata = await http.getWorkspace();
  expect(await realpath(metadata.workspace)).toBe(await realpath(workspace));
  expect(metadata.interaction_mode).toBe('normal');
  expect((await http.getSettings()).state_dir).toBe(await realpath(path.join(root, 'state')));
});

it.each(['local', 'worktree'] as const)(
  'approves a streamed write, checks diff and undoes in %s mode',
  async (execution_mode) => {
    chatRequests.length = 0;
    const project = await http.createProject({ name: 'Smoke ' + execution_mode, cwd: workspace });
    const { session } = await http.createSession({ project_id: project.id, execution_mode });
    expect(session.project_id).toBe(project.id);
    expect(session.execution_mode).toBe(execution_mode);
    const target = path.join(session.cwd, 'hello.txt');
    if (execution_mode === 'worktree') {
      expect(session.worktree_state).toBe('ready');
      expect(session.worktree_branch).toMatch(/^neuro\//);
      expect(session.worktree_path).toBe(session.cwd);
      git('-C', session.cwd, 'switch', '-qc', 'feat/desktop-next');
      expect((await http.getSessionDetail(session.id)).session).toMatchObject({
        worktree_branch: 'feat/desktop-next',
        worktree_state: 'ready',
      });
      expect(await realpath(session.cwd)).not.toBe(await realpath(workspace));
    }
    const events: ServerEventEnvelope[] = [];
    const client = new SessionSocketClient({
      wsBaseUrl,
      token,
      sessionId: session.id,
      webSocketFactory,
      onEvent: (event) => events.push(event),
    });
    chat = client;
    const waitFor = (type: ServerEventEnvelope['type']) =>
      vi.waitUntil(
        () => {
          const failure = events.find((event) =>
            ['turn_failed', 'turn_cancelled', 'error', 'tool_failed'].includes(event.type),
          );
          if (failure) throw new Error(JSON.stringify(failure));
          return events.find((event) => event.type === type);
        },
        { timeout: 20_000 },
      );

    client.connect();
    await vi.waitUntil(() => client.getStatus() === 'connected', { timeout: 5_000 });
    expect(client.sendPrompt('Update hello.txt using write_file.')).toBe(true);
    const approval = await waitFor('approval_requested');
    expect(approval.payload).toMatchObject({ tool_name: 'write_file', call_id: callId });
    const approvalId = approval.payload?.approval_id;
    if (typeof approvalId !== 'string') throw new Error('Missing approval ID');
    expect(await readFile(target, 'utf8')).toBe(original);
    expect(client.sendApprovalResponse(approvalId, 'allow_once')).toBe(true);
    await waitFor('turn_completed');
    client.close();

    // v1 has no turn_started frame. The tool request must precede approval.
    const milestones = [
      'tool_requested',
      'approval_requested',
      'approval_resolved',
      'tool_completed',
      'text_delta',
      'turn_completed',
    ];
    const types = events.map((event) => event.type);
    expect([...new Set(types.filter((type) => milestones.includes(type)))]).toEqual(milestones);
    expect(events.find((event) => event.type === 'approval_resolved')?.payload).toMatchObject({
      approval_id: approvalId,
      allowed: true,
      decision: 'allow_once',
    });
    expect(events.find((event) => event.type === 'tool_completed')?.payload).toMatchObject({
      tool_name: 'write_file',
      call_id: callId,
      is_error: false,
    });
    const deltas = events.filter((event) => event.type === 'text_delta');
    expect(deltas.map((event) => event.payload?.text).join('')).toBe(reply);
    expect(chatRequests).toEqual(['write', 'reply']);
    expect(await readFile(target, 'utf8')).toBe(updated);

    const diff = await http.getSessionDiff(session.id);
    expect(diff.files).toContainEqual(
      expect.objectContaining({ path: 'hello.txt', status: 'modified' }),
    );
    if (execution_mode === 'worktree') {
      expect(lastPromptContext).toContain('isolated managed Git worktree');
      expect(lastPromptContext).toContain('feat/desktop-next');
      expect(await readFile(file, 'utf8')).toBe(original);
      expect(git('status', '--porcelain')).toBe('');
    }
    expect(git('-C', session.cwd, 'diff', '--', 'hello.txt')).toContain('+updated by e2e');
    expect((await http.getSessionUndo(session.id)).available).toBe(true);
    expect((await http.executeSessionUndo(session.id)).rolled_back).toBe(true);
    expect(await readFile(target, 'utf8')).toBe(original);
    expect(git('status', '--porcelain')).toBe('');
    expect(git('-C', session.cwd, 'status', '--porcelain')).toBe('');
    if (execution_mode === 'worktree') {
      const id = session.worktree_id;
      if (!id) throw new Error('Missing worktree ID');
      expect(await http.getWorktree(id)).toMatchObject({ session_id: session.id, is_dirty: false });
      await http.deleteWorktree(id);
      expect(existsSync(session.cwd)).toBe(false);
      expect((await http.listWorktrees()).worktrees).toEqual([]);
    }
  },
);

it('previews a committed change and applies it to local without moving HEAD', async () => {
  const { session } = await http.createSession({ execution_mode: 'worktree' });
  const id = session.worktree_id!;
  const head = git('rev-parse', 'HEAD').trim();
  await writeFile(path.join(session.cwd, 'hello.txt'), updated);
  git('-C', session.cwd, 'commit', '-qam', 'update hello');
  const diff = await http.getSessionDiff(session.id, 'baseline');
  expect(diff.base_commit_sha).toBe(head);
  expect(diff.files).toContainEqual(
    expect.objectContaining({ path: 'hello.txt', additions: 1, deletions: 1 }),
  );
  expect(await http.applyWorktree(id)).toEqual({
    worktree_id: id,
    applied: true,
    files: ['hello.txt'],
  });
  expect(await readFile(file, 'utf8')).toBe(updated);
  expect(git('rev-parse', 'HEAD').trim()).toBe(head);
  expect(git('diff', '--cached')).toBe('');
  git('restore', '--', 'hello.txt');
  await http.deleteWorktree(id);
});

it('executes input on a real PTY, resizes and exits the shell', async () => {
  const { terminal_id, process_id } = await http.createTerminal({ args: windows ? ['/d'] : [] });
  let output = '';
  let error: string | undefined;
  const client = new TerminalSocketClient({
    wsBaseUrl,
    token,
    terminalId: terminal_id,
    webSocketFactory,
    onOutput: (event) => {
      output += event.data;
    },
    onError: (event) => {
      error = event.message;
    },
  });
  terminal = client;
  client.connect();
  // Split the marker in the input so a local PTY echo cannot pass the assertion.
  const command = windows ? 'echo NEURO_E2E_TERMINAL^_OK\r' : "echo NEURO_E2E_TERMINAL''_OK\r";
  await vi.waitUntil(() => client.sendInput(command), { timeout: 5_000 });
  await vi.waitFor(
    () => {
      expect(error).toBeUndefined();
      expect(stripVTControlCharacters(output)).toContain('NEURO_E2E_TERMINAL_OK');
    },
    { timeout: 10_000 },
  );
  expect(client.sendResize(100, 32)).toBe(true);
  expect(client.sendInput('exit 0\r')).toBe(true);
  // ConPTY can keep its output pipe open after cmd.exe exits.
  await waitForExit(process_id);
  expect(error).toBeUndefined();
  client.close();
});

it('edits user MCP, scoped skills and indexed project memory through the sidecar', async () => {
  const name = 'e2e-managed';
  const profile = await http.createMcp({
    name,
    transport: 'stdio',
    command: 'node',
    enabled: false,
    env: { ACCESS_TOKEN: 'fixture-secret' },
  });
  expect(profile.env_keys).toEqual(['ACCESS_TOKEN']);
  expect(JSON.stringify(profile)).not.toContain('fixture-secret');
  await http.updateMcp(name, { args: ['--version'], env: { ACCESS_TOKEN: '' } });
  expect((await http.reloadExtensions()).mcp_servers).toMatchObject([
    { name, enabled: false, args: ['--version'] },
  ]);
  await http.deleteMcp(name);

  const skill = { name, scope: 'workspace', description: 'Smoke', content: 'Original' } as const;
  await http.createSkill(skill);
  await http.updateSkill(skill.scope, name, { description: 'New', content: 'Revised' });
  expect((await http.getSkill(skill.scope, name)).content).toBe('Revised');
  expect((await http.reloadExtensions()).skills).toMatchObject([{ name, source: skill.scope }]);
  await http.deleteSkill(skill.scope, name);
  expect(await http.getExtensions()).toMatchObject({ skills: [], mcp_servers: [] });

  const project = await http.createProject({ name: 'Memory smoke', cwd: workspace });
  const memory = await http.createMemory(
    { name: 'Reminder', description: 'Smoke', content: 'First' },
    project.id,
  );
  const index = path.join(root, 'state', 'project-memory', project.id, 'MEMORY.md');
  await http.updateMemory(memory.id, { name: 'Edited', content: 'Second' }, project.id);
  expect((await http.getMemory(memory.id, project.id)).content).toBe('Second');
  expect(await readFile(index, 'utf8')).toContain('Edited');
  await http.deleteMemory(memory.id, project.id);
  expect((await http.listMemory(project.id)).memories).toEqual([]);
  expect(existsSync(index)).toBe(false);
  expect(git('status', '--porcelain')).toBe('');
});

it('restores code and conversation to before the second turn, then resends on the same socket', async () => {
  const { session } = await http.createSession({});
  const events: ServerEventEnvelope[] = [];
  const client = new SessionSocketClient({
    sessionId: session.id,
    wsBaseUrl,
    token,
    webSocketFactory,
    onEvent: (event) => events.push(event),
  });
  chat = client;
  client.connect();
  await vi.waitUntil(() => client.getStatus() === 'connected', { timeout: 5000 });
  const waitFor = (type: ServerEventEnvelope['type']) =>
    vi.waitUntil(
      () => {
        const failure = events.find((e) =>
          ['error', 'turn_failed', 'turn_cancelled', 'tool_failed'].includes(e.type),
        );
        if (failure) throw new Error(JSON.stringify(failure));
        return events.find((e) => e.type === type);
      },
      { timeout: 30000 },
    );
  async function send(round: number) {
    events.length = 0;
    expect(client.sendPrompt('Checkpoint round ' + round)).toBe(true);
    if (round === 1) {
      const request = (await waitFor('approval_requested')).payload as ApprovalRequestedPayload;
      const scope = request.scope_candidates?.find(
        (candidate) => candidate.pattern === 'workspace_edits',
      );
      if (!scope) throw new Error('Missing workspace edit scope');
      expect(
        client.sendApprovalResponse(request.approval_id, 'allow_session', undefined, scope.id),
      ).toBe(true);
      expect((await waitFor('approval_resolved')).payload).toMatchObject({
        decision: 'allow_session',
        scope,
      });
    }
    await waitFor('turn_completed');
    if (round !== 1)
      expect(events.some((event) => event.type === 'approval_requested')).toBe(false);
    expect(await readFile(file, 'utf8')).toBe('Checkpoint round ' + round + '\n');
  }
  for (const round of [1, 2, 3]) await send(round);
  const { checkpoints } = await http.getCheckpoints(session.id);
  expect(checkpoints.map((n) => n.prompt_preview)).toEqual([
    'Checkpoint round 3',
    'Checkpoint round 2',
    'Checkpoint round 1',
  ]);
  const result = await http.restoreCheckpoint(session.id, checkpoints[1]!.checkpoint_id, {
    mode: 'code_and_conversation',
  });
  expect(result).toMatchObject({
    restored_prompt: 'Checkpoint round 2',
    restored_files: ['hello.txt'],
    rolled_back_turns: 2,
  });
  expect(await readFile(file, 'utf8')).toBe('Checkpoint round 1\n');
  const userMessages = async () =>
    (await http.getSessionDetail(session.id)).messages
      .filter((m) => m.role === 'user')
      .map((m) => m.content);
  expect(await userMessages()).toEqual(['Checkpoint round 1']);
  await send(2);
  client.close();
  expect(await userMessages()).toEqual(['Checkpoint round 1', 'Checkpoint round 2']);
  await http.restoreCheckpoint(session.id, checkpoints[2]!.checkpoint_id, { mode: 'code_only' });
  expect(await readFile(file, 'utf8')).toBe(original);
  expect(git('status', '--porcelain')).toBe('');
}, 150_000);

it('keeps two PTYs independent and deletes only the selected shell', async () => {
  const opened: {
    id: string;
    pid: number;
    socket: TerminalSocketClient;
    log: string;
    closed: boolean;
  }[] = [];
  async function start(title: string) {
    const { terminal_id: id, process_id: pid } = await http.createTerminal({
      title,
      args: windows ? ['/d'] : [],
    });
    const entry = {
      id,
      pid,
      log: '',
      closed: false,
      socket: new TerminalSocketClient({
        terminalId: id,
        wsBaseUrl,
        token,
        webSocketFactory,
        onOutput: (event) => {
          entry.log += event.data;
        },
        onClose: () => {
          entry.closed = true;
        },
      }),
    };
    opened.push(entry);
    entry.socket.connect();
    return entry;
  }
  async function echo(entry: (typeof opened)[number], mark: string) {
    const cmd = windows ? 'echo RUNS^_' + mark + '\r' : "echo RUNS''_" + mark + '\r';
    await vi.waitUntil(() => entry.socket.sendInput(cmd), { timeout: 5000 });
    await vi.waitUntil(() => stripVTControlCharacters(entry.log).includes('RUNS_' + mark), {
      timeout: 10000,
    });
  }
  try {
    const left = await start('left');
    const right = await start('right');
    await Promise.all([echo(left, 'LEFT'), echo(right, 'RIGHT')]);
    expect(left.log).not.toContain('RUNS_RIGHT');
    expect(right.log).not.toContain('RUNS_LEFT');
    const running = async () =>
      (await http.getTerminals()).terminals
        .filter((t) => t.status === 'running')
        .map((t) => t.terminal_id);
    expect(await running()).toEqual(expect.arrayContaining([left.id, right.id]));
    // Read the close frame while the DELETE handler waits for its peer.
    await http.deleteTerminal(left.id);
    await vi.waitUntil(() => left.closed, { timeout: 5000 });
    await waitForExit(left.pid);
    expect(await running()).not.toContain(left.id);
    expect(await running()).toContain(right.id);
    await echo(right, 'SURVIVED');
  } finally {
    for (const entry of opened) {
      entry.socket.close();
      if ((await http.getTerminals()).terminals.some((t) => t.terminal_id === entry.id))
        await http.deleteTerminal(entry.id);
      await waitForExit(entry.pid);
    }
  }
});

it('discovers composer files and commands and stages an image in isolated state', async () => {
  const dir = path.join(workspace, '.neuro-code', 'commands');
  await mkdir(dir, { recursive: true });
  await writeFile(path.join(dir, 'review.md'), 'Review $ARGUMENTS');
  expect((await http.searchFiles('hlo')).files).toContain('hello.txt');
  expect((await http.getCommands()).commands).toContainEqual(
    expect.objectContaining({ name: 'review', source: 'workspace', template: 'Review $ARGUMENTS' }),
  );
  const data =
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';
  const image = await http.uploadAttachment({ filename: 'shot.png', mime_type: 'image/png', data });
  expect(await realpath(path.dirname(image.path))).toBe(
    await realpath(path.join(root, 'state', 'desktop-uploads')),
  );
  expect(await readFile(image.path)).toEqual(Buffer.from(data, 'base64'));

  const { session } = await http.createSession({});
  const events: ServerEventEnvelope[] = [];
  const client = new SessionSocketClient({
    sessionId: session.id,
    wsBaseUrl,
    token,
    webSocketFactory,
    onEvent: (event) => events.push(event),
  });
  chat = client;
  client.connect();
  try {
    await vi.waitUntil(() => client.getStatus() === 'connected', { timeout: 5000 });
    expect(
      client.sendPrompt('Describe this screenshot', [
        { path: image.path, filename: image.filename },
      ]),
    ).toBe(true);
    await vi.waitUntil(
      () => {
        const failure = events.find((event) =>
          ['turn_failed', 'error', 'approval_requested'].includes(event.type),
        );
        if (failure) throw new Error(JSON.stringify(failure));
        return events.some((event) => event.type === 'turn_completed');
      },
      { timeout: 30000 },
    );
    const detail = await http.getSessionDetail(session.id);
    const attachment = detail.messages.find((message) => message.role === 'user')?.attachments?.[0];
    expect(attachment).toMatchObject({
      kind: 'image',
      filename: 'shot.png',
      mime_type: 'image/png',
      available: true,
      size_bytes: Buffer.from(data, 'base64').length,
    });
    const blob = await http.getSessionAttachment(session.id, attachment!.attachment_id);
    expect(Buffer.from(await blob.arrayBuffer())).toEqual(Buffer.from(data, 'base64'));
  } finally {
    client.close();
  }
});
