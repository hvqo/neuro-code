import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import type { ReactNode } from 'react';

export const DropdownRoot = DropdownMenu.Root;
export const DropdownTrigger = DropdownMenu.Trigger;

export function DropdownContent({
  children,
  align = 'start',
  side = 'bottom',
  sideOffset = 6,
  className = '',
}: {
  children: ReactNode;
  align?: 'start' | 'center' | 'end';
  side?: 'top' | 'right' | 'bottom' | 'left';
  sideOffset?: number;
  className?: string;
}) {
  return (
    <DropdownMenu.Portal>
      <DropdownMenu.Content
        align={align}
        side={side}
        sideOffset={sideOffset}
        className={`z-50 min-w-[180px] rounded-[14px] p-1.5 focus:outline-none ${className}`.trim()}
        style={{
          backgroundColor: 'var(--bg-canvas)',
          color: 'var(--text-primary)',
          boxShadow: 'var(--shadow-popover)',
        }}
      >
        {children}
      </DropdownMenu.Content>
    </DropdownMenu.Portal>
  );
}

export function DropdownItem({
  children,
  onSelect,
  disabled,
  className = '',
}: {
  children: ReactNode;
  onSelect?: () => void;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <DropdownMenu.Item
      disabled={disabled}
      onSelect={onSelect}
      className={`flex cursor-pointer items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-[13px] outline-none select-none data-[disabled]:opacity-40 data-[highlighted]:bg-[var(--bg-hover)] ${className}`.trim()}
    >
      {children}
    </DropdownMenu.Item>
  );
}

export function DropdownLabel({ children }: { children: ReactNode }) {
  return (
    <DropdownMenu.Label
      className="px-2.5 py-1 text-[11px] font-medium uppercase tracking-wider"
      style={{ color: 'var(--text-muted)' }}
    >
      {children}
    </DropdownMenu.Label>
  );
}

export function DropdownSeparator() {
  return (
    <DropdownMenu.Separator
      className="my-1 h-px"
      style={{ backgroundColor: 'var(--border-hairline)' }}
    />
  );
}
