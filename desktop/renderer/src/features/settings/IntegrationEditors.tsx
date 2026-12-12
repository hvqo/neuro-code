import { useState, type ReactNode } from 'react';
import { Plus, X } from 'lucide-react';
import { Button, Dialog } from '../../design-system/primitives';
import { useT } from '../../i18n';
import type {
  CreateMemoryRequest,
  CreateSkillRequest,
  McpExtensionSchema,
  MemoryDetailResponse,
  SkillDetailResponse,
  UpdateMcpRequest,
} from '../../transport/generated';
import { MonochromeSelect, MonochromeSwitch } from './SettingsControls';

const input =
  'w-full min-w-0 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface-soft)] px-3 py-2 text-[13px] text-[var(--text-primary)] outline-none focus:border-[var(--text-muted)]';
const hint = 'text-xs text-[var(--text-muted)]';

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-1.5 text-xs font-medium text-[var(--text-secondary)]">
      <span>{label}</span>
      {children}
    </label>
  );
}

interface EditorProps {
  busy: boolean;
  close: () => void;
}

function Editor({
  title,
  busy,
  close,
  children,
  save,
}: EditorProps & { title: string; children: ReactNode; save: () => void }) {
  const t = useT();
  return (
    <Dialog
      open
      title={title}
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!busy) save();
        }}
      >
        <fieldset disabled={busy} className="max-h-[65vh] min-w-0 space-y-4 overflow-y-auto p-1">
          {children}
        </fieldset>
        <div className="mt-4 flex justify-end gap-2">
          <Button disabled={busy} onClick={close}>
            {t('action.cancel')}
          </Button>
          <Button disabled={busy} variant="primary" type="submit">
            {t('action.save')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

type Transport = NonNullable<UpdateMcpRequest['transport']>;
type Pair = { key: string; value: string; stored?: boolean };

export function McpEditor({
  item,
  save,
  ...editor
}: EditorProps & {
  item?: McpExtensionSchema;
  save: (name: string, body: UpdateMcpRequest) => void;
}) {
  const t = useT();
  const [name, setName] = useState(item?.name ?? '');
  const [transport, setTransport] = useState<Transport>((item?.transport as Transport) ?? 'stdio');
  const [enabled, setEnabled] = useState(item?.enabled ?? true);
  const [command, setCommand] = useState(item?.command ?? '');
  const [args, setArgs] = useState(item?.args.join('\n') ?? '');
  const [url, setUrl] = useState(item?.url ?? '');
  const local = transport === 'stdio';
  const changed = !!item && local !== (item.transport === 'stdio');
  const keys = (local ? item?.env_keys : item?.header_keys) ?? [];
  const [pairs, setPairs] = useState<Record<'env' | 'headers', Pair[]>>(() => ({
    env: (item?.env_keys ?? []).map((key) => ({ key, value: '', stored: true })),
    headers: (item?.header_keys ?? []).map((key) => ({ key, value: '', stored: true })),
  }));
  const kind = local ? 'env' : 'headers';
  const rows = pairs[kind];
  const setRows = (next: Pair[]) => setPairs({ ...pairs, [kind]: next });
  const duplicate = new Set(rows.map((row) => row.key.trim().toLowerCase())).size !== rows.length;
  function submit() {
    if (duplicate) return;
    const values = Object.fromEntries([
      ...keys.map((key) => [key, null] as const),
      ...rows.map((row) => [row.key.trim(), row.value] as const),
    ]);
    const body: UpdateMcpRequest = { transport, enabled };
    if (local) {
      body.command = command.trim() || undefined;
      if (args || !item?.args_hidden) body.args = args ? args.split('\n').filter(Boolean) : [];
      body.env = values;
    } else {
      body.url = url.trim() || undefined;
      body.headers = values;
    }
    save(name.trim(), body);
  }
  return (
    <Editor
      {...editor}
      title={t(item ? 'settings.integrations.editMcp' : 'settings.integrations.addMcp')}
      save={submit}
    >
      <p className={hint}>{t('settings.integrations.trust')}</p>
      <Field label={t('settings.integrations.name')}>
        <input
          className={input}
          required
          disabled={!!item}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      <div className="flex items-center justify-between">
        <MonochromeSelect<Transport>
          ariaLabel={t('settings.integrations.transport')}
          value={transport}
          onChange={setTransport}
          options={(['stdio', 'http', 'sse'] as const).map((value) => ({
            value,
            label: value === 'stdio' ? value : value.toUpperCase(),
          }))}
        />
        <label className="flex items-center gap-2 text-xs">
          {t('settings.integrations.enabled')}
          <MonochromeSwitch
            checked={enabled}
            onChange={setEnabled}
            ariaLabel={t('settings.integrations.enabled')}
          />
        </label>
      </div>
      {changed && <p className={hint}>{t('settings.integrations.switchWarning')}</p>}
      {local ? (
        <>
          <Field label={t('settings.integrations.command')}>
            <input
              className={input}
              required={!item || changed || !!item.command}
              placeholder={item && !item.command ? t('settings.integrations.preserve') : ''}
              value={command}
              onChange={(e) => setCommand(e.target.value)}
            />
          </Field>
          <Field label={t('settings.integrations.args')}>
            <textarea
              rows={3}
              className={input + ' font-mono'}
              value={args}
              placeholder={item?.args_hidden ? t('settings.integrations.preserve') : ''}
              onChange={(e) => setArgs(e.target.value)}
            />
          </Field>
        </>
      ) : (
        <Field label="URL">
          <input
            type="url"
            required={!item?.url_hidden}
            className={input}
            value={url}
            placeholder={item?.url_hidden ? t('settings.integrations.preserve') : 'https://'}
            onChange={(e) => setUrl(e.target.value)}
          />
        </Field>
      )}
      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs font-medium">
          {t(local ? 'settings.integrations.env' : 'settings.integrations.headers')}
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setRows([...rows, { key: '', value: '' }])}
          >
            <Plus size={14} />
            {t('settings.integrations.addKey')}
          </Button>
        </div>
        {rows.map((row, i) => (
          <div key={i} className="flex items-center gap-2">
            <input
              aria-label={t('settings.integrations.key')}
              className={input}
              required
              readOnly={row.stored}
              value={row.key}
              placeholder={t('settings.integrations.key')}
              onChange={(e) =>
                setRows(rows.map((p, j) => (j === i ? { ...p, key: e.target.value } : p)))
              }
            />
            <input
              aria-label={t('settings.integrations.secret')}
              type="password"
              autoComplete="new-password"
              className={input}
              value={row.value}
              placeholder={t(
                row.stored ? 'settings.integrations.preserve' : 'settings.integrations.secret',
              )}
              onChange={(e) =>
                setRows(rows.map((p, j) => (j === i ? { ...p, value: e.target.value } : p)))
              }
            />
            <Button
              variant="icon"
              aria-label={t('action.delete') + ' ' + row.key}
              onClick={() => setRows(rows.filter((_, j) => i !== j))}
            >
              <X size={14} />
            </Button>
          </div>
        ))}
        {duplicate && (
          <p role="alert" className={hint}>
            {t('settings.integrations.unique')}
          </p>
        )}
      </div>
    </Editor>
  );
}

export type DocumentTarget =
  | { kind: 'skill'; scope: CreateSkillRequest['scope']; item?: SkillDetailResponse }
  | { kind: 'memory'; item?: MemoryDetailResponse; projectId?: string };

export function DocumentEditor({
  target,
  saveSkill,
  saveMemory,
  ...editor
}: EditorProps & {
  target: DocumentTarget;
  saveSkill: (body: CreateSkillRequest) => void;
  saveMemory: (body: CreateMemoryRequest) => void;
}) {
  const t = useT();
  const { item } = target;
  const [name, setName] = useState(item?.name ?? '');
  const [description, setDescription] = useState(item?.description ?? '');
  const [content, setContent] = useState(item?.content ?? '');
  const [scope, setScope] = useState<CreateSkillRequest['scope']>(
    target.kind === 'skill' ? target.scope : 'workspace',
  );
  type MemoryType = NonNullable<CreateMemoryRequest['type']>;
  const [type, setType] = useState<MemoryType>(
    target.kind === 'memory' && target.item ? (target.item.type as MemoryType) : 'project',
  );
  const skill = target.kind === 'skill';
  const title = skill
    ? t(item ? 'settings.integrations.editSkill' : 'settings.integrations.addSkill')
    : t(item ? 'settings.integrations.editMemory' : 'settings.integrations.addMemory');
  return (
    <Editor
      {...editor}
      title={title}
      save={() => {
        const fields = { name: name.trim(), description: description.trim(), content };
        if (skill) saveSkill({ ...fields, scope });
        else saveMemory({ ...fields, type });
      }}
    >
      {skill ? (
        <MonochromeSelect<CreateSkillRequest['scope']>
          ariaLabel={t('settings.integrations.scope')}
          disabled={!!item}
          value={scope}
          onChange={setScope}
          options={(['workspace', 'user'] as const).map((value) => ({
            value,
            label: t(`settings.integrations.${value}`),
          }))}
        />
      ) : (
        <MonochromeSelect<MemoryType>
          ariaLabel={t('settings.integrations.type')}
          value={type}
          onChange={setType}
          options={(['project', 'feedback', 'user', 'reference'] as const).map((value) => ({
            value,
            label: t(`settings.integrations.${value}`),
          }))}
        />
      )}
      <Field label={t('settings.integrations.name')}>
        <input
          required
          className={input}
          disabled={skill && !!item}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      {skill && !item && <p className={hint}>{t('settings.integrations.slug')}</p>}
      <Field label={t('settings.integrations.description')}>
        <input
          required
          className={input}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </Field>
      <Field label={t('settings.integrations.content')}>
        <textarea
          rows={9}
          required
          className={input + ' font-mono'}
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
      </Field>
      {target.kind === 'skill' && target.item && (
        <details className={hint}>
          <summary className="cursor-pointer">{t('settings.integrations.source')}</summary>
          <pre className="mt-2 whitespace-pre-wrap break-words">{target.item.markdown}</pre>
        </details>
      )}
    </Editor>
  );
}
