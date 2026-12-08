import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Check,
  Eye,
  EyeOff,
  Loader2,
  Pencil,
  PlugZap,
  Plus,
  Trash2,
} from 'lucide-react';
import { useMemo, useState } from 'react';
import { useServer } from '../../app/ServerContext';
import { Button, Dialog } from '../../design-system/primitives';
import { useT } from '../../i18n';
import { queryKeys } from '../../stores/queryClient';
import { notifyError, notifySuccess } from '../../stores/toastStore';
import type {
  CreateProviderRequest,
  ProviderCatalogServiceSchema,
  ProviderProfileSchema,
  ProviderTestResponse,
  SettingsResponse,
  UpdateProviderRequest,
  UpdateSettingsRequest,
} from '../../transport/generated';
import {
  MonochromeSelect,
  MonochromeSwitch,
  SettingsGroup,
  SettingsRow,
} from './SettingsControls';

type ProtocolOption = CreateProviderRequest['protocol'];
type DialectOption = NonNullable<CreateProviderRequest['dialect']>;
type ProxyOption = NonNullable<CreateProviderRequest['proxy_mode']>;

interface ProviderFormState {
  mode: 'create' | 'edit';
  serviceId: string;
  variantId: string;
  name: string;
  protocol: ProtocolOption;
  dialect: DialectOption;
  baseUrl: string;
  model: string;
  apiKey: string;
  contextWindow: string;
  proxyMode: ProxyOption;
  proxyUrlEnv: string;
  makeDefault: boolean;
}

const FALLBACK_MODEL_BY_SERVICE: Record<string, string> = {
  openai: 'gpt-5',
  deepseek: 'deepseek-chat',
  anthropic: 'claude-sonnet-4-6',
  'google-ai-studio': 'gemini-2.5-pro',
  xai: 'grok-4',
  kimi: 'kimi-k2.5',
  glm: 'glm-4.7',
  minimax: 'MiniMax-M2',
  bailian: 'qwen3-coder-plus',
  ark: 'doubao-seed-1-6',
  qianfan: 'ernie-4.5',
  tokenhub: 'hunyuan-turbos',
};

function buildCreateForm(service?: ProviderCatalogServiceSchema): ProviderFormState {
  const protocol = (service?.default_protocol ?? 'openai-chat') as ProtocolOption;
  const dialect = (service?.default_dialect ?? 'standard') as DialectOption;
  const firstVariant = service?.endpoint_variants?.[0];
  const baseUrl =
    firstVariant?.base_url_by_protocol[protocol] ||
    service?.default_base_url ||
    'https://api.openai.com/v1';
  const defaultModel =
    service?.static_models?.[0] ||
    (service ? FALLBACK_MODEL_BY_SERVICE[service.service_id] : '') ||
    '';
  return {
    mode: 'create',
    serviceId: service?.service_id ?? 'generic-openai-compatible',
    variantId: firstVariant?.variant_id ?? '',
    name: service?.service_id === 'generic-openai-compatible' ? 'custom' : (service?.service_id ?? ''),
    protocol,
    dialect,
    baseUrl,
    model: defaultModel,
    apiKey: '',
    contextWindow: '',
    proxyMode: 'environment',
    proxyUrlEnv: '',
    makeDefault: true,
  };
}

function buildEditForm(profile: ProviderProfileSchema): ProviderFormState {
  return {
    mode: 'edit',
    serviceId: profile.service_id ?? 'generic-openai-compatible',
    variantId: '',
    name: profile.name,
    protocol: profile.protocol as ProtocolOption,
    dialect: (profile.dialect || 'standard') as DialectOption,
    baseUrl: profile.base_url || '',
    model: profile.model,
    apiKey: '',
    contextWindow: profile.context_window_tokens ? String(profile.context_window_tokens) : '',
    proxyMode: (profile.proxy_mode || 'environment') as ProxyOption,
    proxyUrlEnv: profile.proxy_url_env || '',
    makeDefault: Boolean(profile.default),
  };
}

export function ProvidersSection({
  settings,
  onUpdateSettings,
  isSavingSettings,
}: {
  settings: SettingsResponse | null;
  onUpdateSettings: (patch: UpdateSettingsRequest) => void;
  isSavingSettings: boolean;
}) {
  const { client } = useServer();
  const queryClient = useQueryClient();
  const t = useT();

  const [form, setForm] = useState<ProviderFormState | null>(null);
  const [showKey, setShowKey] = useState(false);
  const [testResults, setTestResults] = useState<Record<string, ProviderTestResponse>>({});
  const [testingName, setTestingName] = useState<string | null>(null);

  const providersQuery = useQuery({
    queryKey: queryKeys.providers,
    queryFn: async () => {
      if (!client) return null;
      return client.listProviders();
    },
    enabled: Boolean(client),
  });

  const catalogQuery = useQuery({
    queryKey: queryKeys.providerCatalog,
    queryFn: async () => {
      if (!client) return null;
      return client.getProviderCatalog();
    },
    enabled: Boolean(client),
  });

  const services = catalogQuery.data?.services ?? [];
  const protocols = (catalogQuery.data?.protocols ?? [
    'openai-chat',
    'openai-responses',
    'anthropic-messages',
    'gemini-generate-content',
    'gemini-interactions',
  ]) as ProtocolOption[];

  const selectedService = useMemo(
    () => services.find((s) => s.service_id === form?.serviceId) ?? null,
    [services, form?.serviceId],
  );

  const refreshProviderState = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.providers });
    void queryClient.invalidateQueries({ queryKey: queryKeys.workspace });
  };

  const saveMutation = useMutation({
    mutationFn: async (draft: ProviderFormState) => {
      if (!client) throw new Error('Server unavailable');
      const parsedCtx = draft.contextWindow.trim()
        ? Number.parseInt(draft.contextWindow.trim(), 10)
        : null;
      if (draft.contextWindow.trim() && (!Number.isFinite(parsedCtx) || (parsedCtx ?? 0) < 1024)) {
        throw new Error('Context window must be a number >= 1024');
      }

      if (draft.mode === 'create') {
        const body: CreateProviderRequest = {
          name: draft.name.trim(),
          service_id: draft.serviceId || null,
          protocol: draft.protocol,
          dialect: draft.dialect,
          base_url: draft.baseUrl.trim(),
          model: draft.model.trim(),
          api_key: draft.apiKey.trim(),
          context_window_tokens: parsedCtx,
          proxy_mode: draft.proxyMode,
          proxy_url_env: draft.proxyMode === 'explicit' ? draft.proxyUrlEnv.trim() || null : null,
          make_default: draft.makeDefault,
        };
        return client.createProvider(body);
      }

      const patch: UpdateProviderRequest = {
        service_id: draft.serviceId || null,
        protocol: draft.protocol,
        dialect: draft.dialect,
        base_url: draft.baseUrl.trim(),
        model: draft.model.trim(),
        ...(draft.apiKey.trim() ? { api_key: draft.apiKey.trim() } : {}),
        ...(parsedCtx !== null
          ? { context_window_tokens: parsedCtx }
          : { clear_context_window_tokens: true }),
        proxy_mode: draft.proxyMode,
        proxy_url_env: draft.proxyMode === 'explicit' ? draft.proxyUrlEnv.trim() || null : null,
        make_default: draft.makeDefault,
      };
      return client.updateProvider(draft.name, patch);
    },
    onSuccess: (saved) => {
      refreshProviderState();
      setForm(null);
      setShowKey(false);
      notifySuccess(`Provider "${saved.name}" saved`, `${saved.protocol} · ${saved.model}`);
    },
    onError: (error) => {
      notifyError('Failed to save provider', error);
    },
  });

  const switchMutation = useMutation({
    mutationFn: async (profileName: string) => {
      if (!client) throw new Error('Server unavailable');
      return client.switchActiveProvider({ profile: profileName });
    },
    onSuccess: (res) => {
      refreshProviderState();
      notifySuccess(`Active provider: ${res.selected_profile}`, res.model);
    },
    onError: (error) => {
      notifyError('Failed to switch active provider', error);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (profileName: string) => {
      if (!client) throw new Error('Server unavailable');
      await client.deleteProvider(profileName);
      return profileName;
    },
    onSuccess: (deleted) => {
      refreshProviderState();
      notifySuccess(`Deleted provider "${deleted}"`);
    },
    onError: (error) => {
      notifyError('Failed to delete provider', error);
    },
  });

  const runTest = async (profileName: string) => {
    if (!client) return;
    setTestingName(profileName);
    try {
      const result = await client.testProvider(profileName);
      setTestResults((prev) => ({ ...prev, [profileName]: result }));
      if (result.ok) {
        notifySuccess(`Connected to "${profileName}"`, `${result.message} (${result.latency_ms}ms)`);
      } else {
        notifyError(`Connection test failed for "${profileName}"`, result.message);
      }
    } catch (error) {
      notifyError(`Connection test failed for "${profileName}"`, error);
    } finally {
      setTestingName(null);
    }
  };

  const applyServicePreset = (serviceId: string) => {
    const svc = services.find((s) => s.service_id === serviceId);
    if (!svc || !form) return;
    const nextProtocol = svc.default_protocol as ProtocolOption;
    const nextDialect = (svc.dialect_by_protocol[nextProtocol] || svc.default_dialect || 'standard') as DialectOption;
    const firstVariant = svc.endpoint_variants?.[0];
    const nextBaseUrl =
      firstVariant?.base_url_by_protocol[nextProtocol] || svc.default_base_url || form.baseUrl;
    setForm({
      ...form,
      serviceId: svc.service_id,
      variantId: firstVariant?.variant_id ?? '',
      name:
        form.mode === 'create'
          ? svc.service_id === 'generic-openai-compatible'
            ? 'custom'
            : svc.service_id
          : form.name,
      protocol: nextProtocol,
      dialect: nextDialect,
      baseUrl: nextBaseUrl,
      model:
        svc.static_models?.[0] ||
        FALLBACK_MODEL_BY_SERVICE[svc.service_id] ||
        form.model,
    });
  };

  const applyProtocol = (nextProtocol: ProtocolOption) => {
    if (!form) return;
    const svc = selectedService;
    const nextDialect = (svc?.dialect_by_protocol[nextProtocol] ?? 'standard') as DialectOption;
    const activeVariant = svc?.endpoint_variants?.find((v) => v.variant_id === form.variantId);
    const variantUrl = activeVariant?.base_url_by_protocol[nextProtocol];
    setForm({
      ...form,
      protocol: nextProtocol,
      dialect: nextDialect,
      baseUrl: variantUrl || form.baseUrl,
    });
  };

  const applyVariant = (variantId: string) => {
    if (!form || !selectedService) return;
    const variant = selectedService.endpoint_variants?.find((v) => v.variant_id === variantId);
    if (!variant) return;
    const urlForCurrent = variant.base_url_by_protocol[form.protocol];
    const fallbackProtocol = Object.keys(variant.base_url_by_protocol)[0] as
      | ProtocolOption
      | undefined;
    const nextProtocol = urlForCurrent ? form.protocol : (fallbackProtocol ?? form.protocol);
    const nextBaseUrl = variant.base_url_by_protocol[nextProtocol] || form.baseUrl;
    const nextDialect = (selectedService.dialect_by_protocol[nextProtocol] ?? 'standard') as DialectOption;
    setForm({
      ...form,
      variantId,
      protocol: nextProtocol,
      dialect: nextDialect,
      baseUrl: nextBaseUrl,
    });
  };

  const profiles = providersQuery.data?.profiles ?? [];
  const reasoningEffort = settings?.reasoning_effort ?? 'high';
  const availableProtocols = (
    selectedService?.supported_protocols?.length
      ? selectedService.supported_protocols
      : protocols
  ) as ProtocolOption[];

  return (
    <div>
      <div className="mb-7 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <h1
            className="font-semibold tracking-[-0.02em]"
            style={{ fontSize: 'var(--font-settings-title)', lineHeight: 1.25 }}
          >
            {t('settings.providers.title')}
          </h1>
          <p
            className="mt-1.5"
            style={{
              fontSize: 'var(--font-helper)',
              color: 'var(--text-secondary)',
              lineHeight: 1.55,
            }}
          >
            {t('settings.providers.subtitle')}
          </p>
        </div>
        <Button
          variant="primary"
          size="md"
          onClick={() => {
            const preferred = services.find((s) => s.service_id === 'deepseek') ?? services[0];
            setShowKey(false);
            setForm(buildCreateForm(preferred));
          }}
        >
          <Plus className="h-4 w-4" />
          {t('settings.providers.addProvider')}
        </Button>
      </div>

      {/* Configured Provider Cards */}
      <div className="mb-6 space-y-3">
        {profiles.length === 0 ? (
          <div
            className="rounded-2xl border px-5 py-8 text-center"
            style={{
              borderColor: 'var(--border-hairline)',
              backgroundColor: 'var(--bg-surface-subtle)',
              color: 'var(--text-secondary)',
              fontSize: 'var(--font-helper)',
            }}
          >
            {t('settings.providers.empty')}
          </div>
        ) : (
          profiles.map((profile) => {
            const testResult = testResults[profile.name];
            const isTesting = testingName === profile.name;
            return (
              <div
                key={profile.name}
                className="rounded-2xl border p-4 transition-colors"
                style={{
                  borderColor: profile.selected
                    ? 'var(--text-primary)'
                    : 'var(--border-hairline)',
                  backgroundColor: 'var(--bg-canvas)',
                }}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[15px] font-semibold">{profile.name}</span>
                      {profile.selected ? (
                        <span
                          className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11.5px] font-medium"
                          style={{
                            backgroundColor: 'var(--accent-solid)',
                            color: 'var(--accent-solid-fg)',
                          }}
                        >
                          <Check className="h-3 w-3" />
                          {t('settings.providers.active')}
                        </span>
                      ) : null}
                      {profile.default ? (
                        <span
                          className="rounded-full px-2 py-0.5 text-[11.5px]"
                          style={{
                            backgroundColor: 'var(--bg-surface-soft)',
                            color: 'var(--text-secondary)',
                          }}
                        >
                          {t('settings.providers.default')}
                        </span>
                      ) : null}
                      <span
                        className="rounded-full px-2 py-0.5 text-[11.5px]"
                        style={{
                          backgroundColor: 'var(--bg-surface-soft)',
                          color: profile.credential_configured
                            ? 'var(--text-primary)'
                            : 'var(--text-muted)',
                        }}
                      >
                        {profile.credential_configured
                          ? t('settings.providers.configured')
                          : t('settings.providers.missingKey')}
                      </span>
                    </div>

                    <div
                      className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[12.5px]"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      <span>{profile.model}</span>
                      <span style={{ color: 'var(--text-muted)' }}>·</span>
                      <span>{profile.protocol}</span>
                      {profile.context_window_tokens ? (
                        <>
                          <span style={{ color: 'var(--text-muted)' }}>·</span>
                          <span>{Math.round(profile.context_window_tokens / 1000)}k ctx</span>
                        </>
                      ) : null}
                    </div>

                    {profile.base_url ? (
                      <div
                        className="mt-1 truncate font-mono text-[12px]"
                        style={{ color: 'var(--text-muted)' }}
                      >
                        {profile.base_url}
                      </div>
                    ) : null}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {!profile.selected ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={!profile.credential_configured || switchMutation.isPending}
                        onClick={() => switchMutation.mutate(profile.name)}
                      >
                        {t('settings.providers.setActive')}
                      </Button>
                    ) : null}
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={isTesting}
                      onClick={() => void runTest(profile.name)}
                    >
                      {isTesting ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <PlugZap className="h-3.5 w-3.5" />
                      )}
                      {isTesting ? t('action.testing') : t('action.test')}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Edit ${profile.name}`}
                      onClick={() => {
                        setShowKey(false);
                        setForm(buildEditForm(profile));
                      }}
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </Button>
                    {profile.managed ? (
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label={`Delete ${profile.name}`}
                        disabled={deleteMutation.isPending}
                        onClick={() => deleteMutation.mutate(profile.name)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    ) : null}
                  </div>
                </div>

                {testResult ? (
                  <div
                    className="mt-3 rounded-xl px-3 py-2 text-[12.5px]"
                    style={{
                      backgroundColor: 'var(--bg-surface-subtle)',
                      color: testResult.ok ? 'var(--text-primary)' : 'var(--text-secondary)',
                    }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium">
                        {testResult.ok ? '✓ ' : '✕ '}
                        {testResult.message}
                      </span>
                      <span className="tabular-nums font-mono text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                        {testResult.latency_ms}ms
                      </span>
                    </div>
                    {testResult.models && testResult.models.length > 0 ? (
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {testResult.models.slice(0, 8).map((modelId) => (
                          <button
                            key={modelId}
                            type="button"
                            onClick={() => {
                              if (client) {
                                void client
                                  .switchActiveProvider({ profile: profile.name, model: modelId })
                                  .then(() => {
                                    refreshProviderState();
                                    notifySuccess(`Switched model to ${modelId}`);
                                  })
                                  .catch((err) => notifyError('Failed to switch model', err));
                              }
                            }}
                            className="cursor-pointer rounded-full px-2 py-0.5 font-mono text-[11px] transition-colors hover:bg-[var(--bg-active)]"
                            style={{
                              backgroundColor: 'var(--bg-surface-soft)',
                              color: 'var(--text-secondary)',
                            }}
                          >
                            {modelId}
                          </button>
                        ))}
                      </div>
                    ) : null}
                  </div>
                ) : null}
              </div>
            );
          })
        )}
      </div>

      {/* Reasoning effort & Compaction info */}
      <SettingsGroup>
        <SettingsRow
          label={t('settings.providers.reasoningEffort')}
          description={t('settings.providers.reasoningEffortDesc')}
          control={
            <MonochromeSelect
              ariaLabel={t('settings.providers.reasoningEffort')}
              value={reasoningEffort}
              disabled={isSavingSettings}
              options={[
                { value: 'low', label: 'Low' },
                { value: 'medium', label: 'Medium' },
                { value: 'high', label: 'High' },
                { value: 'xhigh', label: 'Extra High' },
                { value: 'max', label: 'Max' },
              ]}
              onChange={(next) => onUpdateSettings({ reasoning_effort: next })}
            />
          }
        />
        <SettingsRow
          label={t('settings.providers.compactionInfo')}
          description={t('settings.providers.compactionInfoDesc')}
          control={
            <span
              className="rounded-full px-2.5 py-1 text-xs font-medium"
              style={{
                backgroundColor: 'var(--bg-surface-soft)',
                color: 'var(--text-secondary)',
              }}
            >
              Auto
            </span>
          }
        />
      </SettingsGroup>

      {/* Create / Edit Provider Modal */}
      <Dialog
        open={form !== null}
        onOpenChange={(open) => {
          if (!open) {
            setForm(null);
            setShowKey(false);
          }
        }}
        title={
          form?.mode === 'edit'
            ? t('settings.providers.editProvider')
            : t('settings.providers.addProvider')
        }
        maxWidthClass="max-w-xl"
      >
        {form ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              saveMutation.mutate(form);
            }}
            className="space-y-3.5"
          >
            {/* Service Preset */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block space-y-1">
                <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                  {t('settings.providers.preset')}
                </span>
                <select
                  value={form.serviceId}
                  onChange={(e) => applyServicePreset(e.target.value)}
                  className="w-full rounded-xl border px-3 py-2 text-[13.5px] outline-none"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                    color: 'var(--text-primary)',
                  }}
                >
                  {services.map((svc) => (
                    <option
                      key={svc.service_id}
                      value={svc.service_id}
                      style={{ backgroundColor: 'var(--bg-canvas)', color: 'var(--text-primary)' }}
                    >
                      {svc.display_name}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block space-y-1">
                <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                  {t('settings.providers.profileName')}
                </span>
                <input
                  required
                  disabled={form.mode === 'edit'}
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="e.g. deepseek"
                  className="w-full rounded-xl border px-3 py-2 font-mono text-[13.5px] outline-none disabled:opacity-60"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                  }}
                />
              </label>
            </div>

            {/* Endpoint Variant (when service has multiple regions/plans) */}
            {selectedService?.endpoint_variants && selectedService.endpoint_variants.length > 0 ? (
              <label className="block space-y-1">
                <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                  {t('settings.providers.endpointVariant')}
                </span>
                <select
                  value={form.variantId}
                  onChange={(e) => applyVariant(e.target.value)}
                  className="w-full rounded-xl border px-3 py-2 text-[13.5px] outline-none"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                    color: 'var(--text-primary)',
                  }}
                >
                  {selectedService.endpoint_variants.map((variant) => (
                    <option
                      key={variant.variant_id}
                      value={variant.variant_id}
                      style={{ backgroundColor: 'var(--bg-canvas)', color: 'var(--text-primary)' }}
                    >
                      {variant.display_name}
                      {variant.region ? ` (${variant.region})` : ''}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            {/* Protocol & Model */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block space-y-1">
                <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                  {t('settings.providers.protocol')}
                </span>
                <select
                  value={form.protocol}
                  onChange={(e) => applyProtocol(e.target.value as ProtocolOption)}
                  className="w-full rounded-xl border px-3 py-2 font-mono text-[13px] outline-none"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                    color: 'var(--text-primary)',
                  }}
                >
                  {availableProtocols.map((proto) => (
                    <option
                      key={proto}
                      value={proto}
                      style={{ backgroundColor: 'var(--bg-canvas)', color: 'var(--text-primary)' }}
                    >
                      {proto}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block space-y-1">
                <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                  {t('settings.providers.model')}
                </span>
                <input
                  required
                  list="neuro-static-models"
                  value={form.model}
                  onChange={(e) => setForm({ ...form, model: e.target.value })}
                  placeholder="e.g. deepseek-chat / gpt-5"
                  className="w-full rounded-xl border px-3 py-2 font-mono text-[13.5px] outline-none"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                  }}
                />
                <datalist id="neuro-static-models">
                  {(selectedService?.static_models ?? []).map((m) => (
                    <option key={m} value={m} />
                  ))}
                </datalist>
              </label>
            </div>

            {/* Base URL */}
            <label className="block space-y-1">
              <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                {t('settings.providers.baseUrl')}
              </span>
              <input
                required
                value={form.baseUrl}
                onChange={(e) => setForm({ ...form, baseUrl: e.target.value })}
                placeholder="https://api.openai.com/v1"
                className="w-full rounded-xl border px-3 py-2 font-mono text-[13px] outline-none"
                style={{
                  borderColor: 'var(--border-subtle)',
                  backgroundColor: 'var(--bg-surface-subtle)',
                }}
              />
            </label>

            {/* API Key */}
            <label className="block space-y-1">
              <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                {t('settings.providers.apiKey')}
              </span>
              <div className="relative flex items-center">
                <input
                  required={form.mode === 'create'}
                  type={showKey ? 'text' : 'password'}
                  value={form.apiKey}
                  onChange={(e) => setForm({ ...form, apiKey: e.target.value })}
                  placeholder={
                    form.mode === 'edit' ? t('settings.providers.apiKeyKeep') : 'sk-...'
                  }
                  className="w-full rounded-xl border py-2 pl-3 pr-10 font-mono text-[13px] outline-none"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                  }}
                />
                <button
                  type="button"
                  aria-label={showKey ? 'Hide API key' : 'Show API key'}
                  onClick={() => setShowKey((prev) => !prev)}
                  className="absolute right-2.5 cursor-pointer rounded p-1 hover:bg-[var(--bg-hover)]"
                  style={{ color: 'var(--text-muted)' }}
                >
                  {showKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </label>

            {/* Context Window & Proxy Mode */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block space-y-1">
                <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                  {t('settings.providers.contextWindow')}
                </span>
                <input
                  type="number"
                  min={1024}
                  value={form.contextWindow}
                  onChange={(e) => setForm({ ...form, contextWindow: e.target.value })}
                  placeholder="Auto (e.g. 128000)"
                  className="w-full rounded-xl border px-3 py-2 font-mono text-[13px] outline-none"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                  }}
                />
              </label>

              <label className="block space-y-1">
                <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                  {t('settings.providers.proxyMode')}
                </span>
                <select
                  value={form.proxyMode}
                  onChange={(e) => setForm({ ...form, proxyMode: e.target.value as ProxyOption })}
                  className="w-full rounded-xl border px-3 py-2 text-[13.5px] outline-none"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                    color: 'var(--text-primary)',
                  }}
                >
                  <option
                    value="environment"
                    style={{ backgroundColor: 'var(--bg-canvas)', color: 'var(--text-primary)' }}
                  >
                    Environment (HTTP_PROXY)
                  </option>
                  <option
                    value="direct"
                    style={{ backgroundColor: 'var(--bg-canvas)', color: 'var(--text-primary)' }}
                  >
                    Direct (No Proxy)
                  </option>
                  <option
                    value="explicit"
                    style={{ backgroundColor: 'var(--bg-canvas)', color: 'var(--text-primary)' }}
                  >
                    Explicit Env Var
                  </option>
                </select>
              </label>
            </div>

            {form.proxyMode === 'explicit' ? (
              <label className="block space-y-1">
                <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                  {t('settings.providers.proxyEnvVar')}
                </span>
                <input
                  required
                  value={form.proxyUrlEnv}
                  onChange={(e) => setForm({ ...form, proxyUrlEnv: e.target.value })}
                  placeholder="MY_PROXY_URL"
                  className="w-full rounded-xl border px-3 py-2 font-mono text-[13px] outline-none"
                  style={{
                    borderColor: 'var(--border-subtle)',
                    backgroundColor: 'var(--bg-surface-subtle)',
                  }}
                />
              </label>
            ) : null}

            <div className="flex items-center justify-between pt-1">
              <span className="text-[13.5px]">{t('settings.providers.makeDefault')}</span>
              <MonochromeSwitch
                ariaLabel={t('settings.providers.makeDefault')}
                checked={form.makeDefault}
                onChange={(checked) => setForm({ ...form, makeDefault: checked })}
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="secondary" onClick={() => setForm(null)}>
                {t('action.cancel')}
              </Button>
              <Button
                variant="primary"
                type="submit"
                disabled={
                  saveMutation.isPending ||
                  !form.name.trim() ||
                  !form.baseUrl.trim() ||
                  !form.model.trim() ||
                  (form.mode === 'create' && !form.apiKey.trim())
                }
              >
                {saveMutation.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : null}
                {t('action.save')}
              </Button>
            </div>
          </form>
        ) : null}
      </Dialog>
    </div>
  );
}
