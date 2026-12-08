import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeft,
  Cpu,
  Database,
  Keyboard,
  Minus,
  Palette,
  Plug,
  Search,
  Shield,
  SlidersHorizontal,
  Square,
  X,
} from 'lucide-react';
import { useMemo, useState } from 'react';
import { ConnectionBanner } from '../../app/ConnectionBanner';
import { useServer } from '../../app/ServerContext';
import { Button } from '../../design-system/primitives';
import { useT, type TranslationKey } from '../../i18n';
import { useLayoutStore, type SettingsSectionId } from '../../stores/layoutStore';
import { queryKeys } from '../../stores/queryClient';
import {
  DataSessionsSection,
  IntegrationsSection,
  ShortcutsSection,
  ToolsSafetySection,
} from './CapabilitiesAndDataSections';
import {
  AppearanceSection,
  GeneralSection,
  useSettingsMutation,
} from './GeneralAndAppearanceSections';
import { ProvidersSection } from './ProvidersSection';

interface NavItem {
  id: SettingsSectionId;
  groupKey: TranslationKey;
  labelKey: TranslationKey;
  icon: typeof SlidersHorizontal;
  keywords: string;
}

const NAV_ITEMS: NavItem[] = [
  {
    id: 'general',
    groupKey: 'settings.group.app',
    labelKey: 'settings.nav.general',
    icon: SlidersHorizontal,
    keywords: 'general permission mode sandbox shell terminal language workspace 常规 权限 沙箱 语言 工作区 终端',
  },
  {
    id: 'appearance',
    groupKey: 'settings.group.app',
    labelKey: 'settings.nav.appearance',
    icon: Palette,
    keywords: 'appearance theme light dark system font size syntax 外观 主题 浅色 深色 字体 字号 语法',
  },
  {
    id: 'shortcuts',
    groupKey: 'settings.group.app',
    labelKey: 'settings.nav.shortcuts',
    icon: Keyboard,
    keywords: 'keyboard shortcuts hotkeys keybindings 快捷键 键盘',
  },
  {
    id: 'providers',
    groupKey: 'settings.group.models',
    labelKey: 'settings.nav.providers',
    icon: Cpu,
    keywords:
      'providers models api key openai anthropic deepseek gemini kimi glm minimax reasoning effort 模型 供应商 密钥 代理 思考',
  },
  {
    id: 'tools',
    groupKey: 'settings.group.models',
    labelKey: 'settings.nav.tools',
    icon: Shield,
    keywords: 'tools safety permission rules allow ask deny web search fetch 工具 权限 规则 联网 搜索',
  },
  {
    id: 'integrations',
    groupKey: 'settings.group.models',
    labelKey: 'settings.nav.integrations',
    icon: Plug,
    keywords: 'integrations mcp skills lsp servers plugins 集成 技能 服务器',
  },
  {
    id: 'data',
    groupKey: 'settings.group.data',
    labelKey: 'settings.nav.data',
    icon: Database,
    keywords: 'data sessions sqlite state directory project memory compact export 数据 会话 记忆 压缩 导出',
  },
];

const GROUPS: TranslationKey[] = [
  'settings.group.app',
  'settings.group.models',
  'settings.group.data',
];

export function SettingsView() {
  const { client, connection } = useServer();
  const activeSection = useLayoutStore((s) => s.settingsSection);
  const setSection = useLayoutStore((s) => s.setSettingsSection);
  const closeSettings = useLayoutStore((s) => s.closeSettings);
  const t = useT();
  const [filter, setFilter] = useState('');

  const settingsQuery = useQuery({
    queryKey: queryKeys.settings,
    queryFn: async () => {
      if (!client) return null;
      return client.getSettings();
    },
    enabled: Boolean(client),
  });

  const workspaceQuery = useQuery({
    queryKey: queryKeys.workspace,
    queryFn: async () => {
      if (!client) return null;
      return client.getWorkspace();
    },
    enabled: Boolean(client),
  });

  const updateSettingsMutation = useSettingsMutation();

  const filteredItems = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return NAV_ITEMS;
    return NAV_ITEMS.filter(
      (item) =>
        t(item.labelKey).toLowerCase().includes(q) || item.keywords.toLowerCase().includes(q),
    );
  }, [filter, t]);

  const isMac = connection?.platform === 'darwin';
  const isElectronNonMac = Boolean(window.neuroDesktop) && !isMac;

  return (
    <div
      role="region"
      aria-label="Settings"
      className="flex h-full w-full overflow-hidden"
      style={{ backgroundColor: 'var(--bg-chrome)' }}
    >
      {/* Left Settings Navigation Rail (240px) */}
      <aside
        aria-label="Settings navigation"
        className="flex h-full w-[240px] shrink-0 flex-col select-none"
        style={{ backgroundColor: 'var(--bg-chrome)' }}
      >
        <div
          className={`drag-region flex h-12 shrink-0 items-center gap-2 px-3 ${
            isMac ? 'pl-[76px]' : ''
          }`}
        >
          <button
            type="button"
            onClick={closeSettings}
            className="no-drag inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-2 py-1.5 text-[14px] font-medium transition-colors hover:bg-[var(--bg-hover)]"
            style={{ color: 'var(--text-primary)' }}
          >
            <ArrowLeft className="h-4 w-4" />
            <span>{t('settings.backToWorkspace')}</span>
          </button>
        </div>

        <div className="px-3.5 pb-2 pt-1">
          <div className="text-[18px] font-semibold tracking-[-0.02em]">{t('settings.title')}</div>
          <div
            className="mt-2.5 flex items-center gap-2 rounded-xl px-2.5 py-1.5"
            style={{ backgroundColor: 'var(--bg-surface-soft)' }}
          >
            <Search className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-muted)' }} />
            <input
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder={t('settings.searchPlaceholder')}
              aria-label={t('settings.searchPlaceholder')}
              className="w-full bg-transparent text-[13px] outline-none placeholder:text-[var(--text-muted)]"
            />
          </div>
        </div>

        <nav className="min-h-0 flex-1 overflow-y-auto px-2.5 py-2">
          {GROUPS.map((groupKey) => {
            const items = filteredItems.filter((item) => item.groupKey === groupKey);
            if (items.length === 0) return null;
            return (
              <div key={groupKey} className="mb-4">
                <div
                  className="mb-1 px-2.5 text-[11.5px] font-medium uppercase tracking-wider"
                  style={{ color: 'var(--text-muted)' }}
                >
                  {t(groupKey)}
                </div>
                <div className="space-y-0.5">
                  {items.map((item) => {
                    const Icon = item.icon;
                    const active = activeSection === item.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => setSection(item.id)}
                        className={`flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[14px] transition-colors ${
                          active ? 'bg-[var(--bg-active)] font-medium' : 'hover:bg-[var(--bg-hover)]'
                        }`}
                        style={{
                          color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                        }}
                      >
                        <Icon className="h-4 w-4 shrink-0" />
                        <span className="truncate">{t(item.labelKey)}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </nav>
      </aside>

      {/* Right Full-Height Rounded Canvas */}
      <main className="flex min-w-0 flex-1 p-2">
        <div
          className="flex min-w-0 flex-1 flex-col overflow-hidden"
          style={{
            backgroundColor: 'var(--bg-canvas)',
            borderRadius: 'var(--radius-canvas)',
            boxShadow: 'var(--shadow-canvas)',
          }}
        >
          <header className="drag-region flex h-11 shrink-0 items-center justify-end px-3">
            {isElectronNonMac ? (
              <div className="no-drag flex items-center gap-0.5">
                <Button
                  variant="icon"
                  size="sm"
                  aria-label="Minimize window"
                  onClick={() => void window.neuroDesktop?.windowControls.minimize()}
                >
                  <Minus className="h-3.5 w-3.5" />
                </Button>
                <Button
                  variant="icon"
                  size="sm"
                  aria-label="Maximize window"
                  onClick={() => void window.neuroDesktop?.windowControls.toggleMaximize()}
                >
                  <Square className="h-3 w-3" />
                </Button>
                <Button
                  variant="icon"
                  size="sm"
                  aria-label="Close window"
                  onClick={() => void window.neuroDesktop?.windowControls.close()}
                >
                  <X className="h-3.5 w-3.5" />
                </Button>
              </div>
            ) : null}
          </header>

          <ConnectionBanner />

          <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-14 pt-3">
            <div className="mx-auto w-full max-w-[720px]">
              {activeSection === 'general' ? (
                <GeneralSection
                  settings={settingsQuery.data ?? null}
                  workspace={workspaceQuery.data ?? null}
                  onUpdateSettings={(patch) => updateSettingsMutation.mutate(patch)}
                  isSaving={updateSettingsMutation.isPending}
                />
              ) : null}

              {activeSection === 'appearance' ? (
                <AppearanceSection
                  settings={settingsQuery.data ?? null}
                  onUpdateSettings={(patch) => updateSettingsMutation.mutate(patch)}
                  isSaving={updateSettingsMutation.isPending}
                />
              ) : null}

              {activeSection === 'providers' ? (
                <ProvidersSection
                  settings={settingsQuery.data ?? null}
                  onUpdateSettings={(patch) => updateSettingsMutation.mutate(patch)}
                  isSavingSettings={updateSettingsMutation.isPending}
                />
              ) : null}

              {activeSection === 'tools' ? (
                <ToolsSafetySection
                  settings={settingsQuery.data ?? null}
                  onUpdateSettings={(patch) => updateSettingsMutation.mutate(patch)}
                  isSaving={updateSettingsMutation.isPending}
                />
              ) : null}

              {activeSection === 'integrations' ? <IntegrationsSection /> : null}

              {activeSection === 'data' ? (
                <DataSessionsSection
                  settings={settingsQuery.data ?? null}
                  onUpdateSettings={(patch) => updateSettingsMutation.mutate(patch)}
                  isSaving={updateSettingsMutation.isPending}
                />
              ) : null}

              {activeSection === 'shortcuts' ? <ShortcutsSection /> : null}
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
