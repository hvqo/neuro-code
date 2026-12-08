import { Check, ChevronDown } from 'lucide-react';
import type { ReactNode } from 'react';
import {
  DropdownContent,
  DropdownItem,
  DropdownRoot,
  DropdownTrigger,
} from '../../design-system/primitives';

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
        className="neuro-settings-group overflow-hidden rounded-[14px]"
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
  fullWidth = false,
  mono = false,
  onChange,
}: {
  value: T;
  options: Array<{ value: T; label: string }>;
  ariaLabel: string;
  disabled?: boolean;
  fullWidth?: boolean;
  mono?: boolean;
  onChange: (next: T) => void;
}) {
  const selected = options.find((opt) => opt.value === value) ?? options[0];

  return (
    <DropdownRoot>
      <DropdownTrigger asChild>
        <button
          type="button"
          aria-label={ariaLabel}
          disabled={disabled}
          className={`inline-flex cursor-pointer items-center justify-between gap-2 rounded-[10px] px-3 py-1.5 text-[13px] font-medium tracking-[-0.01em] outline-none transition-[background-color,box-shadow,transform] duration-150 active:scale-[0.98] hover:bg-[var(--bg-hover)] disabled:cursor-not-allowed disabled:opacity-50 ${
            fullWidth ? 'w-full py-2' : 'min-w-[116px]'
          } ${mono ? 'font-mono text-[12.5px]' : ''}`}
          style={{
            backgroundColor: 'var(--bg-surface-subtle)',
            color: 'var(--text-primary)',
            boxShadow: 'var(--shadow-card)',
          }}
        >
          <span className="truncate">{selected?.label ?? value}</span>
          <ChevronDown
            className="h-3.5 w-3.5 shrink-0"
            style={{ color: 'var(--text-muted)' }}
          />
        </button>
      </DropdownTrigger>
      <DropdownContent
        align={fullWidth ? 'start' : 'end'}
        sideOffset={6}
        className="max-h-64 min-w-[168px] overflow-y-auto"
      >
        {options.map((opt) => {
          const active = opt.value === value;
          return (
            <DropdownItem
              key={opt.value}
              onSelect={() => onChange(opt.value)}
              className={mono ? 'font-mono text-[12.5px]' : ''}
            >
              <span
                className="truncate"
                style={{
                  fontWeight: active ? 500 : 400,
                  color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
                }}
              >
                {opt.label}
              </span>
              {active ? (
                <Check className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-primary)' }} />
              ) : null}
            </DropdownItem>
          );
        })}
      </DropdownContent>
    </DropdownRoot>
  );
}
