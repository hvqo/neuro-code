import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowRight,
  ChevronDown,
  ChevronRight,
  Folder,
  FolderPlus,
  GitFork,
  MoreHorizontal,
  PanelLeft,
  Pencil,
  Plug,
  Plus,
  Search,
  Settings,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { useState } from 'react';
import { useServer } from '../../app/ServerContext';
import { NeuroLogo } from '../../design-system/NeuroLogo';
import {
  Button,
  Dialog,
  DropdownContent,
  DropdownItem,
  DropdownRoot,
  DropdownTrigger,
  Tooltip,
} from '../../design-system/primitives';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { useStreamStore } from '../../stores/streamStore';
import type { ProjectSummarySchema, SessionSummarySchema } from '../../transport/generated';
import { formatRelativeTime } from './relativeTime';

export function Sidebar() {
  const { client, connection } = useServer();
  const queryClient = useQueryClient();

  const sidebarOpen = useLayoutStore((s) => s.sidebarOpen);
  const toggleSidebar = useLayoutStore((s) => s.toggleSidebar);
  const activeSessionId = useLayoutStore((s) => s.activeSessionId);
  const selectSession = useLayoutStore((s) => s.selectSession);
  const historyIndex = useLayoutStore((s) => s.historyIndex);
  const historyLength = useLayoutStore((s) => s.history.length);
  const goBack = useLayoutStore((s) => s.goBack);
  const goForward = useLayoutStore((s) => s.goForward);
  const collapsedProjects = useLayoutStore((s) => s.collapsedProjects);
  const toggleProjectCollapsed = useLayoutStore((s) => s.toggleProjectCollapsed);
  const setSearchOpen = useLayoutStore((s) => s.setSearchOpen);
  const setSettingsOpen = useLayoutStore((s) => s.setSettingsOpen);
  const setSkillsOpen = useLayoutStore((s) => s.setSkillsOpen);
  const setMcpOpen = useLayoutStore((s) => s.setMcpOpen);

  const streamingSessions = useStreamStore((s) => s.sessions);

  const [newProjectOpen, setNewProjectOpen] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [renameProjectTarget, setRenameProjectTarget] = useState<
    { id: string; name: string } | null
  >(null);

  const projectsQuery = useQuery({
    queryKey: queryKeys.projects,
    queryFn: async () => {
      if (!client) return { projects: [] };
      return client.listProjects();
    },
    enabled: Boolean(client),
  });

  const sessionsQuery = useQuery({
    queryKey: queryKeys.sessions(),
    queryFn: async () => {
      if (!client) return { sessions: [], total: 0 };
      return client.listSessions({ limit: 100 });
    },
    enabled: Boolean(client),
  });

  const createSessionMutation = useMutation({
    mutationFn: async (projectId?: string) => {
      if (!client) throw new Error('Server unavailable');
      return client.createSession(projectId ? { project_id: projectId } : {});
    },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      selectSession(created.session.id);
    },
  });

  const createProjectMutation = useMutation({
    mutationFn: async (name: string) => {
      if (!client) throw new Error('Server unavailable');
      return client.createProject({ name });
    },
    onSuccess: () => {
      setNewProjectName('');
      setNewProjectOpen(false);
      void queryClient.invalidateQueries({ queryKey: queryKeys.projects });
    },
  });

  const renameProjectMutation = useMutation({
    mutationFn: async (target: { id: string; name: string }) => {
      if (!client) throw new Error('Server unavailable');
      return client.updateProject(target.id, { name: target.name });
    },
    onSuccess: () => {
      setRenameProjectTarget(null);
      void queryClient.invalidateQueries({ queryKey: queryKeys.projects });
    },
  });

  const moveSessionMutation = useMutation({
    mutationFn: async (vars: { sessionId: string; projectId: string | null }) => {
      if (!client) throw new Error('Server unavailable');
      return client.updateSession(
        vars.sessionId,
        vars.projectId ? { project_id: vars.projectId } : { clear_project: true },
      );
    },
    onSuccess: (_data, vars) => {
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      void queryClient.invalidateQueries({ queryKey: queryKeys.sessionDetail(vars.sessionId) });
    },
  });

  const deleteProjectMutation = useMutation({
    mutationFn: async (projectId: string) => {
      if (!client) throw new Error('Server unavailable');
      return client.deleteProject(projectId);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.projects });
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
    },
  });

  const forkSessionMutation = useMutation({
    mutationFn: async (sessionId: string) => {
      if (!client) throw new Error('Server unavailable');
      return client.forkSession(sessionId);
    },
    onSuccess: (forked) => {
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      selectSession(forked.session.id);
    },
  });

  const deleteSessionMutation = useMutation({
    mutationFn: async (sessionId: string) => {
      if (!client) throw new Error('Server unavailable');
      return client.deleteSession(sessionId);
    },
    onSuccess: (_data, deletedId) => {
      if (activeSessionId === deletedId) {
        selectSession(null);
      }
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
    },
  });

  if (!sidebarOpen) {
    return null;
  }

  const projects = projectsQuery.data?.projects ?? [];
  const sessions = sessionsQuery.data?.sessions ?? [];
  const sessionsByProject = new Map<string, SessionSummarySchema[]>();
  const ungroupedSessions: SessionSummarySchema[] = [];

  for (const session of sessions) {
    if (session.project_id) {
      const bucket = sessionsByProject.get(session.project_id) ?? [];
      bucket.push(session);
      sessionsByProject.set(session.project_id, bucket);
    } else {
      ungroupedSessions.push(session);
    }
  }

  const isMac = connection?.platform === 'darwin';

  const renderSessionRow = (session: SessionSummarySchema, indented = false) => {
    const selected = activeSessionId === session.id;
    const isRunning = Boolean(streamingSessions[session.id]?.isStreaming);
    return (
      <div
        key={session.id}
        className={`group flex items-center justify-between gap-1 rounded-lg py-1.5 pr-1.5 transition-colors ${
          indented ? 'pl-6' : 'pl-2.5'
        } ${selected ? 'bg-[var(--bg-active)]' : 'hover:bg-[var(--bg-hover)]'}`}
      >
        <button
          type="button"
          onClick={() => selectSession(session.id)}
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left"
        >
          {isRunning ? (
            <span
              aria-label="Running"
              className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full"
              style={{ backgroundColor: 'var(--text-primary)' }}
            />
          ) : null}
          <span
            className="truncate text-[13px]"
            style={{
              color: selected ? 'var(--text-primary)' : 'var(--text-secondary)',
              fontWeight: selected ? 500 : 400,
            }}
          >
            {session.snippet?.trim() || 'New conversation'}
          </span>
        </button>

        <div className="flex shrink-0 items-center gap-1">
          <span
            className="tabular-nums text-[11px] group-hover:hidden"
            style={{ color: 'var(--text-muted)' }}
          >
            {formatRelativeTime(session.updated_at)}
          </span>
          <div className="hidden group-hover:flex">
            <DropdownRoot>
              <DropdownTrigger asChild>
                <button
                  type="button"
                  aria-label="Session actions"
                  className="inline-flex h-5 w-5 cursor-pointer items-center justify-center rounded hover:bg-[var(--bg-active)]"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  <MoreHorizontal className="h-3.5 w-3.5" />
                </button>
              </DropdownTrigger>
              <DropdownContent align="end">
                <DropdownItem onSelect={() => forkSessionMutation.mutate(session.id)}>
                  <span className="flex items-center gap-2">
                    <GitFork className="h-3.5 w-3.5" /> Fork
                  </span>
                </DropdownItem>
                {session.project_id ? (
                  <DropdownItem
                    onSelect={() =>
                      moveSessionMutation.mutate({ sessionId: session.id, projectId: null })
                    }
                  >
                    <span className="flex items-center gap-2">
                      <Folder className="h-3.5 w-3.5" /> Remove from project
                    </span>
                  </DropdownItem>
                ) : projects.length > 0 ? (
                  projects.slice(0, 5).map((project) => (
                    <DropdownItem
                      key={project.id}
                      onSelect={() =>
                        moveSessionMutation.mutate({
                          sessionId: session.id,
                          projectId: project.id,
                        })
                      }
                    >
                      <span className="flex items-center gap-2">
                        <Folder className="h-3.5 w-3.5" /> Move to {project.name}
                      </span>
                    </DropdownItem>
                  ))
                ) : null}
                <DropdownItem
                  disabled={isRunning}
                  onSelect={() => deleteSessionMutation.mutate(session.id)}
                >
                  <span className="flex items-center gap-2">
                    <Trash2 className="h-3.5 w-3.5" /> Delete
                  </span>
                </DropdownItem>
              </DropdownContent>
            </DropdownRoot>
          </div>
        </div>
      </div>
    );
  };

  const renderProjectGroup = (project: ProjectSummarySchema) => {
    const collapsed = Boolean(collapsedProjects[project.id]);
    const children = sessionsByProject.get(project.id) ?? [];
    return (
      <div key={project.id} className="space-y-0.5">
        <div className="group flex items-center justify-between rounded-lg px-2 py-1.5 hover:bg-[var(--bg-hover)]">
          <button
            type="button"
            onClick={() => toggleProjectCollapsed(project.id)}
            className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 text-left"
          >
            {collapsed ? (
              <ChevronRight className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            ) : (
              <ChevronDown className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            )}
            <Folder className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-secondary)' }} />
            <span className="truncate text-[13px] font-medium">{project.name}</span>
          </button>

          <div className="hidden items-center gap-0.5 group-hover:flex">
            <button
              type="button"
              aria-label={`New conversation in ${project.name}`}
              onClick={() => createSessionMutation.mutate(project.id)}
              className="inline-flex h-5 w-5 cursor-pointer items-center justify-center rounded hover:bg-[var(--bg-active)]"
              style={{ color: 'var(--text-secondary)' }}
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
            <DropdownRoot>
              <DropdownTrigger asChild>
                <button
                  type="button"
                  aria-label="Project actions"
                  className="inline-flex h-5 w-5 cursor-pointer items-center justify-center rounded hover:bg-[var(--bg-active)]"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  <MoreHorizontal className="h-3.5 w-3.5" />
                </button>
              </DropdownTrigger>
              <DropdownContent align="end">
                <DropdownItem
                  onSelect={() =>
                    setRenameProjectTarget({ id: project.id, name: project.name })
                  }
                >
                  <span className="flex items-center gap-2">
                    <Pencil className="h-3.5 w-3.5" /> Rename
                  </span>
                </DropdownItem>
                <DropdownItem onSelect={() => deleteProjectMutation.mutate(project.id)}>
                  <span className="flex items-center gap-2">
                    <Trash2 className="h-3.5 w-3.5" /> Delete
                  </span>
                </DropdownItem>
              </DropdownContent>
            </DropdownRoot>
          </div>
        </div>

        {!collapsed ? (
          <div className="space-y-0.5">
            {children.length === 0 ? (
              <div className="pl-7 py-1 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                No conversations yet
              </div>
            ) : (
              children.map((session) => renderSessionRow(session, true))
            )}
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <aside
      aria-label="Sidebar"
      className="flex h-full w-[264px] shrink-0 flex-col select-none"
      style={{ backgroundColor: 'var(--bg-chrome)' }}
    >
      {/* Top-left minimalist navigation cluster */}
      <div
        className={`drag-region flex h-12 shrink-0 items-center justify-between px-3 ${
          isMac ? 'pl-[76px]' : ''
        }`}
      >
        <div className="no-drag flex items-center gap-1">
          <button
            type="button"
            onClick={() => selectSession(null)}
            aria-label="Neuro Code Home"
            className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-primary)' }}
          >
            <NeuroLogo className="h-[18px] w-[18px]" />
          </button>

          <Tooltip content="Collapse sidebar">
            <Button
              variant="icon"
              size="sm"
              aria-label="Collapse sidebar"
              onClick={toggleSidebar}
            >
              <PanelLeft className="h-4 w-4" />
            </Button>
          </Tooltip>

          <Tooltip content="Back">
            <Button
              variant="icon"
              size="sm"
              aria-label="Back"
              disabled={historyIndex <= 0}
              onClick={goBack}
            >
              <ArrowLeft className="h-3.5 w-3.5" />
            </Button>
          </Tooltip>

          <Tooltip content="Forward">
            <Button
              variant="icon"
              size="sm"
              aria-label="Forward"
              disabled={historyIndex >= historyLength - 1}
              onClick={goForward}
            >
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </Tooltip>
        </div>

        <div className="no-drag">
          <Tooltip content="Search (Ctrl/Cmd+K)">
            <Button
              variant="icon"
              size="sm"
              aria-label="Search conversations"
              onClick={() => setSearchOpen(true)}
            >
              <Search className="h-4 w-4" />
            </Button>
          </Tooltip>
        </div>
      </div>

      {/* Borderless top actions */}
      <div className="space-y-0.5 px-2.5 pb-2">
        <button
          type="button"
          onClick={() => createSessionMutation.mutate(undefined)}
          className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors hover:bg-[var(--bg-hover)]"
          style={{ color: 'var(--text-primary)' }}
        >
          <Plus className="h-4 w-4" />
          New Conversation
        </button>

        <button
          type="button"
          onClick={() => setSkillsOpen(true)}
          className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors hover:bg-[var(--bg-hover)]"
          style={{ color: 'var(--text-secondary)' }}
        >
          <Sparkles className="h-4 w-4" />
          Skills
        </button>

        <button
          type="button"
          onClick={() => setMcpOpen(true)}
          className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors hover:bg-[var(--bg-hover)]"
          style={{ color: 'var(--text-secondary)' }}
        >
          <Plug className="h-4 w-4" />
          MCP
        </button>
      </div>

      {/* Collapsible Projects & Sessions tree */}
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 py-2">
        <div className="mb-1.5 flex items-center justify-between px-2">
          <span
            className="text-[11px] font-medium uppercase tracking-wider"
            style={{ color: 'var(--text-muted)' }}
          >
            Projects
          </span>
          <Tooltip content="New project">
            <button
              type="button"
              aria-label="New project"
              onClick={() => setNewProjectOpen(true)}
              className="inline-flex h-5 w-5 cursor-pointer items-center justify-center rounded hover:bg-[var(--bg-hover)]"
              style={{ color: 'var(--text-muted)' }}
            >
              <FolderPlus className="h-3.5 w-3.5" />
            </button>
          </Tooltip>
        </div>

        <div className="space-y-1">
          {projects.map((project) => renderProjectGroup(project))}
        </div>

        {ungroupedSessions.length > 0 ? (
          <div className="mt-4 space-y-0.5">
            <div
              className="mb-1 px-2 text-[11px] font-medium uppercase tracking-wider"
              style={{ color: 'var(--text-muted)' }}
            >
              Threads
            </div>
            {ungroupedSessions.map((session) => renderSessionRow(session, false))}
          </div>
        ) : null}
      </div>

      {/* Pinned bottom Settings entry */}
      <div className="shrink-0 p-2.5">
        <button
          type="button"
          onClick={() => setSettingsOpen(true)}
          className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] transition-colors hover:bg-[var(--bg-hover)]"
          style={{ color: 'var(--text-secondary)' }}
        >
          <Settings className="h-4 w-4" />
          Settings
        </button>
      </div>

      {/* Create Project modal */}
      <Dialog
        open={newProjectOpen}
        onOpenChange={setNewProjectOpen}
        title="New Project"
        description="Group related conversations and project memory"
        maxWidthClass="max-w-sm"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (newProjectName.trim()) {
              createProjectMutation.mutate(newProjectName.trim());
            }
          }}
          className="space-y-4"
        >
          <input
            autoFocus
            value={newProjectName}
            onChange={(e) => setNewProjectName(e.target.value)}
            placeholder="Project name"
            className="w-full rounded-xl px-3 py-2 text-sm outline-none"
            style={{ backgroundColor: 'var(--bg-surface-soft)' }}
          />
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setNewProjectOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              type="submit"
              disabled={!newProjectName.trim() || createProjectMutation.isPending}
            >
              Create
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Rename Project modal */}
      <Dialog
        open={renameProjectTarget !== null}
        onOpenChange={(open) => {
          if (!open) setRenameProjectTarget(null);
        }}
        title="Rename Project"
        maxWidthClass="max-w-sm"
      >
        {renameProjectTarget ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (renameProjectTarget.name.trim()) {
                renameProjectMutation.mutate({
                  id: renameProjectTarget.id,
                  name: renameProjectTarget.name.trim(),
                });
              }
            }}
            className="space-y-4"
          >
            <input
              autoFocus
              value={renameProjectTarget.name}
              onChange={(e) =>
                setRenameProjectTarget({ ...renameProjectTarget, name: e.target.value })
              }
              className="w-full rounded-xl px-3 py-2 text-sm outline-none"
              style={{ backgroundColor: 'var(--bg-surface-soft)' }}
            />
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setRenameProjectTarget(null)}>
                Cancel
              </Button>
              <Button
                variant="primary"
                type="submit"
                disabled={!renameProjectTarget.name.trim() || renameProjectMutation.isPending}
              >
                Save
              </Button>
            </div>
          </form>
        ) : null}
      </Dialog>
    </aside>
  );
}
