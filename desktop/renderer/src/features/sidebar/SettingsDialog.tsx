import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Moon, Sun } from 'lucide-react';
import { useServer } from '../../app/ServerContext';
import { Dialog } from '../../design-system/primitives';
import { type DesktopTheme, useLayoutStore } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import type { UpdateSettingsRequest } from '../../transport/generated';

const MODES: Array<{ value: NonNullable<UpdateSettingsRequest['interaction_mode']>; label: string }> = [
  { value: 'normal', label: 'Normal' },
  { value: 'accept-edits', label: 'Accept Edits' },
  { value: 'plan', label: 'Plan' },
  { value: 'auto', label: 'Auto' },
];

const EFFORTS: Array<NonNullable<UpdateSettingsRequest['reasoning_effort']>> = [
  'low',
  'medium',
  'high',
  'xhigh',
  'max',
];

const LANGUAGES: Array<{ value: NonNullable<UpdateSettingsRequest['language']>; label: string }> = [
  { value: 'en', label: 'English' },
  { value: 'zh-CN', label: '简体中文' },
];

export function SettingsDialog() {
  const { client } = useServer();
  const queryClient = useQueryClient();
  const open = useLayoutStore((s) => s.settingsOpen);
  const setOpen = useLayoutStore((s) => s.setSettingsOpen);
  const theme = useLayoutStore((s) => s.theme);
  const setTheme = useLayoutStore((s) => s.setTheme);

  const settingsQuery = useQuery({
    queryKey: queryKeys.settings,
    queryFn: async () => {
      if (!client) throw new Error('Server unavailable');
      return client.getSettings();
    },
    enabled: open && Boolean(client),
  });

  const providersQuery = useQuery({
    queryKey: queryKeys.providers,
    queryFn: async () => {
      if (!client) throw new Error('Server unavailable');
      return client.listProviders();
    },
    enabled: open && Boolean(client),
  });

  const updateSettings = useMutation({
    mutationFn: async (patch: UpdateSettingsRequest) => {
      if (!client) throw new Error('Server unavailable');
      return client.updateSettings(patch);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(queryKeys.settings, updated);
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspace });
    },
  });

  const switchProvider = useMutation({
    mutationFn: async (profile: string) => {
      if (!client) throw new Error('Server unavailable');
      return client.switchActiveProvider({ profile });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.providers });
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspace });
    },
  });

  const settings = settingsQuery.data;
  const providers = providersQuery.data?.profiles ?? [];

  const renderThemeCard = (value: DesktopTheme, label: string, Icon: typeof Sun) => {
    const active = theme === value;
    return (
      <button
        key={value}
        type="button"
        onClick={() => setTheme(value)}
        className="flex flex-1 cursor-pointer items-center justify-between rounded-xl px-3.5 py-2.5 text-[13px] font-medium transition-colors"
        style={{
          backgroundColor: active ? 'var(--accent-solid-bg)' : 'var(--bg-surface-soft)',
          color: active ? 'var(--accent-solid-fg)' : 'var(--text-primary)',
        }}
      >
        <span className="flex items-center gap-2">
          <Icon className="h-4 w-4" />
          {label}
        </span>
        {active ? <Check className="h-3.5 w-3.5" /> : null}
      </button>
    );
  };

  return (
    <Dialog
      open={open}
      onOpenChange={setOpen}
      title="Settings"
      description="Appearance, active provider, and default runtime preferences"
      maxWidthClass="max-w-lg"
    >
      <div className="space-y-5">
        <div>
          <label
            className="mb-2 block text-xs font-medium"
            style={{ color: 'var(--text-secondary)' }}
          >
            Appearance
          </label>
          <div className="flex gap-2">
            {renderThemeCard('light', 'Light', Sun)}
            {renderThemeCard('dark', 'Dark', Moon)}
          </div>
        </div>

        <div>
          <label
            className="mb-2 block text-xs font-medium"
            style={{ color: 'var(--text-secondary)' }}
          >
            Provider & Model
          </label>
          <div className="max-h-36 space-y-1.5 overflow-y-auto">
            {providers.map((profile) => {
              const selectable = profile.available && profile.credential_configured;
              return (
                <button
                  key={profile.name}
                  type="button"
                  disabled={!selectable || switchProvider.isPending}
                  onClick={() => switchProvider.mutate(profile.name)}
                  className="flex w-full cursor-pointer items-center justify-between rounded-xl px-3 py-2 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-45 hover:bg-[var(--bg-hover)]"
                  style={{
                    backgroundColor: profile.selected
                      ? 'var(--bg-surface-soft)'
                      : 'var(--bg-surface-subtle)',
                  }}
                >
                  <div className="min-w-0">
                    <div className="truncate text-[13px] font-medium">{profile.name}</div>
                    <div className="truncate font-mono text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      {profile.model} · {profile.protocol}
                    </div>
                  </div>
                  <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                    {profile.selected ? (
                      <Check className="h-4 w-4" />
                    ) : selectable ? (
                      'Select'
                    ) : (
                      'Unavailable'
                    )}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label
              className="mb-1.5 block text-xs font-medium"
              style={{ color: 'var(--text-secondary)' }}
            >
              Permission Mode
            </label>
            <div className="flex flex-wrap gap-1.5">
              {MODES.map((mode) => {
                const active = settings?.interaction_mode === mode.value;
                return (
                  <button
                    key={mode.value}
                    type="button"
                    onClick={() => updateSettings.mutate({ interaction_mode: mode.value })}
                    className="cursor-pointer rounded-full px-3 py-1 text-xs font-medium transition-colors"
                    style={{
                      backgroundColor: active ? 'var(--accent-solid-bg)' : 'var(--bg-surface-soft)',
                      color: active ? 'var(--accent-solid-fg)' : 'var(--text-primary)',
                    }}
                  >
                    {mode.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <label
              className="mb-1.5 block text-xs font-medium"
              style={{ color: 'var(--text-secondary)' }}
            >
              Reasoning Effort
            </label>
            <div className="flex flex-wrap gap-1.5">
              {EFFORTS.map((effort) => {
                const active = settings?.reasoning_effort === effort;
                return (
                  <button
                    key={effort}
                    type="button"
                    onClick={() => updateSettings.mutate({ reasoning_effort: effort })}
                    className="cursor-pointer rounded-full px-2.5 py-1 text-xs font-medium uppercase transition-colors"
                    style={{
                      backgroundColor: active ? 'var(--accent-solid-bg)' : 'var(--bg-surface-soft)',
                      color: active ? 'var(--accent-solid-fg)' : 'var(--text-primary)',
                    }}
                  >
                    {effort}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        <div>
          <label
            className="mb-1.5 block text-xs font-medium"
            style={{ color: 'var(--text-secondary)' }}
          >
            Language
          </label>
          <div className="flex gap-2">
            {LANGUAGES.map((lang) => {
              const active = settings?.language === lang.value;
              return (
                <button
                  key={lang.value}
                  type="button"
                  onClick={() => updateSettings.mutate({ language: lang.value })}
                  className="cursor-pointer rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors"
                  style={{
                    backgroundColor: active ? 'var(--accent-solid-bg)' : 'var(--bg-surface-soft)',
                    color: active ? 'var(--accent-solid-fg)' : 'var(--text-primary)',
                  }}
                >
                  {lang.label}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </Dialog>
  );
}
