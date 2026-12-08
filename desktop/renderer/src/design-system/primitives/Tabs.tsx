import * as RadixTabs from '@radix-ui/react-tabs';
import type { ReactNode } from 'react';

export const TabsRoot = RadixTabs.Root;
export const TabsContent = RadixTabs.Content;

export function TabsList({
  children,
  className = '',
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <RadixTabs.List
      className={`inline-flex items-center gap-0.5 rounded-full p-[2.5px] ${className}`.trim()}
      style={{
        backgroundColor: 'var(--bg-surface-soft)',
        boxShadow: 'inset 0 0 0 0.5px var(--border-hairline)',
      }}
    >
      {children}
    </RadixTabs.List>
  );
}

export function TabsTrigger({
  value,
  children,
  className = '',
}: {
  value: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <RadixTabs.Trigger
      value={value}
      className={`cursor-pointer rounded-full px-3 py-1 text-[12px] font-medium tracking-[-0.01em] text-[var(--text-secondary)] transition-[background-color,color,box-shadow,transform] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] active:scale-[0.97] hover:text-[var(--text-primary)] data-[state=active]:bg-[var(--bg-canvas)] data-[state=active]:text-[var(--text-primary)] data-[state=active]:shadow-[var(--shadow-pill-active)] ${className}`.trim()}
    >
      {children}
    </RadixTabs.Trigger>
  );
}
