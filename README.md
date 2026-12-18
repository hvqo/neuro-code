# Neuro Code

[English](README.md) · [简体中文](docs/zh-CN/README.md)

[![CI](https://github.com/hvqo/neuro-code/actions/workflows/ci.yml/badge.svg)](https://github.com/hvqo/neuro-code/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB.svg)](pyproject.toml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-2F5D50.svg)](LICENSE)
[![Status: pre-alpha](https://img.shields.io/badge/status-pre--alpha-orange.svg)](#project-status)

Neuro Code is a Python-native coding agent with a local desktop app, HTTP/WebSocket daemon, headless CLI, and partial ACP v1 endpoint. It helps developers inspect, edit, and test a codebase through a model-driven workflow while keeping local actions inside explicit workspace, permission, and sandbox boundaries.

Named provider profiles and durable sessions make the workflow adaptable across supported model services without tying the runtime to a single hosted provider.

## Why Neuro Code?

- **Agentic coding workflow** — Move from a prompt to repository inspection, bounded file edits, command execution, and iterative results in one agent loop.
- **Provider flexibility** — Connect named profiles to supported model services and switch the active profile per run or from Desktop Settings.
- **Explicit control** — Side-effecting tools pass through permission policy and workspace checks; optional OS-level child sandboxes constrain approved local work.
- **Durable sessions** — Continue, search, rename, fork, and export conversations backed by SQLite, with workspace, provider, and sandbox checks on resume.

## Quick Start

Neuro Code is pre-alpha and is currently run from a source checkout. Python 3.12 or newer is required; this setup uses [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/hvqo/neuro-code.git
cd neuro-code
uv sync --extra dev
uv run neuro-code -p "Explain this repository"
```

Start the local desktop HTTP + WebSocket daemon (`neuro-code server`) or launch the Electron + React desktop app under `desktop/`:

```bash
cd desktop
npm install
npm run dev
```

## Core capabilities

- **Coding workflow** — The desktop app, local daemon, headless CLI, and ACP share one event-driven runtime. Built-in tools cover bounded file inspection and search, `write_file`, `apply_patch` and exact `search_replace` editing, workspace `/undo` rollback, Bash, background tasks, plans, and model-invocable parallel read-only `subagent` research.
- **Model providers** — Named profiles use OpenAI Responses, OpenAI-compatible Chat, Anthropic Messages, or Gemini adapters, with provider- and model-specific capability checks.
- **Tools** — Repository and shell tools are built in; optional web search, public web fetch, read-only LSP, and local/remote MCP server integrations are available for supported configurations.
- **Sessions & memory** — SQLite-backed sessions support resume, workspace-scoped search, titles, fork, Markdown/JSON export, durable plan/task metadata, Project Memory extraction/recall, and automatic context compaction.
- **Desktop & Local Server** — `neuro-code server` exposes a loopback-only authenticated HTTP + WebSocket API (`contracts/server-schemas.json`) paired with the Electron + React/TypeScript workbench in `desktop/` (streaming conversation, inline approvals, Diff/Terminal/Plan/Trace workbench, and full-screen Settings).

For a local `0.1.0a1` wheel/sdist build and clean-install check, follow the
[preview release candidate procedure](docs/en/release-candidate.md). No public
package has been published yet.

## Safety & Control

- **Workspace boundary** — Structured filesystem operations resolve targets inside the launch workspace and any explicitly configured roots; link-like escapes are rejected.
- **Permission boundary** — Deny/ask/allow rules gate side-effecting tools. Explicit deny remains authoritative, and unresolved approval requests are denied in headless mode.
- **Sandbox boundary** — `off`, `workspace`, `read-only`, and `strict` profiles are available. The default `off` profile intentionally provides no OS isolation; enabled profiles use platform-specific child boundaries when enforceable, and unsupported explicit requests fail closed.

Permissions, workspace identity, and sandbox policy remain separate decisions. See the [architecture](docs/en/architecture.md) for the current security boundaries.

## Integrations

- **Provider integrations** — The current service catalog includes OpenAI, xAI, Anthropic, Gemini, DeepSeek, Kimi, GLM, MiniMax, Volcengine Ark, Baidu Qianfan, Alibaba Model Studio, Tencent TokenHub, and generic OpenAI-compatible endpoints. Actual capability is provider- and model-specific; see the [detailed product guide](docs/en/README.md).
- **MCP** — User/project `[mcp.servers.<name>]` config (CLI & Desktop Server) and ACP session-owned MCP connections support stdio, Streamable HTTP, and legacy SSE transports with bounded tool discovery, permission gating, and single-call error resilience.
- **ACP** — A partial ACP v1 adapter is available over newline-delimited stdio, with a bounded WebSocket bridge and selected workspace-bound session, permission, filesystem, and terminal capabilities. ACP compatibility is intentionally partial; see the [architecture](docs/en/architecture.md) and [detailed product guide](docs/en/README.md).

## Project status

Neuro Code is **pre-alpha**. The current source tree includes implemented slices for the Desktop app (`desktop/`), local HTTP + WebSocket server (`neuro-code server`), headless CLI runtime, named provider profiles, local tools, SQLite sessions, permission and sandbox controls, MCP connections, and partial ACP.

Provider/model compatibility, platform sandbox coverage, and protocol surface are still evolving. Check the [architecture](docs/en/architecture.md) for current boundaries and extension mechanisms.

## Documentation

| Topic | Document |
|---|---|
| Product overview (中文) | [docs/zh-CN/README.md](docs/zh-CN/README.md) |
| Detailed user guide (EN) | [docs/en/README.md](docs/en/README.md) |
| Architecture (EN) | [docs/en/architecture.md](docs/en/architecture.md) |
| Contributing (EN) | [docs/en/CONTRIBUTING.md](docs/en/CONTRIBUTING.md) |
| Architecture decisions (EN) | [docs/en/adr/](docs/en/adr/) |
| Preview candidate (EN) | [docs/en/release-candidate.md](docs/en/release-candidate.md) |

## Contributing

See the [contributing guide](docs/en/CONTRIBUTING.md) for the development workflow, required checks, and documentation rules.

## License

Licensed under the [Apache-2.0 License](LICENSE).

Friendly Links[https://github.com/thehappysky/evil-code](https://github.com/thehappysky/evil-code)
