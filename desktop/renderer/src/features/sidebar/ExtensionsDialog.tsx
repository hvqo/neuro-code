import { useQuery } from '@tanstack/react-query';
import { useServer } from '../../app/ServerContext';
import { Dialog } from '../../design-system/primitives';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';

export function ExtensionsDialog() {
  const { client } = useServer();
  const skillsOpen = useLayoutStore((s) => s.skillsOpen);
  const setSkillsOpen = useLayoutStore((s) => s.setSkillsOpen);
  const mcpOpen = useLayoutStore((s) => s.mcpOpen);
  const setMcpOpen = useLayoutStore((s) => s.setMcpOpen);

  const extensionsQuery = useQuery({
    queryKey: queryKeys.extensions,
    queryFn: async () => {
      if (!client) return { skills: [], mcp_servers: [], lsp_servers: [] };
      return client.getExtensions();
    },
    enabled: (skillsOpen || mcpOpen) && Boolean(client),
  });

  const skills = extensionsQuery.data?.skills ?? [];
  const mcpServers = extensionsQuery.data?.mcp_servers ?? [];
  const lspServers = extensionsQuery.data?.lsp_servers ?? [];

  return (
    <>
      <Dialog
        open={skillsOpen}
        onOpenChange={setSkillsOpen}
        title="Skills"
        description="Read-only workspace and user skills discovered by Neuro Code"
        maxWidthClass="max-w-lg"
      >
        <div className="max-h-[360px] space-y-2 overflow-y-auto">
          {skills.length === 0 ? (
            <p className="py-8 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
              No skills discovered in this workspace.
            </p>
          ) : (
            skills.map((skill) => (
              <div
                key={`${skill.source}:${skill.name}`}
                className="rounded-xl p-3"
                style={{ backgroundColor: 'var(--bg-surface-subtle)' }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[13px] font-medium">{skill.name}</span>
                  <span
                    className="rounded-full px-2 py-0.5 text-[11px]"
                    style={{
                      backgroundColor: 'var(--bg-surface-soft)',
                      color: 'var(--text-secondary)',
                    }}
                  >
                    {skill.source}
                  </span>
                </div>
                <p className="mt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
                  {skill.description}
                </p>
                <p className="mt-1 font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  {skill.location}
                </p>
              </div>
            ))
          )}
        </div>
      </Dialog>

      <Dialog
        open={mcpOpen}
        onOpenChange={setMcpOpen}
        title="MCP & Language Servers"
        description="Configured external tool and semantic servers (redacted read-only status)"
        maxWidthClass="max-w-lg"
      >
        <div className="max-h-[380px] space-y-4 overflow-y-auto">
          <section>
            <h3
              className="mb-2 text-[11px] font-medium uppercase tracking-wider"
              style={{ color: 'var(--text-muted)' }}
            >
              MCP Servers
            </h3>
            {mcpServers.length === 0 ? (
              <p className="py-3 text-xs" style={{ color: 'var(--text-muted)' }}>
                No MCP servers configured.
              </p>
            ) : (
              <div className="space-y-1.5">
                {mcpServers.map((server) => (
                  <div
                    key={server.name}
                    className="flex items-center justify-between rounded-xl px-3 py-2.5"
                    style={{ backgroundColor: 'var(--bg-surface-subtle)' }}
                  >
                    <div>
                      <div className="text-[13px] font-medium">{server.name}</div>
                      <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                        transport: {server.transport}
                      </div>
                    </div>
                    <span
                      className="rounded-full px-2.5 py-0.5 text-[11px]"
                      style={{
                        backgroundColor: 'var(--bg-surface-soft)',
                        color: 'var(--text-secondary)',
                      }}
                    >
                      {server.status}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section>
            <h3
              className="mb-2 text-[11px] font-medium uppercase tracking-wider"
              style={{ color: 'var(--text-muted)' }}
            >
              LSP Servers
            </h3>
            {lspServers.length === 0 ? (
              <p className="py-3 text-xs" style={{ color: 'var(--text-muted)' }}>
                No language servers configured.
              </p>
            ) : (
              <div className="space-y-1.5">
                {lspServers.map((lsp) => (
                  <div
                    key={lsp.name}
                    className="flex items-center justify-between rounded-xl px-3 py-2.5"
                    style={{ backgroundColor: 'var(--bg-surface-subtle)' }}
                  >
                    <div>
                      <div className="text-[13px] font-medium">{lsp.name}</div>
                      <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
                        {lsp.languages.join(', ')}
                      </div>
                    </div>
                    <span
                      className="rounded-full px-2.5 py-0.5 text-[11px]"
                      style={{
                        backgroundColor: 'var(--bg-surface-soft)',
                        color: 'var(--text-secondary)',
                      }}
                    >
                      {lsp.status}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </Dialog>
    </>
  );
}
