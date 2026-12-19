/**
 * Python ``neuro-code server`` sidecar process lifecycle manager.
 *
 * Strictly passes the per-launch 256-bit authentication token over stdin (never
 * via CLI argv), parses the single-line JSON ready handshake on stdout, routes
 * stderr to main-process stderr logs, and guarantees child process cleanup.
 */

import { type ChildProcess, spawn } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { release } from 'node:os';
import type { DesktopServerConnection, SidecarDiagnostics } from './bridge';
import { redactText } from './redaction';

export class SidecarLog {
  private readonly entries: SidecarDiagnostics['logs'] = [];
  private readonly secrets = Object.entries(process.env)
    .filter(([key]) => /key|token|password|secret|proxy|passwd|authorization/i.test(key))
    .map(([, value]) => value)
    .filter((v): v is string => !!v);

  record(line: string, token?: string) {
    const message = redactText(line, token ? [token, ...this.secrets] : this.secrets).slice(
      0,
      1500,
    );
    this.entries.push({ timestamp: new Date().toISOString(), message });
    if (this.entries.length > 500) this.entries.shift();
  }
  snapshot() {
    return this.entries.slice();
  }

  // Buffer complete lines to avoid splitting a credential at a pipe boundary.
  capture(stderr: NodeJS.ReadableStream, token: string) {
    let partial = '';
    let oversized = false;
    stderr.setEncoding('utf8');
    const finish = () => {
      if (oversized) this.record('[oversized stderr line omitted]');
      else if (partial.trim()) this.record(partial.trimEnd(), token);
      partial = '';
      oversized = false;
    };
    stderr.on('data', (text: string) => {
      const lines = text.split('\n');
      lines.forEach((part, index) => {
        if (index) finish();
        if (partial.length + part.length > 8192) oversized = true;
        if (!oversized) partial += part;
      });
    });
    stderr.once('end', finish);
  }
}

export interface ReadyHandshake {
  event: 'ready';
  host: string;
  port: number;
  pid: number;
  api_version: string;
}

export interface SidecarOptions {
  workspace: string;
  sandbox?: string;
  repoRoot?: string;
  startupTimeoutMs?: number;
}

export class PythonServerSidecar {
  private child: ChildProcess | null = null;
  private connection: DesktopServerConnection | null = null;
  private workspace: string;
  private readonly sandbox: string | undefined;
  private readonly repoRoot: string;
  private readonly startupTimeoutMs: number;
  private stopping = false;
  private pending: PythonServerSidecar | null = null;

  getSidecarDiagnostics(): SidecarDiagnostics {
    const alive = this.child && this.child.exitCode === null && this.child.signalCode === null;
    return {
      status: this.pending
        ? 'switching'
        : !alive
          ? 'stopped'
          : this.connection
            ? 'running'
            : 'starting',
      electron: process.versions.electron ?? 'unknown',
      node: process.versions.node,
      platform: process.platform,
      osRelease: release(),
      logs: this.log.snapshot(),
    };
  }

  constructor(
    options: SidecarOptions,
    private readonly log = new SidecarLog(),
  ) {
    this.workspace = path.resolve(options.workspace);
    this.sandbox = options.sandbox;
    this.repoRoot = options.repoRoot
      ? path.resolve(options.repoRoot)
      : path.resolve(__dirname, '../..');
    this.startupTimeoutMs = options.startupTimeoutMs ?? 30_000;
  }

  getConnection(): DesktopServerConnection {
    if (!this.connection) {
      throw new Error('Neuro Code Python server sidecar is not running');
    }
    return this.connection;
  }

  async start(): Promise<DesktopServerConnection> {
    if (this.connection && this.child && this.child.exitCode === null) {
      return this.connection;
    }
    this.stopping = false;
    const token = crypto.randomBytes(32).toString('hex');
    const { command, args, cwd } = this.buildLaunchCommand();

    this.log.record('Starting sidecar');
    const child = spawn(command, args, {
      cwd,
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
      env: {
        ...process.env,
        PYTHONUTF8: '1',
      },
    });
    this.child = child;

    child.once('exit', (code, signal) =>
      this.log.record('Sidecar exit code=' + String(code) + ' signal=' + String(signal)),
    );
    child.once('error', () => this.log.record('Sidecar process error'));
    if (child.stderr) {
      this.log.capture(child.stderr, token);
      child.stderr.on('data', (text: string) => {
        for (const line of text.split(/\r?\n/)) {
          if (line.trim()) {
            process.stderr.write(`[neuro-server] ${line}\n`);
          }
        }
      });
    }

    // Write token over stdin and close write end immediately so argv never leaks it.
    if (!child.stdin || !child.stdout) {
      await this.stop();
      throw new Error('Failed to open stdio pipes for Python server sidecar');
    }
    child.stdin.write(`${token}\n`, 'utf-8');
    child.stdin.end();

    const ready = await this.waitForHandshake(child).catch(async (error: unknown) => {
      await this.stop();
      throw error;
    });
    this.log.record('Sidecar ready');
    const formattedHost =
      ready.host.includes(':') && !ready.host.startsWith('[') ? `[${ready.host}]` : ready.host;

    this.connection = {
      baseUrl: `http://${formattedHost}:${ready.port}`,
      wsBaseUrl: `ws://${formattedHost}:${ready.port}`,
      token,
      workspace: this.workspace,
      platform: process.platform,
    };
    return this.connection;
  }

  async restart(newWorkspace: string): Promise<DesktopServerConnection> {
    if (this.pending) throw new Error('Workspace switch in progress');
    if (!path.isAbsolute(newWorkspace)) throw new Error('Invalid workspace');
    const root = await fs.promises.realpath(newWorkspace);
    if (path.relative(root, newWorkspace) || !(await fs.promises.stat(root)).isDirectory())
      throw new Error('Invalid workspace');
    await fs.promises.access(root, fs.constants.R_OK | fs.constants.X_OK);
    if (this.pending || this.stopping) throw new Error('Workspace switch in progress');
    this.log.record('Restarting sidecar');
    // Keep the current workspace and credentials alive until the new handshake succeeds.
    const next = new PythonServerSidecar(
      {
        workspace: newWorkspace,
        sandbox: this.sandbox,
        repoRoot: this.repoRoot,
        startupTimeoutMs: this.startupTimeoutMs,
      },
      this.log,
    );
    this.pending = next;
    try {
      const connection = await next.start();
      if (this.pending !== next) throw new Error('Workspace switch cancelled');
      await this.stopChild();
      if (this.pending !== next) throw new Error('Workspace switch cancelled');
      this.stopping = false;
      this.workspace = next.workspace;
      this.child = next.child;
      this.connection = connection;
      return connection;
    } catch (error) {
      this.log.record('Sidecar switch failed');
      await next.stop();
      throw error;
    } finally {
      this.pending = null;
    }
  }

  async stop(): Promise<void> {
    const pending = this.pending;
    this.pending = null;
    await Promise.all([pending?.stop(), this.stopChild()]);
  }

  private async stopChild(): Promise<void> {
    if (this.stopping) {
      return;
    }
    this.stopping = true;
    const child = this.child;
    this.child = null;
    this.connection = null;

    if (!child || child.exitCode !== null || child.signalCode !== null) {
      return;
    }

    await new Promise<void>((resolve) => {
      let settled = false;
      const done = () => {
        if (!settled) {
          settled = true;
          clearTimeout(forceTimer);
          resolve();
        }
      };
      child.once('exit', done);

      const forceTimer = setTimeout(() => {
        if (child.exitCode === null) {
          if (process.platform === 'win32' && child.pid) {
            const killer = spawn('taskkill', ['/pid', String(child.pid), '/t', '/f'], {
              windowsHide: true,
              stdio: 'ignore',
            });
            killer.once('exit', done);
            killer.once('error', done);
          } else {
            try {
              child.kill('SIGKILL');
            } catch {
              // Ignore already-exited errors.
            }
            done();
          }
        }
      }, 3_000);

      try {
        child.kill('SIGTERM');
      } catch {
        done();
      }
    });
  }

  private buildLaunchCommand(): { command: string; args: string[]; cwd: string } {
    const serverArgs = [
      'server',
      '--host',
      '127.0.0.1',
      '--port',
      '0',
      '--workspace',
      this.workspace,
      '--token-stdin',
    ];
    if (this.sandbox) {
      serverArgs.push('--sandbox', this.sandbox);
    }

    const customBinary = process.env.NEURO_SERVER_BIN?.trim();
    if (customBinary) {
      return {
        command: customBinary,
        args: serverArgs,
        cwd: this.workspace,
      };
    }

    // Prefer the local repository virtualenv Python directly when present so
    // Windows sidecar launches never fail with os error 32 when `uv run` tries
    // to re-sync/replace `neuro-code.exe` while another instance is running.
    const venvPython =
      process.platform === 'win32'
        ? path.join(this.repoRoot, '.venv', 'Scripts', 'python.exe')
        : path.join(this.repoRoot, '.venv', 'bin', 'python');
    if (fs.existsSync(venvPython)) {
      return {
        command: venvPython,
        args: ['-m', 'neuro_code', ...serverArgs],
        cwd: this.repoRoot,
      };
    }

    // Fallback when no local `.venv` exists yet: launch via uv from the Python repository root.
    return {
      command: 'uv',
      args: ['run', 'neuro-code', ...serverArgs],
      cwd: this.repoRoot,
    };
  }

  private waitForHandshake(child: ChildProcess): Promise<ReadyHandshake> {
    return new Promise<ReadyHandshake>((resolve, reject) => {
      if (!child.stdout) {
        reject(new Error('Python server sidecar stdout is unavailable'));
        return;
      }

      const rl = readline.createInterface({ input: child.stdout });
      let settled = false;

      const finish = (fn: () => void) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        rl.close();
        fn();
      };

      const timer = setTimeout(() => {
        finish(() => {
          this.log.record('Sidecar handshake timed out');
          reject(
            new Error(
              `Timed out after ${this.startupTimeoutMs}ms waiting for neuro-code server ready handshake`,
            ),
          );
        });
      }, this.startupTimeoutMs);

      child.once('error', (error) => {
        finish(() => reject(new Error(`Failed to spawn neuro-code server: ${error.message}`)));
      });

      child.once('exit', (code, signal) => {
        finish(() =>
          reject(
            new Error(
              `neuro-code server exited before ready handshake (code=${String(code)}, signal=${String(signal)})`,
            ),
          ),
        );
      });

      rl.on('line', (line) => {
        const trimmed = line.trim();
        if (!trimmed) return;
        try {
          const parsed = JSON.parse(trimmed) as Partial<ReadyHandshake>;
          if (
            parsed.event === 'ready' &&
            typeof parsed.host === 'string' &&
            typeof parsed.port === 'number' &&
            typeof parsed.pid === 'number' &&
            parsed.api_version === 'v1'
          ) {
            finish(() => resolve(parsed as ReadyHandshake));
          }
        } catch {
          // Ignore non-JSON preamble lines if any.
        }
      });
    });
  }
}
