import type { ReactNode } from 'react';

export function SettingsPageHeader({ title, subtitle }: { title: string; subtitle: string }) {
  return (
    <div className="mb-7">
      <h1
        className="font-semibold tracking-[-0.02em]"
        style={{ fontSize: 'var(--font-settings-title)', lineHeight: 1.25 }}
      >
        {title}
      </h1>
      <p
        className="mt-1.5"
        style={{
          fontSize: 'var(--font-helper)',
          color: 'var(--text-secondary)',
          lineHeight: 1.55,
        }}
      >
        {subtitle}
      </p>
    </div>
  );
}

export function SettingsGroup({
  title,
  children,
}: {
  title?: string;
  children: ReactNode;
}) {
  return (
    <section className="mb-6">
      {title ? (
        <h2
          className="mb-2.5 font-semibold"
          style={{ fontSize: 'var(--font-settings-group)', color: 'var(--text-primary)' }}
        >
          {title}
        </h2>
      ) : null}
      <div
        className="divide-y rounded-[14px]"
        style={{
          backgroundColor: 'var(--bg-canvas)',
          boxShadow: 'var(--shadow-card)',
        }}
      >
        {children}
      </div>
    </section>
  );
}

export function SettingsRow({
  label,
  description,
  control,
  vertical = false,
}: {
  label: string;
  description?: string;
  control: ReactNode;
  vertical?: boolean;
}) {
  return (
    <div
      className={`px-4 py-3.5 ${
        vertical ? 'flex flex-col gap-3' : 'flex flex-wrap items-center justify-between gap-4'
      }`}
      style={{ borderColor: 'var(--border-hairline)' }}
    >
      <div className="min-w-0 flex-1">
        <div className="font-medium" style={{ fontSize: 'var(--font-settings-group)' }}>
          {label}
        </div>
        {description ? (
          <p
            className="mt-0.5 leading-relaxed"
            style={{ fontSize: 'var(--font-helper)', color: 'var(--text-secondary)' }}
          >
            {description}
          </p>
        ) : null}
      </div>
      <div className={vertical ? 'w-full' : 'shrink-0'}>{control}</div>
    </div>
  );
}

export function MonochromeSwitch({
  checked,
  disabled,
  ariaLabel,
  onChange,
}: {
  checked: boolean;
  disabled?: boolean;
  ariaLabel: string;
  onChange: (next: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className="relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-50"
      style={{
        backgroundColor: checked ? 'var(--accent-solid)' : 'var(--bg-active)',
      }}
    >
      <span
        className="inline-block h-4 w-4 rounded-full transition-transform"
        style={{
          backgroundColor: checked ? 'var(--accent-solid-fg)' : 'var(--bg-canvas)',
          transform: checked ? 'translateX(24px)' : 'translateX(4px)',
        }}
      />
    </button>
  );
}

export function SegmentedControl<T extends string>({
  value,
  options,
  ariaLabel,
  onChange,
}: {
  value: T;
  options: Array<{ value: T; label: string }>;
  ariaLabel: string;
  onChange: (next: T) => void;
}) {
  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className="inline-flex rounded-full p-[2.5px]"
      style={{
        backgroundColor: 'var(--bg-surface-soft)',
        boxShadow: 'inset 0 0 0 0.5px var(--border-hairline)',
      }}
    >
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            role="radio"
            aria-checked={active}
            onClick={() => onChange(opt.value)}
            className="cursor-pointer rounded-full px-3.5 py-1 text-[12.5px] font-medium tracking-[-0.01em] transition-[background-color,color,box-shadow,transform] duration-150 active:scale-[0.97]"
            style={{
              backgroundColor: active ? 'var(--bg-canvas)' : 'transparent',
              color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
              boxShadow: active ? 'var(--shadow-pill-active)' : 'none',
            }}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

export function MonochromeSelect<T extends string>({
  value,
  options,
  ariaLabel,
  disabled,
  onChange,
}: {
  value: T;
  options: Array<{ value: T; label: string }>;
  ariaLabel: string;
  disabled?: boolean;
  onChange: (next: T) => void;
}) {
  return (
    <select
      aria-label={ariaLabel}
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value as T)}
      className="cursor-pointer rounded-[10px] px-3 py-1.5 text-[13px] font-medium outline-none transition-[background-color,box-shadow] duration-150 hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50"
      style={{
        backgroundColor: 'var(--bg-surface-subtle)',
        color: 'var(--text-primary)',
        boxShadow: 'var(--shadow-card)',
      }}
    >
      {options.map((opt) => (
        <option
          key={opt.value}
          value={opt.value}
          style={{
            backgroundColor: 'var(--bg-canvas)',
            color: 'var(--text-primary)',
          }}
        >
          {opt.label}
        </option>
      ))}
    </select>
  );
}
