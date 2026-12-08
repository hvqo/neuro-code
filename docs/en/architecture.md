# Neuro Code Architecture

Neuro Code is a Python-native modular monolith for agentic coding. All inbound
surfaces (headless CLI, local Desktop Server HTTP+WS daemon, and partial ACP v1)
share one typed, event-driven runtime and never assemble concrete infrastructure
directly.

Public identifiers follow the Neuro Code namespace
([ADR 0013](adr/0013-neuro-code-namespace.md)).

## System Boundary

**Owned by Neuro Code**

- Local coding-agent orchestration: headless CLI, loopback Desktop Server
  (`neuro-code server` paired with the Electron + React/TS app in `desktop/`),
  and partial ACP v1 endpoints (`stdio` and bounded WebSocket bridge).
- Agent turn loop, tool scheduling, permission policy/approval, workspace path
  enforcement, OS child sandboxes, and background/interactive terminal process
  trees.
- Model provider adapters, pre-output failover, context compaction, Project
  Memory, SQLite session persistence, managed Git worktrees, workspace turn
  checkpoints, read-only parallel subagents, read-only LSP, and MCP clients.

**Explicitly outside the boundary**

- Hosted model inference, training, proprietary cloud relays, or remote web
  dashboard backends.
- Cloud-only capabilities enter through explicit adapters and fail closed or
  report unavailable rather than simulating success.

## Six-Layer Dependency Architecture

```text
interfaces ------> application ------> domain
                         |
                         +-----------> application/ports <------- infrastructure

bootstrap ------> interfaces + application + infrastructure
domain + application + infrastructure + interfaces ------> shared
```

Layer boundaries and acyclicity are enforced statically by AST checks in
`tests/architecture/test_dependencies.py` and lazy-import checks in
`tests/architecture/test_import_contracts.py`:

| Layer | Package | Responsibility | Allowed internal imports |
| --- | --- | --- | --- |
| Domain | `neuro_code.domain` | Pure immutable values, rules, and state models | `domain`, `shared` |
| Ports | `neuro_code.application.ports` | Narrow typed contracts for outbound/inbound seams | `ports`, `domain`, `shared` |
| Application | `neuro_code.application` | Runtime loop, sessions, permissions, memory, workflows | `application`, `ports`, `domain`, `shared` |
| Infrastructure | `neuro_code.infrastructure` | Providers, SQLite/JSON stores, tools, OS sandboxes, Git/LSP/MCP/web | `infrastructure`, `ports`, `domain`, `shared` |
| Interfaces | `neuro_code.interfaces` | Inbound `cli`, `server`, and `acp` adapters | `interfaces`, `application`, `ports`, `domain`, `shared` |
| Bootstrap | `neuro_code.bootstrap` | Config loading, factories, `ApplicationComposition`, entrypoints | All layers |
| Shared | `neuro_code.shared` | Cross-cutting primitives (`errors`, `async_utils`, `redaction`, `limits`, `ui_language`) | `shared` |

External payloads are validated at adapter edges; frozen dataclasses and enums
cross internal boundaries. `neuro_code.bootstrap.entrypoints` is the sole lazy
process launcher, and `neuro_code.bootstrap.composition.ApplicationComposition`
owns shared process resources and shutdown.

## Core Runtime Event Flow

`AgentConversation` (`neuro_code.application.sessions.conversation`) serializes
turns above single-turn `AgentRuntime` (`neuro_code.application.runtime.agent`)
and `AgentLoop` (`neuro_code.application.runtime.agent_loop`). Every turn emits
an append-only stream of typed `AgentEvent` records:

```text
User prompt / attachment
  -> Context preparation (ordered SessionItems, Project Memory recall,
     AGENTS.md & skill metadata, Working Set, microcompaction / auto-compaction)
  -> Model step (ModelProvider streaming text/reasoning/tool calls;
     pre-output failover across candidate profiles on eligible failures)
  -> Tool pipeline (schema check -> workspace path plan -> PermissionManager
     & PermissionBroker -> LocalProcessSandbox / tool execution ->
     bounded output artifacts & redaction -> ToolResultGuard)
  -> Tool results appended (repeat model step within execution budget,
     or verification-gated final response)
  -> Atomic SessionStore.finalize_turn (TURN_COMPLETED event, ordered items,
     FTS5 index update, optional execution record)
```

Key runtime invariants:

- **Stream vs. truth**: Streamed deltas drive UI responsiveness; terminal
  `ModelCompleted` payloads provide the persisted/model-facing truth alongside
  preserved provider-native items.
- **Balanced tool history**: Every persisted assistant tool call has exactly one
  matching tool result; cancellation records error results for active and
  remaining calls in the batch, terminates owned child processes, commits a
  terminal failure, and reloads durable state before the next turn.
- **Provider-hosted vs. local tools**: Provider-hosted tools emit
  `backend_tool_started`/`backend_tool_completed` and never enter local
  `PermissionManager` or `ToolRegistry`.
- **Owned async work**: Background shell tasks are scoped per conversation
  binding under `BackgroundTaskSupervisor`, never fire-and-forget, and are
  terminated on binding replacement or process shutdown. Unreported terminal
  tasks surface as metadata-only completion reminders at explicit model steps.
- **Context management**: Deterministic microcompaction, conservative preflight
  guards, provider-backed durable context compaction, automatic fresh-context
  rollover, and cross-session Project Memory keep long sessions within budget.

## Security Boundaries

Workspace identity, permission policy, and OS sandboxing are strictly separate
decisions:

1. **Workspace boundary**: Structured filesystem tools resolve targets through
   canonical `FilesystemAccessPlan` checks inside the launch workspace and
   explicitly configured additional roots. `..` traversal and symlink/reparse
   escapes are rejected fail-closed.
2. **Permission boundary**: `PermissionManager`
   (`neuro_code.application.permissions.policy`) evaluates deny/ask/allow rules
   before any side effect. Explicit `deny` overrides allow rules and bypass
   modes; headless runs deny unresolved `ask` prompts. `PermissionBroker`
   (`neuro_code.application.permissions.broker`) maintains memory-only
   exact-action approvals and typed scoped session grants (`WORKSPACE_EDITS`,
   `COMMAND_FAMILY`) bound to session ID and canonical primary root.
3. **OS sandbox boundary**: Sessions record a fixed sandbox profile (`off`,
   `workspace`, `read-only`, or `strict`) enforced on creation and resume. All
   model-controlled child processes (Bash, background tasks, stdio MCP,
   interactive PTY/ConPTY) pass through `LocalProcessSandbox` (audited by
   `tests/architecture/test_process_creation_boundary.py`):
   - **Linux**: Bubblewrap (`bwrap`) with PID namespace lifecycle containment
     and network namespace removal for `read-only`/`strict`.
   - **macOS**: Seatbelt (`sandbox-exec`) profiles.
   - **Windows**: Native restricted token, capability ACLs, SID-scoped offline
     Firewall rule, `WindowsJobObject`, and ConPTY.
   - Unsupported explicit profiles always fail closed; `off` provides process
     tree cleanup only and no OS isolation.
4. **Secret & redaction boundary**: API keys and proxy URLs live in environment
   variables or owner-private credential files outside the workspace. Secrets
   are scrubbed from inspection output, tool results, events, logs, and errors,
   and child shells never inherit configured provider or proxy credentials.

## Persistence & Storage

`SqliteSessionStore` (`neuro_code.infrastructure.persistence.sqlite_session`) is
the canonical transactional session store (current Session Store schema is 1;
constant in `neuro_code.infrastructure.persistence.sqlite_session_constants`).
It runs in WAL mode with `ON DELETE CASCADE` and stores:

- Ordered `SessionItem` history, append-only `AgentEvent` logs, session titles,
  and an FTS5 title/content index (visible projections only).
- Fixed sandbox profile metadata, namespaced external aliases (ACP), structured
  plans, session tasks, plan comments, last terminal execution records,
  background wake state, subagent links, durable compaction items, turn-attempt
  recovery indices, and structured Working Sets.
- JSON export uses schema version 4 (`conversation_items` + `messages` +
  `events`); Markdown export renders visible transcript sections.

Auxiliary local stores remain decoupled behind application ports:
`FileToolOutputArtifactStore` (bounded large tool outputs),
`SqliteManagedWorktreeStore` (managed Git worktree metadata),
`JsonProviderSettingsStore` (user-managed provider profiles/credentials), and
`JsonUiPreferencesStore` (desktop UI preferences/themes).

## Extension & Integration Mechanisms

- **Model providers**: Named `ProviderProfile`s decouple user configuration from
  wire protocols (`openai-chat`, `openai-responses`, `anthropic-messages`,
  `gemini-generate-content`) and explicit dialects (`xai`, `deepseek-v4`).
  Pre-output failover, typed `ProviderFailure` classification, circuit/retry
  policy, and shared `HttpClientPolicy` apply uniformly across adapters.
- **Built-in coding tools**: Bounded file read/search (`read_file`,
  `list_dir`, `glob`, `grep`), `write_file`, exact/tolerant `search_replace`
  and `apply_patch` editing, workspace turn checkpoints and `/undo`, Bash +
  optional background/interactive terminal tools, plan tools, and optional
  hosted/Brave web search and safe web fetch.
- **Managed Git worktrees**: `WorktreeApplicationService`
  (`neuro_code.application.worktrees.service`) manages isolated Git worktrees
  for parallel workspace tasks with cross-process SQLite coordination.
- **Read-only parallel subagents**: Main agents, CLI (`neuro subagent`),
  Desktop Server, and ACP share one isolated read-only subagent runtime
  (`depth=1`, non-recursive, workspace/sandbox-capped) with resume/fork/delete
  lifecycle controls.
- **MCP**: User/project `[mcp.servers.<name>]` config and ACP session-owned MCP
  servers support `stdio`, Streamable HTTP, and legacy SSE transports with
  bounded discovery, permission gating, and per-call error isolation.
- **Partial ACP v1**: `neuro-code acp` exposes workspace-bound session,
  permission, capability-gated client filesystem/terminal, and bounded private
  extensions over `stdio` or WebSocket.
- **Read-only LSP & repository discovery**: Optional read-only LSP semantic
  navigation (`lsp` tool) plus deterministic, symlink-safe discovery of
  `AGENTS.md` instructions and `SKILL.md` skills (`LOCAL`, `REPO`, `USER`).

## Architecture Decision Records

Historical and active design decisions live in [`docs/en/adr/`](adr/). Add a
new English-only ADR only when changing an architectural boundary, persistence
schema, or external protocol contract.
