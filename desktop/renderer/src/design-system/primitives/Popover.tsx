import * as RadixPopover from '@radix-ui/react-popover';
import type { ReactNode } from 'react';

export const PopoverRoot = RadixPopover.Root;
export const PopoverTrigger = RadixPopover.Trigger;

export function PopoverContent({
  children,
  align = 'end',
  side = 'top',
  sideOffset = 8,
  className = '',
}: {
  children: ReactNode;
  align?: 'start' | 'center' | 'end';
  side?: 'top' | 'right' | 'bottom' | 'left';
  sideOffset?: number;
  className?: string;
}) {
  return (
    <RadixPopover.Portal>
      <RadixPopover.Content
        align={align}
        side={side}
        sideOffset={sideOffset}
        className={`neuro-acrylic-popover neuro-surface-enter z-50 rounded-[14px] p-3.5 focus:outline-none ${className}`.trim()}
        style={{
          color: 'var(--text-primary)',
        }}
      >
        {children}
      </RadixPopover.Content>
    </RadixPopover.Portal>
  );
}
