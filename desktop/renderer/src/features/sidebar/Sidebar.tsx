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
import { useT } from '../../i18n';
import { useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { useStreamStore } from '../../stores/streamStore';
import { notifyError, notifySuccess } from '../../stores/toastStore';
import type { ProjectSummarySchema, SessionSummarySchema } from '../../transport/generated';
import { formatRelativeTime } from './relativeTime';

export function Sidebar() {
  const { client, connection } = useServer();
  const queryClient = useQueryClient();
  const t = useT();

  const sidebarOpen = useLayoutStore((s) => s.sidebarOpen);
  const sidebarWidth = useLayoutStore((s) => s.sidebarWidth);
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
  const openSettings = useLayoutStore((s) => s.openSettings);
  const setSkillsOpen = useLayoutStore((s) => s.setSkillsOpen);
  const setMcpOpen = useLayoutStore((s) => s.setMcpOpen);

  const streamingSessions = useStreamStore((s) => s.sessions);

  const [newProjectOpen, setNewProjectOpen] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [renameTarget, setRenameTarget] = useState<
    { kind: 'project' | 'session'; id: string; value: string } | null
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
      if (!client) throw new Error('Backend server is not connected');
      return client.createSession(projectId ? { project_id: projectId } : {});
    },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      selectSession(created.session.id);
    },
    onError: (error) => notifyError('Failed to create conversation', error),
  });

  const createProjectMutation = useMutation({
    mutationFn: async (name: string) => {
      if (!client) throw new Error('Backend server is not connected');
      return client.createProject({ name });
    },
    onSuccess: (created) => {
      setNewProjectName('');
      setNewProjectOpen(false);
      void queryClient.invalidateQueries({ queryKey: queryKeys.projects });
      notifySuccess(`Project "${created.name}" created`);
    },
    onError: (error) => notifyError('Failed to create project', error),
  });

  const renameMutation = useMutation({
    mutationFn: async (target: { kind: 'project' | 'session'; id: string; value: string }) => {
      if (!client) throw new Error('Backend server is not connected');
      if (target.kind === 'project') {
        return client.updateProject(target.id, { name: target.value });
      }
      return client.updateSession(target.id, { title: target.value });
    },
    onSuccess: (_data, vars) => {
      setRenameTarget(null);
      if (vars.kind === 'project') {
        void queryClient.invalidateQueries({ queryKey: queryKeys.projects });
      } else {
        void queryClient.invalidateQueries({ queryKey: ['sessions'] });
        void queryClient.invalidateQueries({ queryKey: queryKeys.sessionDetail(vars.id) });
      }
    },
    onError: (error) => notifyError('Failed to rename', error),
  });

  const moveSessionMutation = useMutation({
    mutationFn: async (vars: { sessionId: string; projectId: string | null }) => {
      if (!client) throw new Error('Backend server is not connected');
      return client.updateSession(
        vars.sessionId,
        vars.projectId ? { project_id: vars.projectId } : { clear_project: true },
      );
    },
    onSuccess: (_data, vars) => {
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      void queryClient.invalidateQueries({ queryKey: queryKeys.sessionDetail(vars.sessionId) });
    },
    onError: (error) => notifyError('Failed to update conversation project', error),
  });

  const deleteProjectMutation = useMutation({
    mutationFn: async (projectId: string) => {
      if (!client) throw new Error('Backend server is not connected');
      return client.deleteProject(projectId);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.projects });
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
    },
    onError: (error) => notifyError('Failed to delete project', error),
  });

  const forkSessionMutation = useMutation({
    mutationFn: async (sessionId: string) => {
      if (!client) throw new Error('Backend server is not connected');
      return client.forkSession(sessionId);
    },
    onSuccess: (forked) => {
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
      selectSession(forked.session.id);
      notifySuccess('Conversation forked');
    },
    onError: (error) => notifyError('Failed to fork conversation', error),
  });

  const deleteSessionMutation = useMutation({
    mutationFn: async (sessionId: string) => {
      if (!client) throw new Error('Backend server is not connected');
      return client.deleteSession(sessionId);
    },
    onSuccess: (_data, deletedId) => {
      if (activeSessionId === deletedId) {
        selectSession(null);
      }
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
    },
    onError: (error) => notifyError('Failed to delete conversation', error),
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

  const labelForSession = (session: SessionSummarySchema): string =>
    session.title?.trim() || session.snippet?.trim() || t('nav.untitledConversation');

  const renderSessionRow = (session: SessionSummarySchema, indented = false) => {
    const selected = activeSessionId === session.id;
    const isRunning = Boolean(streamingSessions[session.id]?.isStreaming);
    const label = labelForSession(session);
    return (
      <div
        key={session.id}
        className={`group flex items-center justify-between gap-1 rounded-[9px] py-1.5 pr-1.5 transition-[background-color,box-shadow] duration-150 ${
          indented ? 'pl-6' : 'pl-2.5'
        } ${
          selected
            ? 'bg-[var(--bg-active-nav)]'
            : 'hover:bg-[var(--bg-hover)]'
        }`}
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
            className="truncate"
            style={{
              fontSize: 'var(--font-sidebar)',
              color: selected ? 'var(--text-primary)' : 'var(--text-secondary)',
              fontWeight: selected ? 500 : 400,
            }}
          >
            {label}
          </span>
        </button>

        <div className="flex shrink-0 items-center gap-1">
          <span
            className="tabular-nums text-[12px] group-hover:hidden"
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
                  className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded hover:bg-[var(--bg-active)]"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  <MoreHorizontal className="h-3.5 w-3.5" />
                </button>
              </DropdownTrigger>
              <DropdownContent align="end">
                <DropdownItem
                  onSelect={() =>
                    setRenameTarget({
                      kind: 'session',
                      id: session.id,
                      value: session.title?.trim() || '',
                    })
                  }
                >
                  <span className="flex items-center gap-2">
                    <Pencil className="h-3.5 w-3.5" /> {t('action.rename')}
                  </span>
                </DropdownItem>
                <DropdownItem onSelect={() => forkSessionMutation.mutate(session.id)}>
                  <span className="flex items-center gap-2">
                    <GitFork className="h-3.5 w-3.5" /> {t('action.fork')}
                  </span>
                </DropdownItem>
                {session.project_id ? (
                  <DropdownItem
                    onSelect={() =>
                      moveSessionMutation.mutate({ sessionId: session.id, projectId: null })
                    }
                  >
                    <span className="flex items-center gap-2">
                      <Folder className="h-3.5 w-3.5" /> {t('action.removeFromProject')}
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
                        <Folder className="h-3.5 w-3.5" /> {t('action.moveTo')} {project.name}
                      </span>
                    </DropdownItem>
                  ))
                ) : null}
                <DropdownItem
                  disabled={isRunning}
                  onSelect={() => deleteSessionMutation.mutate(session.id)}
                >
                  <span className="flex items-center gap-2">
                    <Trash2 className="h-3.5 w-3.5" /> {t('action.delete')}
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
            <span className="truncate font-medium" style={{ fontSize: 'var(--font-sidebar)' }}>
              {project.name}
            </span>
          </button>

          <div className="hidden items-center gap-0.5 group-hover:flex">
            <button
              type="button"
              aria-label={`New conversation in ${project.name}`}
              onClick={() => createSessionMutation.mutate(project.id)}
              className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded hover:bg-[var(--bg-active)]"
              style={{ color: 'var(--text-secondary)' }}
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
            <DropdownRoot>
              <DropdownTrigger asChild>
                <button
                  type="button"
                  aria-label="Project actions"
                  className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded hover:bg-[var(--bg-active)]"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  <MoreHorizontal className="h-3.5 w-3.5" />
                </button>
              </DropdownTrigger>
              <DropdownContent align="end">
                <DropdownItem
                  onSelect={() =>
                    setRenameTarget({ kind: 'project', id: project.id, value: project.name })
                  }
                >
                  <span className="flex items-center gap-2">
                    <Pencil className="h-3.5 w-3.5" /> {t('action.rename')}
                  </span>
                </DropdownItem>
                <DropdownItem onSelect={() => deleteProjectMutation.mutate(project.id)}>
                  <span className="flex items-center gap-2">
                    <Trash2 className="h-3.5 w-3.5" /> {t('action.delete')}
                  </span>
                </DropdownItem>
              </DropdownContent>
            </DropdownRoot>
          </div>
        </div>

        {!collapsed ? (
          <div className="space-y-0.5">
            {children.length === 0 ? (
              <div className="py-1 pl-7 text-[12px]" style={{ color: 'var(--text-muted)' }}>
                {t('nav.noConversationsYet')}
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
      className="neuro-acrylic-panel flex h-full shrink-0 flex-col overflow-hidden select-none"
      style={{ width: `${sidebarWidth}px` }}
    >
      {/* Top-left minimalist navigation cluster aligned to h-11 across all 3 columns */}
      <div
        className={`neuro-acrylic-panel-header drag-region flex h-11 shrink-0 items-center justify-between px-3 ${
          isMac ? 'pl-[76px]' : ''
        }`}
      >
        <div className="no-drag flex min-w-0 items-center gap-1">
          <button
            type="button"
            onClick={() => selectSession(null)}
            aria-label="Neuro Code Home"
            className="inline-flex cursor-pointer items-center rounded-lg px-1.5 py-1 transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-primary)' }}
          >
            <NeuroLogo size="sm" />
          </button>

          <Tooltip content={t('nav.collapseSidebar')}>
            <Button
              variant="icon"
              size="sm"
              aria-label={t('nav.collapseSidebar')}
              onClick={toggleSidebar}
            >
              <PanelLeft className="h-4 w-4" />
            </Button>
          </Tooltip>

          <Tooltip content={t('nav.back')}>
            <Button
              variant="icon"
              size="sm"
              aria-label={t('nav.back')}
              disabled={historyIndex <= 0}
              onClick={goBack}
            >
              <ArrowLeft className="h-3.5 w-3.5" />
            </Button>
          </Tooltip>

          <Tooltip content={t('nav.forward')}>
            <Button
              variant="icon"
              size="sm"
              aria-label={t('nav.forward')}
              disabled={historyIndex >= historyLength - 1}
              onClick={goForward}
            >
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </Tooltip>
        </div>

        <div className="no-drag shrink-0">
          <Tooltip content={`${t('nav.search')} (${isMac ? '⌘K' : 'Ctrl+K'})`}>
            <Button
              variant="icon"
              size="sm"
              aria-label={t('nav.search')}
              onClick={() => setSearchOpen(true)}
            >
              <Search className="h-4 w-4" />
            </Button>
          </Tooltip>
        </div>
      </div>

      {/* Borderless top actions */}
      <div className="space-y-1 px-2.5 pb-2 pt-2.5">
        <button
          type="button"
          onClick={() => createSessionMutation.mutate(undefined)}
          className="flex w-full cursor-pointer items-center gap-2.5 rounded-[10px] px-2.5 py-2 font-medium transition-[background-color,box-shadow] duration-150 hover:bg-[var(--bg-canvas)]"
          style={{
            fontSize: 'var(--font-sidebar)',
            color: 'var(--text-primary)',
            backgroundColor: 'var(--bg-surface-soft)',
            boxShadow: '0 0 0 0.5px var(--border-hairline)',
          }}
        >
          <Plus className="h-4 w-4" />
          {t('nav.newConversation')}
        </button>

        <button
          type="button"
          onClick={() => setSkillsOpen(true)}
          className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 transition-colors hover:bg-[var(--bg-hover)]"
          style={{ fontSize: 'var(--font-sidebar)', color: 'var(--text-secondary)' }}
        >
          <Sparkles className="h-4 w-4" />
          {t('nav.skills')}
        </button>

        <button
          type="button"
          onClick={() => setMcpOpen(true)}
          className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 transition-colors hover:bg-[var(--bg-hover)]"
          style={{ fontSize: 'var(--font-sidebar)', color: 'var(--text-secondary)' }}
        >
          <Plug className="h-4 w-4" />
          {t('nav.mcp')}
        </button>
      </div>

      {/* Collapsible Projects & Sessions tree */}
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 py-2">
        <div className="mb-1.5 flex items-center justify-between px-2">
          <span
            className="text-[11.5px] font-medium uppercase tracking-wider"
            style={{ color: 'var(--text-muted)' }}
          >
            {t('nav.projects')}
          </span>
          <Tooltip content={t('nav.newProject')}>
            <button
              type="button"
              aria-label={t('nav.newProject')}
              onClick={() => setNewProjectOpen(true)}
              className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded hover:bg-[var(--bg-hover)]"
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
              className="mb-1 px-2 text-[11.5px] font-medium uppercase tracking-wider"
              style={{ color: 'var(--text-muted)' }}
            >
              {t('nav.threads')}
            </div>
            {ungroupedSessions.map((session) => renderSessionRow(session, false))}
          </div>
        ) : null}
      </div>

      {/* Pinned bottom Settings entry -> switches to full-window SettingsView */}
      <div className="shrink-0 p-2.5">
        <button
          type="button"
          onClick={() => openSettings('general')}
          className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 transition-colors hover:bg-[var(--bg-hover)]"
          style={{ fontSize: 'var(--font-sidebar)', color: 'var(--text-secondary)' }}
        >
          <Settings className="h-4 w-4" />
          {t('nav.settings')}
        </button>
      </div>

      {/* Create Project modal */}
      <Dialog
        open={newProjectOpen}
        onOpenChange={setNewProjectOpen}
        title={t('nav.newProject')}
        description={t('nav.newProjectDesc')}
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
            placeholder={t('nav.projectNamePlaceholder')}
            className="w-full rounded-xl px-3 py-2 text-[14px] outline-none"
            style={{ backgroundColor: 'var(--bg-surface-soft)' }}
          />
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setNewProjectOpen(false)}>
              {t('action.cancel')}
            </Button>
            <Button
              variant="primary"
              type="submit"
              disabled={!newProjectName.trim() || createProjectMutation.isPending}
            >
              {t('action.create')}
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Rename Project / Conversation modal */}
      <Dialog
        open={renameTarget !== null}
        onOpenChange={(open) => {
          if (!open) setRenameTarget(null);
        }}
        title={
          renameTarget?.kind === 'project'
            ? t('nav.renameProject')
            : t('nav.renameConversation')
        }
        maxWidthClass="max-w-sm"
      >
        {renameTarget ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (renameTarget.value.trim()) {
                renameMutation.mutate({ ...renameTarget, value: renameTarget.value.trim() });
              }
            }}
            className="space-y-4"
          >
            <input
              autoFocus
              value={renameTarget.value}
              onChange={(e) => setRenameTarget({ ...renameTarget, value: e.target.value })}
              className="w-full rounded-xl px-3 py-2 text-[14px] outline-none"
              style={{ backgroundColor: 'var(--bg-surface-soft)' }}
            />
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setRenameTarget(null)}>
                {t('action.cancel')}
              </Button>
              <Button
                variant="primary"
                type="submit"
                disabled={!renameTarget.value.trim() || renameMutation.isPending}
              >
                {t('action.save')}
              </Button>
            </div>
          </form>
        ) : null}
      </Dialog>
    </aside>
  );
}
