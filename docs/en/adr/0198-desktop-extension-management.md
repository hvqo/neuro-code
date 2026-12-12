# 0198. Desktop extension and project memory management

Status: Accepted

## Context

The authenticated desktop API exposed discovery only. An effective MCP profile can
combine several TOML sources, and several session projects can share one working directory.

## Decision

- Extend v1 discovery with MCP transport summaries and scoped skill identities.
  The new MCP endpoints edit only user config.toml. Profiles contributed by another
  configuration layer are read-only. Use tomlkit to preserve formatting and unrelated
  settings, validate with the runtime parser and atomically replace the file. Reload
  applies to subsequent bindings and leaves running conversations intact.
- Return environment and header names only. Omitted keys and empty replacements
  preserve existing values. A null map value removes a key. Hide sensitive argument
  lists and query-bearing URLs. Switching between stdio and remote transports drops
  incompatible fields.
- Address skills by scope and slug. Resolve existing files through bounded discovery,
  reject link components and remove only the selected SKILL.md and empty parent.
- Scope memory requests to session projects in the server workspace. List the project
  choices and pin mutations to a project_id when multiple projects share a root.
  The first manual entry can create a project for an unassigned workspace. Use the
  existing store and extraction lock. Clearing entries retains extraction cursors.

## Consequences

No second settings database or memory index is needed. Configuration secrets remain
in the user's local TOML file. The renderer must request a replacement value if a
hidden field needs to change.
