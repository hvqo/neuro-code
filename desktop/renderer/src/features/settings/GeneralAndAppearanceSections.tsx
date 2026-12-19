import { useMutation, useQueryClient } from '@tanstack/react-query';
import { FolderOpen } from 'lucide-react';
import { useSwitchWorkspace } from '../../app/native';
import { useServer } from '../../app/ServerContext';
import { Button } from '../../design-system/primitives';
import { useT } from '../../i18n';
import {
  useLayoutStore,
  type DesktopFontScale,
  type DesktopLanguage,
  type DesktopThemeMode,
} from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import { notifyError } from '../../stores/toastStore';
import type {
  SettingsResponse,
  UpdateSettingsRequest,
  WorkspaceMetadataResponse,
} from '../../transport/generated';
import {
  MonochromeSelect,
  MonochromeSwitch,
  SegmentedControl,
  SettingsGroup,
  SettingsPageHeader,
  SettingsRow,
} from './SettingsControls';

export function GeneralSection({
  settings,
  workspace,
  onUpdateSettings,
  isSaving,
}: {
  settings: SettingsResponse | null;
  workspace: WorkspaceMetadataResponse | null;
  onUpdateSettings: (patch: UpdateSettingsRequest) => void;
  isSaving: boolean;
}) {
  const editor = useLayoutStore((s) => s.defaultEditor);
  const notifications = useLayoutStore((s) => s.notifications);
  const language = useLayoutStore((s) => s.language);
  const setLanguage = useLayoutStore((s) => s.setLanguage);
  const t = useT();

  const rawMode = settings?.interaction_mode ?? workspace?.interaction_mode ?? 'normal';
  const currentMode: 'normal' | 'accept-edits' | 'auto' =
    rawMode === 'accept-edits' || rawMode === 'auto' ? rawMode : 'normal';
  const currentSandbox = settings?.sandbox_profile ?? 'off';
  const terminalEnabled = settings?.interactive_terminal_enabled ?? true;
  const shellPath = settings?.shell || 'default';
  const workspacePath = workspace?.workspace || '.';

  const handleChangeWorkspace = useSwitchWorkspace();

  return (
    <div>
      <SettingsPageHeader
        title={t('settings.general.title')}
        subtitle={t('settings.general.subtitle')}
      />

      <SettingsGroup>
        <SettingsRow
          label={t('native.editor')}
          control={
            <MonochromeSelect
              ariaLabel={t('native.editor')}
              value={editor}
              options={[
                { value: 'vscode', label: 'VS Code' },
                { value: 'cursor', label: 'Cursor' },
                { value: 'pycharm', label: 'PyCharm' },
                { value: 'system', label: t('native.system') },
              ]}
              onChange={useLayoutStore.getState().setDefaultEditor}
            />
          }
        />
        <SettingsRow
          label={t('native.notifications')}
          description={t('native.notificationHint')}
          control={
            <MonochromeSwitch
              ariaLabel={t('native.notifications')}
              checked={notifications}
              onChange={useLayoutStore.getState().setNotifications}
            />
          }
        />
        <SettingsRow
          label={t('settings.general.permissionMode')}
          description={t(`mode.${currentMode}Desc`)}
          control={
            <MonochromeSelect
              ariaLabel={t('settings.general.permissionMode')}
              value={currentMode}
              disabled={isSaving}
              options={[
                { value: 'normal', label: t('mode.normal') },
                { value: 'accept-edits', label: t('mode.accept-edits') },
                { value: 'auto', label: t('mode.auto') },
              ]}
              onChange={(mode) => onUpdateSettings({ interaction_mode: mode })}
            />
          }
        />

        <SettingsRow
          label={t('settings.general.sandboxProfile')}
          description={t(`sandbox.${currentSandbox}Desc`)}
          control={
            <MonochromeSelect
              ariaLabel={t('settings.general.sandboxProfile')}
              value={currentSandbox}
              disabled={isSaving}
              options={[
                { value: 'off', label: t('sandbox.off') },
                { value: 'workspace', label: t('sandbox.workspace') },
                { value: 'read-only', label: t('sandbox.read-only') },
                { value: 'strict', label: t('sandbox.strict') },
              ]}
              onChange={(sandbox_profile) => onUpdateSettings({ sandbox_profile })}
            />
          }
        />

        <SettingsRow
          label={t('settings.general.interactiveTerminal')}
          description={t('settings.general.interactiveTerminalDesc')}
          control={
            <MonochromeSwitch
              ariaLabel={t('settings.general.interactiveTerminal')}
              checked={terminalEnabled}
              disabled={isSaving}
              onChange={(enabled) => onUpdateSettings({ interactive_terminal_enabled: enabled })}
            />
          }
        />

        <SettingsRow
          label={t('settings.general.shell')}
          description={shellPath}
          control={
            <span
              className="rounded-lg px-2.5 py-1 font-mono text-xs"
              style={{
                backgroundColor: 'var(--bg-surface-soft)',
                color: 'var(--text-secondary)',
              }}
            >
              PTY
            </span>
          }
        />
      </SettingsGroup>

      <SettingsGroup>
        <SettingsRow
          label={t('settings.general.language')}
          description={t('settings.general.languageDesc')}
          control={
            <SegmentedControl<DesktopLanguage>
              ariaLabel={t('settings.general.language')}
              value={language}
              options={[
                { value: 'en', label: 'English' },
                { value: 'zh-CN', label: '简体中文' },
              ]}
              onChange={(next) => {
                setLanguage(next);
                onUpdateSettings({ language: next });
              }}
            />
          }
        />

        <SettingsRow
          label={t('settings.general.workspace')}
          description={workspacePath}
          control={
            <Button variant="secondary" size="md" onClick={() => void handleChangeWorkspace()}>
              <FolderOpen className="h-3.5 w-3.5" />
              {t('action.change')}
            </Button>
          }
        />
      </SettingsGroup>
    </div>
  );
}

export function AppearanceSection({
  settings,
  onUpdateSettings,
  isSaving,
}: {
  settings: SettingsResponse | null;
  onUpdateSettings: (patch: UpdateSettingsRequest) => void;
  isSaving: boolean;
}) {
  const themeMode = useLayoutStore((s) => s.themeMode);
  const setThemeMode = useLayoutStore((s) => s.setThemeMode);
  const fontScale = useLayoutStore((s) => s.fontScale);
  const setFontScale = useLayoutStore((s) => s.setFontScale);
  const t = useT();

  const syntaxTheme = settings?.syntax_theme ?? 'auto';

  return (
    <div>
      <SettingsPageHeader
        title={t('settings.appearance.title')}
        subtitle={t('settings.appearance.subtitle')}
      />

      <SettingsGroup>
        <SettingsRow
          label={t('settings.appearance.theme')}
          description={t('settings.appearance.themeDesc')}
          control={
            <SegmentedControl<DesktopThemeMode>
              ariaLabel={t('settings.appearance.theme')}
              value={themeMode}
              options={[
                { value: 'light', label: t('settings.appearance.light') },
                { value: 'dark', label: t('settings.appearance.dark') },
                { value: 'system', label: t('settings.appearance.system') },
              ]}
              onChange={(next) => {
                setThemeMode(next);
                onUpdateSettings({ theme: next });
              }}
            />
          }
        />

        <SettingsRow
          label={t('settings.appearance.fontSize')}
          description={t('settings.appearance.fontSizeDesc')}
          control={
            <SegmentedControl<DesktopFontScale>
              ariaLabel={t('settings.appearance.fontSize')}
              value={fontScale}
              options={[
                { value: 'standard', label: t('settings.appearance.fontStandard') },
                { value: 'comfortable', label: t('settings.appearance.fontComfortable') },
                { value: 'large', label: t('settings.appearance.fontLarge') },
              ]}
              onChange={(next) => {
                setFontScale(next);
                onUpdateSettings({ font_scale: next });
              }}
            />
          }
        />

        <SettingsRow
          label={t('settings.appearance.syntaxTheme')}
          description={t('settings.appearance.syntaxThemeDesc')}
          control={
            <MonochromeSelect
              ariaLabel={t('settings.appearance.syntaxTheme')}
              value={syntaxTheme}
              disabled={isSaving}
              options={[
                { value: 'auto', label: 'Auto (Follow Theme)' },
                { value: 'github-dark', label: 'GitHub Dark' },
                { value: 'one-dark', label: 'One Dark' },
                { value: 'monokai', label: 'Monokai' },
                { value: 'dracula', label: 'Dracula' },
                { value: 'friendly', label: 'Friendly Light' },
                { value: 'solarized-light', label: 'Solarized Light' },
              ]}
              onChange={(next) => onUpdateSettings({ syntax_theme: next })}
            />
          }
        />
      </SettingsGroup>
    </div>
  );
}

export function useSettingsMutation() {
  const { client } = useServer();
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async (patch: UpdateSettingsRequest) => {
      if (!client) throw new Error('Server unavailable');
      return client.updateSettings(patch);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.settings, updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspace });
    },
    onError: (error) => {
      notifyError('Failed to save settings', error);
    },
  });
}
